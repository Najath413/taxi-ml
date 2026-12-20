"""Rules for the Kubernetes manifests in infra/k8s/ ("policy as code").

infra/k8s/base/ holds what every environment shares; infra/k8s/overlays/<env>/ changes only what
differs (local = the laptop's kind cluster, aws = k3s on EC2, eks = Amazon EKS). The rules below
apply to all. infra/k8s/mlflow/ is the MLflow server that the AWS overlays run inside the cluster.

Each rule is a lesson from running the cluster (Phase 5, part B). If a later change breaks one,
CI fails before the change reaches main. Companies enforce similar rules with tools such as
Kyverno or OPA Gatekeeper inside the cluster; here plain pytest reads the YAML files.
"""

import copy
import re
from pathlib import Path

import pytest
import yaml

K8S = Path(__file__).resolve().parent.parent / "infra" / "k8s"
OVERLAYS = sorted(p.name for p in (K8S / "overlays").iterdir() if (p / "kustomization.yaml").is_file())
COMMIT = re.compile(r"^[0-9a-f]{40}$")  # a full git commit id, as CI tags images


def load(name: str) -> dict:
    return yaml.safe_load((K8S / name).read_text(encoding="utf-8"))


def deployment_problems(dep: dict) -> list[str]:
    """Everything wrong with a Deployment, as readable sentences (empty list = all good)."""
    problems = []
    spec = dep["spec"]
    pod = spec["template"]["spec"]
    if spec.get("replicas", 1) < 2:
        problems.append("replicas < 2: one copy means downtime whenever it is replaced or crashes")
    if spec.get("strategy", {}).get("rollingUpdate", {}).get("maxUnavailable") != 0:
        problems.append("maxUnavailable must be 0: never fewer ready copies than replicas during an update")
    spread = pod.get("topologySpreadConstraints", [])
    if not any(s.get("topologyKey") == "kubernetes.io/hostname" for s in spread):
        problems.append("spread the copies over nodes (topologySpreadConstraints): one node failing must not stop the API")
    if any("pod-template-hash" not in s.get("matchLabelKeys", []) for s in spread):
        problems.append("spread: matchLabelKeys [pod-template-hash], or an update can put every new copy on one node")
    if pod.get("serviceAccountName", "default") == "default":
        problems.append("use the API's own service account, not the namespace's default one")
    if pod.get("automountServiceAccountToken") is not False:
        problems.append("automountServiceAccountToken must be false: the API never talks to Kubernetes")
    if not pod.get("securityContext", {}).get("runAsNonRoot"):
        problems.append("pod securityContext.runAsNonRoot must be true")
    for c in pod["containers"]:
        name = c["name"]
        res = c.get("resources", {})
        if not {"cpu", "memory"} <= res.get("requests", {}).keys():
            problems.append(f"{name}: needs cpu and memory requests (the scheduler places Pods by them)")
        if "memory" not in res.get("limits", {}):
            problems.append(f"{name}: needs a memory limit (one leaking copy must not eat the node)")
        if ":" in c["image"].split("/")[-1]:
            problems.append(f"{name}: set the image tag in overlays/<env>/kustomization.yaml, not in the Deployment")
        for probe in ("startupProbe", "readinessProbe", "livenessProbe"):
            if probe not in c:
                problems.append(f"{name}: missing {probe}")
        startup, liveness = c.get("startupProbe", {}), c.get("livenessProbe", {})
        if startup and startup.get("periodSeconds", 10) * startup.get("failureThreshold", 3) < 120:
            problems.append(f"{name}: startupProbe allows < 2 min; loading the model took over 2 min under load")
        if liveness and liveness.get("periodSeconds", 10) * liveness.get("failureThreshold", 3) < 60:
            problems.append(f"{name}: livenessProbe restarts after < 1 min of failures: risk of a restart storm")
        if liveness and liveness.get("timeoutSeconds", 1) < 3:
            problems.append(f"{name}: livenessProbe timeout < 3 s: slow-but-working copies get killed")
        sc = c.get("securityContext", {})
        if sc.get("allowPrivilegeEscalation") is not False:
            problems.append(f"{name}: allowPrivilegeEscalation must be false")
        if not sc.get("readOnlyRootFilesystem"):
            problems.append(f"{name}: readOnlyRootFilesystem must be true")
        if "ALL" not in sc.get("capabilities", {}).get("drop", []):
            problems.append(f"{name}: drop ALL capabilities")
        if "preStop" not in c.get("lifecycle", {}):
            problems.append(f"{name}: needs a preStop wait so requests in progress finish during updates")
    return problems


