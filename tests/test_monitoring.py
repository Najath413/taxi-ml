"""Rules for the monitoring files (monitoring/): they must match what the API really exports.

A renamed metric breaks nothing loudly: the dashboard panel just goes blank and the alert can never
fire. These tests catch that. (The alert LOGIC is tested by promtool: monitoring/prometheus/alerts_test.yml.)
"""

import json
import re
from pathlib import Path

import yaml
from prometheus_client import REGISTRY

import serving.metrics  # noqa: F401  (registers the API's metrics)

ROOT = Path(__file__).resolve().parent.parent
MONITORING = ROOT / "monitoring"
DASHBOARDS = sorted((MONITORING / "grafana" / "dashboards").glob("*.json"))
METRIC = re.compile(r"\b(taxi_api_[a-z_]+)")


def api_metric_names() -> set[str]:
    """Every series name the API exports, e.g. taxi_api_request_duration_seconds_bucket."""
    names = set()
    for family in REGISTRY.collect():
        names.add(family.name)
        names.update(sample.name for sample in family.samples)
        if family.type == "histogram":  # buckets show up only once something was observed
            names.update(f"{family.name}_{suffix}" for suffix in ("bucket", "count", "sum"))
        if family.type == "counter":
            names.add(f"{family.name}_total")
    return names


def dashboard_queries(path: Path) -> list[str]:
    board = json.loads(path.read_text(encoding="utf-8"))
    return [t["expr"] for p in board["panels"] for t in p.get("targets", [])]


def alert_queries() -> list[str]:
    rules = yaml.safe_load((MONITORING / "prometheus" / "alerts.yml").read_text(encoding="utf-8"))
    return [r["expr"] for group in rules["groups"] for r in group["rules"]]


def test_there_is_a_dashboard():
    assert DASHBOARDS, "expected monitoring/grafana/dashboards/*.json"


def test_dashboards_and_alerts_only_use_metrics_the_api_exports():
    exported = api_metric_names()
    queries = alert_queries() + [q for path in DASHBOARDS for q in dashboard_queries(path)]
    used = {name for q in queries for name in METRIC.findall(q)}
    assert used, "expected the queries to use taxi_api_* metrics"
    assert used <= exported, f"not exported by serving/metrics.py: {sorted(used - exported)}"


def test_dashboards_use_the_provisioned_data_source():
    source = yaml.safe_load((MONITORING / "grafana" / "provisioning" / "datasources" / "prometheus.yml").read_text(encoding="utf-8"))
    uids = {d["uid"] for d in source["datasources"]}
    for path in DASHBOARDS:
        board = json.loads(path.read_text(encoding="utf-8"))
        for panel in board["panels"]:
            if panel["type"] == "row":
                continue
            assert panel["datasource"]["uid"] in uids, f"{path.name}: panel '{panel['title']}' uses an unknown data source"


def test_every_alert_says_how_bad_and_what_happened():
    rules = yaml.safe_load((MONITORING / "prometheus" / "alerts.yml").read_text(encoding="utf-8"))
    for group in rules["groups"]:
        for rule in group["rules"]:
            assert rule["labels"]["severity"] in {"critical", "warning"}, rule["alert"]
            assert {"summary", "description"} <= rule["annotations"].keys(), rule["alert"]
            assert "for" in rule, f"{rule['alert']}: without `for:` a single blip raises the alarm"


def test_every_alert_has_a_test():
    tests = yaml.safe_load((MONITORING / "prometheus" / "alerts_test.yml").read_text(encoding="utf-8"))
    tested = {
        case["alertname"]
        for t in tests["tests"]
        for case in t.get("alert_rule_test", [])
        if case.get("exp_alerts")  # a test where the alert is EXPECTED to fire
    }
    rules = yaml.safe_load((MONITORING / "prometheus" / "alerts.yml").read_text(encoding="utf-8"))
    alerts = {r["alert"] for g in rules["groups"] for r in g["rules"]}
    assert alerts <= tested, f"alerts never shown firing in alerts_test.yml: {sorted(alerts - tested)}"
