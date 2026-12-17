"""
### Taxi duration: monthly monitoring, with automatic retraining

    download → validate → version_data → monitor → needs_retraining → retrain → reload_api

| task | does | if it fails / says no |
|---|---|---|
| download | downloads the new month (skips it if already there) | retried 2× (network) |
| validate | data quality gate (src/validate.py) | **stops**: no conclusions from bad data |
| version_data | `dvc add data/raw` + `dvc push`: the month becomes part of a data version | retried 2× (network) |
| monitor | src/monitor.py: drift + real error of @production on the new month, report in MLflow | stops |
| needs_retraining | reads the monitor's decision (or `force_retrain`) | "OK" → the rest is **skipped** (pink): nothing to do |
| retrain | starts **taxi_training** with test_month = the new month, waits for it to finish | fails if training fails |
| reload_api | asks the API to load @production again (`POST /reload`) | skipped if the API isn't running |

Retraining is only a proposal: taxi_training's register step still keeps the current model unless
the new one is at least 1% better on the new month.

`force_retrain` (off by default) retrains even when the monitor says OK: to test the whole path, or
when people know something the numbers don't show yet (e.g. new fares from next month).

Trigger it with the month whose trips (with real durations) just became available, e.g. 2025-05.
NYC publishes a month about 2 months later; a real setup would run this on a monthly schedule.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from airflow.providers.standard.operators.bash import BashOperator
from airflow.providers.standard.operators.trigger_dagrun import TriggerDagRunOperator
from airflow.sdk import DAG, Param, task

PROJECT = "/opt/project"  # the project folder, mounted from the laptop (docker-compose.yml)
PY = "/opt/ml-venv/bin/python"  # our ML environment, not Airflow's own Python
DVC = "/opt/ml-venv/bin/dvc"
REPORTS = Path(PROJECT) / "reports" / "monitoring"  # src/monitor.py writes <month>.json here
API_URL = "http://api:8000"  # the API container (Docker Compose name)


def step(task_id: str, command: str, retries: int = 0, **kwargs) -> BashOperator:
    """One pipeline step = one shell command, run in the project folder."""
    return BashOperator(
        task_id=task_id,
        bash_command=command,
        cwd=PROJECT,
        env={"MONTH": "{{ params.month }}"},
        append_env=True,  # keep the container's variables too (MLflow address, storage keys)
        retries=retries,
        retry_delay=timedelta(seconds=30),
        **kwargs,
    )


with DAG(
    dag_id="taxi_monitoring",
    description="new month → drift + real error → retrain if needed → reload the API",
    doc_md=__doc__,
    schedule=None,  # started by hand (one click per month); see the note above for a real schedule
    start_date=datetime(2025, 1, 1),
    catchup=False,
    max_active_runs=1,  # one month at a time: each may start a training
    params={
        "month": Param("2025-05", type="string", pattern=r"^\d{4}-\d{2}$", description="YYYY-MM: the new month to check."),
        "force_retrain": Param(False, type="boolean", description="Retrain even if the monitor says OK (testing, emergencies)."),
    },
    tags=["taxi", "monitoring"],
) as dag:
    download = step("download", f"{PY} src/download_data.py --months $MONTH", retries=2)
    validate = step("validate", f"{PY} -m src.validate --months $MONTH")
    version_data = step("version_data", f"{DVC} add data/raw && {DVC} push -r docker", retries=2)
    monitor = step("monitor", f"{PY} -m src.monitor --month $MONTH")

    @task.short_circuit
    def needs_retraining(**context) -> bool:
        """True = go on to retrain. False = skip the rest (Airflow shows them as 'skipped')."""
        month = context["params"]["month"]
        result = json.loads((REPORTS / f"{month}.json").read_text(encoding="utf-8"))
        print(f"{month} vs {result['reference_month']} (model v{result['model_version']}):")
        print(f"  RMSE {result['rmse']} vs {result['rmse_reference']} ({result['error_increase']:+.1%})")
        print(f"  drifted columns: {result['drifted'] or 'none'}")
        print("  RETRAIN: " + "; ".join(result["reasons"]) if result["retrain"] else "  OK: no retraining needed")
        if context["params"]["force_retrain"] and not result["retrain"]:
            print("  force_retrain is on: retraining anyway")
            return True
        return result["retrain"]

    retrain = TriggerDagRunOperator(
        task_id="retrain",
        trigger_dag_id="taxi_training",
        conf={"test_month": "{{ params.month }}"},  # learn from the 2 months before, test on the new one
        wait_for_completion=True,  # this run finishes only when the training has
        deferrable=True,  # while waiting, hand the wait to Airflow's triggerer: no worker slot used
        poke_interval=60,
        failed_states=["failed"],
    )

    # Exit code 99 = "skipped" in Airflow: no API here is not an error, it loads @production at startup
    reload_api = step(
        "reload_api",
        f"if ! curl -fsS --max-time 5 {API_URL}/health > /dev/null; then "
        "echo 'API not running: it loads @production when it starts'; exit 99; fi; "
        f"curl -fsS --max-time 120 -X POST {API_URL}/reload",
    )

    download >> validate >> version_data >> monitor >> needs_retraining() >> retrain >> reload_api