def test_deployment_follows_the_rules():
    problems = deployment_problems(load("base/deployment.yaml"))
    assert not problems, "deployment.yaml:\n  " + "\n  ".join(problems)


def test_the_rules_can_fail():
    """A rule that can never fail protects nothing: break a copy of the Deployment on purpose."""
    bad = copy.deepcopy(load("base/deployment.yaml"))
    bad["spec"]["replicas"] = 1
    container = bad["spec"]["template"]["spec"]["containers"][0]
    container["livenessProbe"]["failureThreshold"] = 2  # the setting that caused the restart storm
    del container["resources"]["limits"]
    problems = " | ".join(deployment_problems(bad))
    assert "replicas < 2" in problems
    assert "restart storm" in problems
    assert "memory limit" in problems


def overlay_objects(env: str) -> list[dict]:
    """The patch files of one overlay (each one a partial object)."""
    kust = load(f"overlays/{env}/kustomization.yaml")
    return [load(f"overlays/{env}/{p['path']}") for p in kust.get("patches", [])]


def test_there_is_an_overlay_per_environment():
    assert {"local", "aws", "eks"} <= set(OVERLAYS)


def test_base_lists_every_manifest_and_leaves_the_version_to_the_overlays():
    kust = load("base/kustomization.yaml")
    for name in kust["resources"]:
        assert (K8S / "base" / name).is_file(), f"base/kustomization.yaml lists {name}, which does not exist"
    assert "images" not in kust, "the image version belongs in each overlay: environments upgrade one at a time"


@pytest.mark.parametrize("env", OVERLAYS)
def test_overlay_builds_on_base_and_pins_the_image_to_a_commit(env):
    kust = load(f"overlays/{env}/kustomization.yaml")
    assert "../../base" in kust["resources"], "every environment starts from the shared base"
    for patch in kust.get("patches", []):
        assert (K8S / "overlays" / env / patch["path"]).is_file(), f"missing patch {patch['path']}"
    containers = load("base/deployment.yaml")["spec"]["template"]["spec"]["containers"]
    api_images = {c["image"] for c in containers}
    (image,) = [i for i in kust["images"] if i["name"] in api_images]
    assert COMMIT.match(image["newTag"]), "deploy an image tagged with a commit id, never 'latest' or a branch name"


@pytest.mark.parametrize("env", OVERLAYS)
def test_overlay_does_not_weaken_the_deployment(env):
    """Overlays change the environment-specific things, not replicas, probes or security."""
    kinds = {obj["kind"] for obj in overlay_objects(env)}
    assert "Deployment" not in kinds, "patch the Deployment in base/ so every environment gets the same rules"


@pytest.mark.parametrize("env", OVERLAYS)
def test_overlay_configmap_has_every_setting_the_api_reads(env):
    source = (K8S.parent.parent / "serving" / "model.py").read_text(encoding="utf-8")
    needed = set(re.findall(r'os\.getenv\("([A-Z_]+)"', source))
    assert needed, "expected serving/model.py to read its settings with os.getenv"
    settings = dict(load("base/configmap.yaml")["data"])
    for obj in overlay_objects(env):
        if obj["kind"] == "ConfigMap":
            settings.update(obj.get("data", {}))
    assert needed <= settings.keys(), f"{env} is missing {sorted(needed - settings.keys())}"


