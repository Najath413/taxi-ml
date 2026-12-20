"""Monthly check of the production model: did the trips change (drift), and is the model still right?

The API's own health (up? fast? errors?) is watched live by Prometheus (monitoring/). This script
answers a different question, once a new month of trips (with their REAL durations) is available:

    1. DATA DRIFT   do the new trips look different from the ones the model was checked on?
                    Per column (distance, hour, weekday, pickup zone, drop-off zone), Evidently
                    measures how far the two distributions are apart. Early warning: needs no
                    real trip times, works even before we know how wrong the model is.
    2. REAL ERROR   now that the real trip times are known: the RMSE (typical error, minutes) of the
                    @production model on the new month, compared with its RMSE on the reference
                    month (the test month it was promoted on, MLflow tag test_month).

    RETRAIN if  >= DRIFT_SHARE of the input columns drifted  OR  the error grew more than MAX_ERROR_INCREASE.
    Retraining is only a proposal: src.register still promotes the new model only if it's 1% better.

Usage (from the project folder, MLflow running, the month in data/raw). Runs in the Airflow image
(Linux), like the rest of the pipeline: XGBoost on Windows can't read models saved on Linux.
    docker compose run --rm --no-deps -w /opt/project --entrypoint /opt/ml-venv/bin/python airflow -m src.monitor --month 2025-05
    ... -m src.monitor --month 2025-01 --reference-month 2025-04

Writes reports/monitoring/<month>.html (open in a browser) and <month>.json, and logs both plus the
numbers to the MLflow experiment "taxi-monitoring" (one run per check, so months can be compared).
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import asdict, dataclass, field

# Evidently reports anonymous usage statistics by default; DO_NOT_TRACK switches that off
# (checked in evidently/telemetry.py). Must be set before evidently is imported.
os.environ.setdefault("DO_NOT_TRACK", "1")

import pandas.core.dtypes.common as _pandas_common

# Evidently 0.7.23 (the newest) imports a pandas function that pandas 3 removed, at import time,
# in a module we never use (legacy data-integrity tests). Without this line `import evidently`
# fails with pandas 3.1. Anything that really CALLED it would fail loudly, not silently.
# Remove once Evidently supports pandas 3 (tests/test_monitor.py checks drift still works).
if not hasattr(_pandas_common, "infer_dtype_from_object"):

    def _removed_in_pandas_3(*args, **kwargs):
        raise NotImplementedError("pandas.core.dtypes.common.infer_dtype_from_object was removed in pandas 3")

    _pandas_common.infer_dtype_from_object = _removed_in_pandas_3

import mlflow
import pandas as pd
from evidently import DataDefinition, Dataset, Regression, Report
from evidently.presets import DataDriftPreset, RegressionPreset
from mlflow import MlflowClient
from sklearn.metrics import root_mean_squared_error

from src.prepare import FEATURES, ROOT, TARGET, build_features, clean, read_month
from src.register import ALIAS, MODEL_NAME
from src.train import TRACKING_URI, check_server

EXPERIMENT = "taxi-monitoring"
REPORTS_DIR = ROOT / "reports" / "monitoring"

# What we compare. Zones as text: 265 zone IDs are categories, not amounts (zone 200 isn't "more" than 100).
NUMERICAL = ["trip_distance"]
CATEGORICAL = ["hour", "weekday", "PULocationID", "DOLocationID"]
INPUTS = NUMERICAL + CATEGORICAL
PREDICTION = "prediction"

# The rules (why these numbers: see the module docstring and monitoring/README.md)
DRIFT_SHARE = 0.5  # retrain when at least half of the input columns drifted (Evidently's default)
MAX_ERROR_INCREASE = 0.10  # retrain when the RMSE is more than 10% worse than on the reference month


@dataclass
class Result:
    month: str
    reference_month: str
    model_version: str
    trips: int
    reference_trips: int
    rmse: float
    rmse_reference: float
    error_increase: float  # 0.17 = 17% worse than on the reference month
    drift_scores: dict[str, float]  # column -> distance between the months (bigger = more different)
    drifted: list[str]  # columns whose distance is above Evidently's threshold
    drift_share: float  # share of the INPUT columns that drifted
    retrain: bool
    reasons: list[str] = field(default_factory=list)


def load_month(taxi: str, month: str) -> pd.DataFrame:
    """One month of clean trips with the model's features AND the raw zone columns we compare."""
    df = build_features(clean(read_month(taxi, month), month))
    df["PULocationID"] = df["PULocationID"].astype(str)
    df["DOLocationID"] = df["DOLocationID"].astype(str)
    return df[list(dict.fromkeys(INPUTS + FEATURES + [TARGET]))].reset_index(drop=True)


