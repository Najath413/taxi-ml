"""
### Taxi duration: training pipeline

    plan_months → download → validate → version_data → prepare → tune → register

| task | does | if it fails |
|---|---|---|
| plan_months | test month from the trigger form → train = 2 months before, val = 1 month before | — |
| download | downloads the 3 months (skips files already there) | retried 2× (network) |
| validate | data quality gate (src/validate.py) | **stops**: no training on bad data |
| version_data | `dvc add data/raw` + `dvc push`: new data version in s3://dvc | retried 2× (network) |
| prepare | cleans data, builds features, writes train/val/test + metadata.json | stops |
| tune | Optuna: N XGBoost settings, each logged to MLflow | stops |
| register | best new run vs @production on the test month, promote only if ≥1% better | stops |

Each task runs one of our scripts with the ML environment (/opt/ml-venv), in the project folder
mounted at /opt/project. Exit code 0 = success, anything else = failed (and the tasks after it don't run).

Trigger it with a test month, e.g. 2025-04 → trains on Feb, validates on Mar, tests on Apr:
that's "retraining on newer data", the same pipeline with a window moved forward.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, Param, task

PROJECT = "/opt/project"  # the project folder, mounted from the laptop (docker-compose.yml)
PY = "/opt/ml-venv/bin/python"  # our ML environment, not Airflow's own Python
DVC = "/opt/ml-venv/bin/dvc"


def shift_month(month: str, delta: int) -> str:
    """'2025-03', -2 -> '2025-01'.  Works across years: '2025-01', -1 -> '2024-12'."""
    year, mon = map(int, month.split("-"))
    index = year * 12 + (mon - 1) + delta
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


# The months chosen by plan_months, handed to every script as environment variables
MONTHS = "ti.xcom_pull(task_ids='plan_months')"
MONTH_ENV = {
    "TRAIN_MONTH": "{{ " + MONTHS + "['train'] }}",
    "VAL_MONTH": "{{ " + MONTHS + "['val'] }}",
    "TEST_MONTH": "{{ " + MONTHS + "['test'] }}",
}


def step(task_id: str, command: str, retries: int = 0) -> BashOperator:
    """One pipeline step = one shell command, run in the project folder."""
    return BashOperator(
        task_id=task_id,
        bash_command=command,
        cwd=PROJECT,
        env=MONTH_ENV,
        append_env=True,  # keep the container's variables too (MLflow address, storage keys)
        retries=retries,
        retry_delay=timedelta(seconds=30),
    )


with DAG(
    dag_id="taxi_training",
    description="download → validate → version → prepare → tune → register",
    doc_md=__doc__,
    schedule=None,  # started by hand, or by taxi_monitoring when a new month needs retraining
    start_date=datetime(2025, 1, 1),
    catchup=False,
    max_active_runs=1,  # never two trainings at once: they'd overwrite each other's files
    params={
        "test_month": Param("2025-03", type="string", pattern=r"^\d{4}-\d{2}$", description="YYYY-MM. Train = 2 months before, val = 1 before."),
        "trials": Param(20, type="integer", minimum=1, maximum=100, description="How many settings Optuna tries."),
    },
    tags=["taxi", "training"],
) as dag:

    @task
    def plan_months(**context) -> dict:
        test = context["params"]["test_month"]
        months = {"train": shift_month(test, -2), "val": shift_month(test, -1), "test": test}
        print(f"Months for this run: {months}")
        return months  # saved as an XCom: a small value the next tasks can read

    plan = plan_months()

    download = step("download", f"{PY} src/download_data.py --months $TRAIN_MONTH $VAL_MONTH $TEST_MONTH", retries=2)
    validate = step("validate", f"{PY} -m src.validate --months $TRAIN_MONTH $VAL_MONTH $TEST_MONTH")
    version_data = step("version_data", f"{DVC} add data/raw && {DVC} push -r docker", retries=2)
    prepare = step("prepare", f"{PY} -m src.prepare --train-month $TRAIN_MONTH --val-month $VAL_MONTH --test-month $TEST_MONTH")
    tune = step("tune", f"{PY} -m src.tune --trials {{{{ params.trials }}}}")
    register = step("register", f"{PY} -m src.register")

    # The order: each arrow = "only start when the one before succeeded"
    plan >> download >> validate >> version_data >> prepare >> tune >> register
