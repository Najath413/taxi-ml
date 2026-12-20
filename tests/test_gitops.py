"""Rules for GitOps (infra/gitops/), the monitoring objects for Kubernetes (monitoring/k8s/) and the
Deploy workflow (.github/workflows/deploy.yml). Argo CD deploys whatever main says, so a mistake
here reaches the cluster without anyone running kubectl: these tests are the review that runs first.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
GITOPS = ROOT / "infra" / "gitops"
REPO = "https://github.com/Najath413/taxi-ml.git"
APP_FILES = sorted((GITOPS / "apps" / "local").glob("*.yaml")) + [GITOPS / "root-local.yaml"]


def load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def applications() -> list[dict]:
    docs = [load(p) for p in APP_FILES]
    return [d for d in docs if d["kind"] == "Application"]


def sources(app: dict) -> list[dict]:
    return app["spec"].get("sources") or [app["spec"]["source"]]


def set_image_module():
    spec = importlib.util.spec_from_file_location("set_image", GITOPS / "set_image.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- Argo CD Applications -------------------------------------------------------------------


@pytest.mark.parametrize("app", applications(), ids=lambda a: a["metadata"]["name"])
def test_application_follows_main_or_a_pinned_chart(app):
    for src in sources(app):
        if "chart" in src:
            assert re.fullmatch(r"\d+\.\d+\.\d+", src["targetRevision"]), "pin the chart to an exact version"
        else:
            assert src["repoURL"] == REPO, "apps deploy from this repository"
            assert src["targetRevision"] == "main", "the cluster follows main: what's merged is what runs"
            if "path" in src:
                assert (ROOT / src["path"]).is_dir(), f"{src['path']} does not exist"


@pytest.mark.parametrize("app", applications(), ids=lambda a: a["metadata"]["name"])
def test_application_syncs_and_heals_by_itself(app):
    automated = app["spec"]["syncPolicy"]["automated"]
    assert automated["selfHeal"], "selfHeal: a change made by hand in the cluster is put back to Git's version"


def test_value_files_exist():
    for app in applications():
        for src in sources(app):
            for value_file in src.get("helm", {}).get("valueFiles", []):
                assert value_file.startswith("$values/"), "values come from this repo (the $values source)"
                assert (ROOT / value_file.removeprefix("$values/")).is_file(), f"missing {value_file}"


def test_project_allows_every_source_and_destination_of_its_apps():
    (project,) = [d for d in (load(p) for p in APP_FILES) if d["kind"] == "AppProject"]
    allowed_repos = set(project["spec"]["sourceRepos"])
    allowed_namespaces = {d["namespace"] for d in project["spec"]["destinations"]}
    for app in applications():
        if app["spec"]["project"] != project["metadata"]["name"]:
            continue
        assert {s["repoURL"] for s in sources(app)} <= allowed_repos, app["metadata"]["name"]
        assert app["spec"]["destination"]["namespace"] in allowed_namespaces, app["metadata"]["name"]


def test_argocd_release_is_pinned():
    kust = load(GITOPS / "argocd" / "kustomization.yaml")
    urls = [r for r in kust["resources"] if r.startswith("https://")]
    assert urls and all(re.search(r"/argo-cd/v\d+\.\d+\.\d+/manifests/", u) for u in urls), urls


# --- Monitoring in Kubernetes ---------------------------------------------------------------


def test_prometheus_rule_is_the_same_as_alerts_yml():
    """One set of alerts: Compose reads alerts.yml, Kubernetes the PrometheusRule. promtool tests alerts.yml."""
    rule = load(ROOT / "monitoring" / "k8s" / "prometheusrule.yaml")
    alerts = load(ROOT / "monitoring" / "prometheus" / "alerts.yml")
    assert rule["spec"]["groups"] == alerts["groups"], "copy monitoring/prometheus/alerts.yml into the PrometheusRule"


def test_service_monitor_finds_the_api_service():
    monitor = load(ROOT / "monitoring" / "k8s" / "servicemonitor.yaml")
    service = load(ROOT / "infra" / "k8s" / "base" / "service.yaml")
    namespace = load(ROOT / "infra" / "k8s" / "base" / "namespace.yaml")["metadata"]["name"]
    assert monitor["spec"]["selector"]["matchLabels"].items() <= service["metadata"]["labels"].items()
    assert namespace in monitor["spec"]["namespaceSelector"]["matchNames"]
    port_names = {p["name"] for p in service["spec"]["ports"]}
    assert {e["port"] for e in monitor["spec"]["endpoints"]} <= port_names
    # The alerts and the dashboard filter on job="taxi-api": the job label is the Service's name.
    assert 'job="taxi-api"' in (ROOT / "monitoring" / "prometheus" / "alerts.yml").read_text(encoding="utf-8")
    assert service["metadata"]["name"] == "taxi-api"


def test_dashboard_config_map_is_labelled_for_grafana():
    kust = load(ROOT / "monitoring" / "kustomization.yaml")
    (generator,) = kust["configMapGenerator"]
    assert generator["options"]["labels"] == {"grafana_dashboard": "1"}
    for name in generator["files"]:
        assert (ROOT / "monitoring" / name).is_file()


# --- set_image.py: what the Deploy workflow runs ---------------------------------------------

SHA = "a" * 40
OVERLAY = """# comment that must survive
images:
  - name: ghcr.io/najath413/taxi-ml/api
    newTag: 1111111111111111111111111111111111111111   # trailing comment
  - name: taxi-ml/mlflow
    newTag: 3.18.0
