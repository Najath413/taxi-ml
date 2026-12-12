"""Rules for the Kubernetes manifests in infra/k8s/ ("policy as code").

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
            problems.append(f"{name}: set the image tag in kustomization.yaml, not in the Deployment")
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
    problems = deployment_problems(load("deployment.yaml"))
    assert not problems, "deployment.yaml:\n  " + "\n  ".join(problems)


def test_the_rules_can_fail():
    """A rule that can never fail protects nothing: break a copy of the Deployment on purpose."""
    bad = copy.deepcopy(load("deployment.yaml"))
    bad["spec"]["replicas"] = 1
    container = bad["spec"]["template"]["spec"]["containers"][0]
    container["livenessProbe"]["failureThreshold"] = 2  # the setting that caused the restart storm
    del container["resources"]["limits"]
    problems = " | ".join(deployment_problems(bad))
    assert "replicas < 2" in problems
    assert "restart storm" in problems
    assert "memory limit" in problems


def test_kustomization_lists_every_manifest_and_pins_the_image_to_a_commit():
    kust = load("kustomization.yaml")
    for name in kust["resources"]:
        assert (K8S / name).is_file(), f"kustomization.yaml lists {name}, which does not exist"
    (image,) = kust["images"]
    assert COMMIT.match(image["newTag"]), "deploy an image tagged with a commit id, never 'latest' or a branch name"
    containers = load("deployment.yaml")["spec"]["template"]["spec"]["containers"]
    assert image["name"] in {c["image"] for c in containers}, "kustomization images[].name must match the Deployment"


def test_service_and_pdb_find_the_api_pods():
    """Objects find each other by labels: a typo would leave the Service with no Pods to send traffic to."""
    dep = load("deployment.yaml")
    pod_labels = dep["spec"]["template"]["metadata"]["labels"]
    service, pdb = load("service.yaml"), load("pdb.yaml")
    assert service["spec"]["selector"].items() <= pod_labels.items()
    assert pdb["spec"]["selector"]["matchLabels"].items() <= pod_labels.items()
    port_names = {p["name"] for c in dep["spec"]["template"]["spec"]["containers"] for p in c.get("ports", [])}
    assert {p["targetPort"] for p in service["spec"]["ports"]} <= port_names


def test_pdb_still_lets_a_node_be_drained():
    """minAvailable >= replicas would block `kubectl drain` forever: no copy could ever be moved."""
    assert load("pdb.yaml")["spec"]["minAvailable"] < load("deployment.yaml")["spec"]["replicas"]


def test_configmap_has_every_setting_the_api_reads():
    source = (K8S.parent.parent / "serving" / "model.py").read_text(encoding="utf-8")
    needed = set(re.findall(r'os\.getenv\("([A-Z_]+)"', source))
    assert needed, "expected serving/model.py to read its settings with os.getenv"
    assert needed <= load("configmap.yaml")["data"].keys()


def test_kind_cluster_matches_the_service():
    cluster, service = load("kind-cluster.yaml"), load("service.yaml")
    images = {node["image"] for node in cluster["nodes"]}
    assert len(images) == 1 and "@sha256:" in images.pop(), "all nodes: the same node image, pinned by digest"
    (mapping,) = [m for node in cluster["nodes"] for m in node.get("extraPortMappings", [])]
    assert mapping["listenAddress"] == "127.0.0.1", "publish the API only on this laptop"
    assert mapping["containerPort"] == service["spec"]["ports"][0]["nodePort"]


@pytest.mark.parametrize("name", sorted(p.name for p in K8S.glob("*.yaml")))
def test_every_manifest_is_valid_yaml(name):
    assert isinstance(load(name), dict)
