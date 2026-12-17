"""The two Airflow DAGs must fit together: names, settings and files they share.

Airflow isn't installed on the laptop or in CI (it lives in the Airflow image), so these tests read
the DAG files as Python source instead of running them. They catch the quiet mistakes: a renamed
DAG or setting would make taxi_monitoring start nothing, or start training with a wrong month.
"""

import ast
import re
from dataclasses import fields
from pathlib import Path

from src import monitor

PIPELINES = Path(__file__).resolve().parent.parent / "pipelines"


def calls(path: Path, name: str) -> list[ast.Call]:
    """Every call of `name(...)` in a file, e.g. all DAG(...) or TriggerDagRunOperator(...) calls."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == name]


def keyword(call: ast.Call, name: str):
    return next(k.value for k in call.keywords if k.arg == name)


def dag_info(path: Path) -> tuple[str, set[str]]:
    """(dag_id, names of its params) of the one DAG in a file."""
    (dag,) = calls(path, "DAG")
    params = keyword(dag, "params")
    return ast.literal_eval(keyword(dag, "dag_id")), {ast.literal_eval(k) for k in params.keys}


def test_monitoring_starts_the_training_dag_with_a_setting_it_knows():
    training_id, training_params = dag_info(PIPELINES / "taxi_training.py")
    (trigger,) = calls(PIPELINES / "taxi_monitoring.py", "TriggerDagRunOperator")
    assert ast.literal_eval(keyword(trigger, "trigger_dag_id")) == training_id
    conf = keyword(trigger, "conf")
    assert {ast.literal_eval(k) for k in conf.keys} <= training_params
    # The month checked becomes the training's test month: the challenger is judged on it
    assert ast.literal_eval(conf.values[0]) == "{{ params.month }}"


def test_monitoring_reads_the_report_where_monitor_writes_it():
    source = (PIPELINES / "taxi_monitoring.py").read_text(encoding="utf-8")
    assert 'Path(PROJECT) / "reports" / "monitoring"' in source
    assert monitor.REPORTS_DIR.relative_to(monitor.ROOT).as_posix() == "reports/monitoring"


def test_monitoring_only_reads_fields_the_monitor_writes():
    source = (PIPELINES / "taxi_monitoring.py").read_text(encoding="utf-8")
    used = set(re.findall(r"result\[['\"](\w+)['\"]\]", source))
    assert "retrain" in used
    assert used <= {f.name for f in fields(monitor.Result)}


def test_each_dag_runs_one_at_a_time():
    for path in PIPELINES.glob("taxi_*.py"):
        (dag,) = calls(path, "DAG")
        assert ast.literal_eval(keyword(dag, "max_active_runs")) == 1, path.name


def test_force_retrain_exists_and_is_off_by_default():
    (dag,) = calls(PIPELINES / "taxi_monitoring.py", "DAG")
    params = keyword(dag, "params")
    force = dict(zip((ast.literal_eval(k) for k in params.keys), params.values, strict=True))["force_retrain"]
    assert ast.literal_eval(force.args[0]) is False, "an automatic pipeline must not retrain every month by default"