"""


def test_set_image_changes_only_the_api_tag():
    new, old = set_image_module().set_tag(OVERLAY, SHA)
    assert old == "1" * 40
    assert f"newTag: {SHA}   # trailing comment" in new
    assert "newTag: 3.18.0" in new and "# comment that must survive" in new
    assert len(new.splitlines()) == len(OVERLAY.splitlines())


def test_set_image_handles_a_renamed_image():
    """EKS pulls from ECR: the entry has newName before newTag."""
    eks = OVERLAY.replace("    newTag: 111", "    newName: 123.dkr.ecr.ap-south-1.amazonaws.com/taxi-ml/api\n    newTag: 111")
    new, _ = set_image_module().set_tag(eks, SHA)
    assert f"newTag: {SHA}" in new and "newName: 123.dkr" in new


@pytest.mark.parametrize("tag", ["latest", "main", "abc1234", "A" * 40])
def test_set_image_refuses_anything_but_a_commit_id(tag):
    with pytest.raises(ValueError):
        set_image_module().set_tag(OVERLAY, tag)


@pytest.mark.parametrize("env", ["local", "aws", "eks"])
def test_set_image_works_on_every_real_overlay(env):
    text = (ROOT / "infra" / "k8s" / "overlays" / env / "kustomization.yaml").read_text(encoding="utf-8")
    new, old = set_image_module().set_tag(text, SHA)
    assert new.replace(SHA, old, 1) == text


# --- The Deploy workflow ----------------------------------------------------------------------


def workflow() -> dict:
    wf = load(ROOT / ".github" / "workflows" / "deploy.yml")
    wf["on"] = wf.pop(True, wf.get("on"))  # YAML 1.1 reads the key `on` as True
    return wf


def test_deploy_runs_only_when_started_by_hand():
    assert set(workflow()["on"]) == {"workflow_dispatch"}, "a deploy is a decision: no push or schedule trigger"


def test_deploy_offers_only_environments_that_exist():
    wf = workflow()
    options = wf["on"]["workflow_dispatch"]["inputs"]["environment"]["options"]
    overlays = {p.name for p in (ROOT / "infra" / "k8s" / "overlays").iterdir() if p.is_dir()}
    assert set(options) <= overlays
    gitops_envs = {p.name for p in (GITOPS / "apps").iterdir() if p.is_dir()}
    assert set(options) <= gitops_envs, "an environment without an Argo CD app would never apply the change"


def test_deploy_has_least_privilege_and_no_parallel_runs():
    wf = workflow()
    assert wf["permissions"] == {"contents": "write", "packages": "read", "actions": "read"}
    assert wf["concurrency"]["cancel-in-progress"] is False, "never cancel a deploy half-way"
    text = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    run_lines = [line for line in text.splitlines() if "${{ inputs." in line and "run:" not in line]
    assert all(line.strip().startswith(("group:", "name:", "ENVIRONMENT:", "REQUESTED:")) for line in run_lines), (
        "pass inputs to shell steps through env:, never as ${{ }} inside run: (script injection)"
    )