def column_drift(reference: pd.DataFrame, current: pd.DataFrame, columns: list[str]) -> tuple[dict, list, object]:
    """Evidently's drift check per column -> ({column: score}, [drifted columns], the report snapshot).

    Evidently picks the test by column type and size; with our ~45,000 trips a month:
      numbers     Wasserstein distance (normed): how far the values had to "move"; drifted if >= 0.1
      categories  Jensen-Shannon distance: how different the shares per category are; drifted if >= 0.1
    Small samples get p-value tests instead (drifted if p < 0.05).
    """
    numerical = [c for c in columns if c in NUMERICAL or c in (TARGET, PREDICTION)]
    definition = DataDefinition(
        numerical_columns=numerical,
        categorical_columns=[c for c in columns if c not in numerical],
        regression=[Regression(target=TARGET, prediction=PREDICTION)] if {TARGET, PREDICTION} <= set(columns) else None,
    )
    presets = [DataDriftPreset(columns=columns)]
    if definition.regression:
        presets.append(RegressionPreset())  # error charts: predicted vs real, error per value
    snapshot = Report(presets).run(
        Dataset.from_pandas(current[columns], data_definition=definition),
        Dataset.from_pandas(reference[columns], data_definition=definition),
    )
    scores, drifted = {}, []
    for metric in snapshot.dict()["metrics"]:
        config = metric["config"]
        if not config["type"].endswith(":ValueDrift"):
            continue
        column, value, threshold = config["column"], float(metric["value"]), config["threshold"]
        scores[column] = round(value, 4)
        if (value < threshold) if "p_value" in config["method"] else (value >= threshold):
            drifted.append(column)
    return scores, drifted, snapshot


def decide(drift_share: float, error_increase: float) -> tuple[bool, list[str]]:
    """Retrain? Either reason is enough. Returns (retrain, the reasons in words)."""
    reasons = []
    if drift_share >= DRIFT_SHARE:
        reasons.append(f"{drift_share:.0%} of the input columns drifted (limit {DRIFT_SHARE:.0%})")
    if error_increase > MAX_ERROR_INCREASE:
        reasons.append(f"error {error_increase:+.1%} vs the reference month (limit +{MAX_ERROR_INCREASE:.0%})")
    return bool(reasons), reasons


def run(month: str, reference_month: str | None = None, taxi: str = "green") -> Result:
    """Check `month` with the @production model; log to MLflow; write the reports. Used by Airflow too."""
    check_server(TRACKING_URI)
    mlflow.set_tracking_uri(TRACKING_URI)
    version = MlflowClient().get_model_version_by_alias(MODEL_NAME, ALIAS)
    reference_month = reference_month or version.tags.get("test_month")
    if not reference_month:
        raise SystemExit(f"{MODEL_NAME} v{version.version} has no test_month tag: pass --reference-month")
    print(f"Model {MODEL_NAME}@{ALIAS} = v{version.version}. Reference month {reference_month}, new month {month}.")

    model = mlflow.pyfunc.load_model(f"models:/{MODEL_NAME}@{ALIAS}")
    reference, current = load_month(taxi, reference_month), load_month(taxi, month)
    for df in (reference, current):
        df[PREDICTION] = model.predict(df[FEATURES])
    rmse_reference = root_mean_squared_error(reference[TARGET], reference[PREDICTION])
    rmse = root_mean_squared_error(current[TARGET], current[PREDICTION])
    error_increase = rmse / rmse_reference - 1

    scores, drifted, snapshot = column_drift(reference, current, INPUTS + [TARGET, PREDICTION])
    drift_share = sum(c in drifted for c in INPUTS) / len(INPUTS)
    retrain, reasons = decide(drift_share, error_increase)
    result = Result(
        month=month,
        reference_month=reference_month,
        model_version=str(version.version),
        trips=len(current),
        reference_trips=len(reference),
        rmse=round(rmse, 4),
        rmse_reference=round(rmse_reference, 4),
        error_increase=round(error_increase, 4),
        drift_scores=scores,
        drifted=drifted,
        drift_share=drift_share,
        retrain=retrain,
        reasons=reasons,
    )

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    html, summary = REPORTS_DIR / f"{month}.html", REPORTS_DIR / f"{month}.json"
    snapshot.save_html(str(html))
    summary.write_text(json.dumps(asdict(result), indent=2) + "\n", encoding="utf-8")

    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=f"{month} vs {reference_month}"):
        mlflow.log_params({"month": month, "reference_month": reference_month, "model_version": version.version})
        mlflow.log_metrics(
            {
                "rmse": rmse,
                "rmse_reference": rmse_reference,
                "error_increase": error_increase,
                "drift_share": drift_share,
                "retrain": int(retrain),
                **{f"drift_{column}": score for column, score in scores.items()},
            }
        )
        mlflow.set_tag("decision", "retrain" if retrain else "ok")
        mlflow.log_artifact(str(html))
        mlflow.log_artifact(str(summary))

    print(f"  trips: {len(current):,} (reference {len(reference):,})")
    print(f"  RMSE:  {rmse:.3f} min vs {rmse_reference:.3f} on {reference_month}  ({error_increase:+.1%})")
    for column, score in scores.items():
        flag = "DRIFT" if column in drifted else "ok"
        print(f"  {column:<14} {score:.3f}  {flag}")
    print(f"  input columns drifted: {drift_share:.0%}")
    print(f"Decision: {'RETRAIN, ' + '; '.join(reasons) if retrain else 'OK, no retraining needed'}")
    print(f"Report:   {html.relative_to(ROOT)}")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Check a new month for drift and real error of the @production model.")
    parser.add_argument("--month", required=True, help="the new month, e.g. 2025-05 (must be in data/raw)")
    parser.add_argument("--reference-month", help="compare with this month (default: the model's test_month tag)")
    parser.add_argument("--taxi", default="green", choices=["green", "yellow"])
    args = parser.parse_args()
    run(args.month, args.reference_month, args.taxi)


if __name__ == "__main__":
    main()