def test_service_and_pdb_find_the_api_pods():
    """Objects find each other by labels: a typo would leave the Service with no Pods to send traffic to."""
    dep = load("base/deployment.yaml")
    pod_labels = dep["spec"]["template"]["metadata"]["labels"]
    service, pdb = load("base/service.yaml"), load("base/pdb.yaml")
    assert service["spec"]["selector"].items() <= pod_labels.items()
    assert pdb["spec"]["selector"]["matchLabels"].items() <= pod_labels.items()
    port_names = {p["name"] for c in dep["spec"]["template"]["spec"]["containers"] for p in c.get("ports", [])}
    assert {p["targetPort"] for p in service["spec"]["ports"]} <= port_names


def test_pdb_still_lets_a_node_be_drained():
    """minAvailable >= replicas would block `kubectl drain` forever: no copy could ever be moved."""
    assert load("base/pdb.yaml")["spec"]["minAvailable"] < load("base/deployment.yaml")["spec"]["replicas"]


def test_kind_cluster_matches_the_local_service():
    cluster = load("kind-cluster.yaml")
    (service,) = [o for o in overlay_objects("local") if o["kind"] == "Service"]
    images = {node["image"] for node in cluster["nodes"]}
    assert len(images) == 1 and "@sha256:" in images.pop(), "all nodes: the same node image, pinned by digest"
    (mapping,) = [m for node in cluster["nodes"] for m in node.get("extraPortMappings", [])]
    assert mapping["listenAddress"] == "127.0.0.1", "publish the API only on this laptop"
    assert mapping["containerPort"] == service["spec"]["ports"][0]["nodePort"]


@pytest.mark.parametrize("env", [e for e in OVERLAYS if "../../mlflow" in load(f"overlays/{e}/kustomization.yaml")["resources"]])
def test_overlays_with_mlflow_say_which_bucket(env):
    """MLflow reads its S3 bucket from the ConfigMap mlflow-config: without it the pod never starts."""
    kust = load(f"overlays/{env}/kustomization.yaml")
    configs = [
        doc
        for name in kust["resources"]
        if name.endswith(".yaml")
        for doc in yaml.safe_load_all((K8S / "overlays" / env / name).read_text(encoding="utf-8"))
        if doc["kind"] == "ConfigMap" and doc["metadata"]["name"] == "mlflow-config"
    ]
    assert len(configs) == 1, "add a ConfigMap mlflow-config (see overlays/aws/mlflow-storage.yaml)"
    assert configs[0]["data"]["ARTIFACTS_DESTINATION"].startswith("s3://")


def test_eks_pod_identity_matches_mlflow():
    """Terraform gives the S3 role to ONE service account; MLflow must run as exactly that one."""
    tf = (K8S.parent / "terraform" / "aws-eks" / "addons.tf").read_text(encoding="utf-8")
    block = tf.split('resource "aws_eks_pod_identity_association" "mlflow"')[1].split("}")[0]
    namespace = re.search(r'namespace\s*=\s*"([^"]+)"', block).group(1)
    service_account = re.search(r'service_account\s*=\s*"([^"]+)"', block).group(1)
    docs = list(yaml.safe_load_all((K8S / "mlflow" / "mlflow.yaml").read_text(encoding="utf-8")))
    (dep,) = [d for d in docs if d["kind"] == "Deployment"]
    assert dep["spec"]["template"]["spec"]["serviceAccountName"] == service_account
    assert any(d["kind"] == "ServiceAccount" and d["metadata"]["name"] == service_account for d in docs)
    assert load("base/namespace.yaml")["metadata"]["name"] == namespace


def test_eks_load_balancer_is_closed_by_default():
    """The committed file must never open the API to the whole internet (open-api.ps1 opens it to one IP)."""
    (service,) = [o for o in overlay_objects("eks") if o["kind"] == "Service"]
    ranges = service["spec"]["loadBalancerSourceRanges"]
    assert ranges and all(r.startswith("10.") for r in ranges), f"not private: {ranges}"


@pytest.mark.parametrize("name", sorted(str(p.relative_to(K8S).as_posix()) for p in K8S.rglob("*.yaml")))
def test_every_manifest_is_valid_yaml(name):
    docs = list(yaml.safe_load_all((K8S / name).read_text(encoding="utf-8")))  # a file may hold several objects
    assert docs and all(isinstance(d, dict) for d in docs)
