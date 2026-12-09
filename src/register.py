"""Register a model in the MLflow Model Registry and make it @production, only if it's clearly better.

Champion vs challenger:
    champion   = the model behind models:/taxi-duration@production right now
    challenger = the best finished run trained on the current data (lowest rmse_val), or --run-id

Both are scored on the SAME data, the TEST month (data/processed/test.parquet), at the same moment.
Why test and not val? The challenger was PICKED because it had the lowest val error out of many
runs, so its val score is a bit lucky (optimistic). The test month played no part in choosing,
so it gives an honest score. train.py and tune.py never read test.parquet.

The challenger is promoted only if it passes BOTH gates:
    1. it beats the baseline (always predicting the average trip time), so it learned something
    2. it is at least --min-improvement (default 1%) better than the champion. Smaller differences
       are mostly noise (another random seed could flip them), and every model swap has a cost
       (a deploy, a risk), so we don't swap for a tiny, maybe-not-real gain.

Usage (from the project folder, MLflow running):
    python -m src.register                            # best run vs current production
    python -m src.register --run-id <id>              # a specific run vs current production
    python -m src.register --min-improvement 0.02     # require 2%

The API (Phase 4) loads:  models:/taxi-duration@production
"""

from __future__ import annotations

import argparse

import mlflow
import numpy as np
from mlflow import MlflowClient
from mlflow.exceptions import MlflowException
from sklearn.metrics import root_mean_squared_error

from src.prepare import FEATURES, TARGET
from src.train import EXPERIMENT, TRACKING_URI, check_server, load_metadata, load_split

MODEL_NAME = "taxi-duration"  # the name in the registry
ALIAS = "production"  # the tag the API looks for
MIN_IMPROVEMENT = 0.01  # challenger must be at least 1% better than the champion


def decide(challenger: float, champion: float | None, baseline: float, min_improvement: float) -> tuple[bool, str]:
    """The promotion rule, on test RMSE values (lower = better). Returns (promote?, reason)."""
    if challenger >= baseline:
        return False, f"not better than the baseline ({baseline:.3f}): it learned nothing useful"
    if champion is None:
        return True, "no champion yet, and it beats the baseline"
    improvement = (champion - challenger) / champion  # e.g. 0.015 = 1.5% lower error
    if improvement < min_improvement:
        return False, f"{improvement:+.2%} vs the champion, needs at least +{min_improvement:.0%}"
    return True, f"{improvement:+.2%} vs the champion (needs +{min_improvement:.0%})"


def best_run_id(meta: dict) -> str:
    """The finished run with the lowest validation error, among runs trained on the CURRENT data.

    Validation scores are only comparable if they were measured on the same month: a run trained
    on older months was scored on a different validation month. So we only look at runs with the
    same train/val months and the same DVC data version as data/processed/metadata.json.
    (Parent tuning runs have no rmse_val, so they're skipped too.)
    """
    filters = ["metrics.rmse_val > 0", "attributes.status = 'FINISHED'"]
    for key in ["train_month", "val_month", "raw_version"]:
        filters.append(f"params.data_{key} = '{meta.get(key, 'unknown')}'")
    runs = mlflow.search_runs(
        experiment_names=[EXPERIMENT],
        filter_string=" and ".join(filters),
        order_by=["metrics.rmse_val ASC"],
        max_results=1,
    )
    if runs.empty:
        raise SystemExit(
            f"No finished runs trained on the current data (train {meta.get('train_month')}, "
            f"val {meta.get('val_month')}). Train first: python -m src.train  or  python -m src.tune"
        )
    return runs.iloc[0]["run_id"]


def model_uri_for_run(run_id: str) -> str:
    """The run's saved model, as models:/m-<id>.

    In MLflow 3 a model is its own object ("logged model", stored under models/m-<id>/), not a
    folder inside the run. We use its ID directly instead of the runs:/<id>/model shortcut: that
    shortcut first looks inside the run's folder, and with S3 storage the server answers that miss
    with an error (500) that the client retries for minutes before falling back.
    """
    run = mlflow.get_run(run_id)
    outputs = run.outputs.model_outputs if run.outputs else []
    if not outputs:
        raise SystemExit(f"Run {run_id} has no saved model.")
    return f"models:/{outputs[0].model_id}"


def score(model_uri: str, test) -> float:
    """Load a model from MLflow exactly like the API will, and measure it on the test month."""
    model = mlflow.pyfunc.load_model(model_uri)
    return root_mean_squared_error(test[TARGET], model.predict(test[FEATURES]))


def current_champion(client: MlflowClient):
    try:
        return client.get_model_version_by_alias(MODEL_NAME, ALIAS)
    except MlflowException:
        return None  # nothing registered yet, or no version has the alias


def main() -> None:
    parser = argparse.ArgumentParser(description="Promote a model to @production if it clearly beats the current one.")
    parser.add_argument("--run-id", help="run to consider (default: best run in the experiment)")
    parser.add_argument("--min-improvement", type=float, default=MIN_IMPROVEMENT, help="e.g. 0.01 = 1%% (default)")
    args = parser.parse_args()

    check_server(TRACKING_URI)
    mlflow.set_tracking_uri(TRACKING_URI)
    client = MlflowClient()
    test = load_split("test")
    meta = load_metadata()
    test_month = meta.get("test_month", "unknown")
    # Baseline: always predict the average TRAINING trip time (no model at all)
    baseline = root_mean_squared_error(test[TARGET], np.full(len(test), load_split("train")[TARGET].mean()))
    print(f"Scoring on the test month {test_month} ({len(test):,} trips). Baseline RMSE {baseline:.3f}")

    run_id = args.run_id or best_run_id(meta)
    challenger_uri = model_uri_for_run(run_id)
    challenger_rmse = score(challenger_uri, test)
    val_rmse = mlflow.get_run(run_id).data.metrics.get("rmse_val", float("nan"))
    print(f"Challenger: run {run_id}  test RMSE {challenger_rmse:.3f}  (its val RMSE was {val_rmse:.3f})")

    champion = current_champion(client)
    champion_rmse = None
    if champion is None:
        print(f"Champion:   none yet (no {MODEL_NAME}@{ALIAS})")
    elif champion.run_id == run_id:
        print(f"Champion:   version {champion.version} is already this run. Nothing to do.")
        return
    else:
        champion_rmse = score(f"models:/{MODEL_NAME}@{ALIAS}", test)
        print(f"Champion:   version {champion.version} (run {champion.run_id})  test RMSE {champion_rmse:.3f}")

    promote, reason = decide(challenger_rmse, champion_rmse, baseline, args.min_improvement)
    if not promote:
        kept = f"keep version {champion.version} as @{ALIAS}" if champion else "nothing promoted"
        print(f"Decision:   NOT promoted, {reason} -> {kept}.")
        return

    # Register: creates "taxi-duration" the first time, then version 1, 2, 3...
    version = mlflow.register_model(challenger_uri, MODEL_NAME)
    tags = {"rmse_test": f"{challenger_rmse:.4f}", "test_month": test_month, "rmse_val": f"{val_rmse:.4f}"}
    for key, value in tags.items():
        client.set_model_version_tag(MODEL_NAME, version.version, key, value)
    # Move the alias: from now on models:/taxi-duration@production means this version
    client.set_registered_model_alias(MODEL_NAME, ALIAS, version.version)
    print(f"Decision:   PROMOTED, {reason} -> {MODEL_NAME} version {version.version} is now @{ALIAS}")


if __name__ == "__main__":
    main()
