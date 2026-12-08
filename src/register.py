"""Register a model in the MLflow Model Registry and make it @production, only if it's better.

Champion vs challenger:
    champion   = the model behind models:/taxi-duration@production right now
    challenger = the best finished run in the experiment (lowest rmse_val), or --run-id

Both are scored on the SAME data (data/processed/val.parquet) at the same moment.
We don't trust old logged scores: they may have been measured on a different month.
The challenger only replaces the champion if its error is lower.

Usage (from the project folder, MLflow running):
    python -m src.register                    # best run vs current production
    python -m src.register --run-id <id>      # a specific run vs current production

The API (Phase 4) loads:  models:/taxi-duration@production
"""

from __future__ import annotations

import argparse

import mlflow
from mlflow import MlflowClient
from mlflow.exceptions import MlflowException
from sklearn.metrics import root_mean_squared_error

from src.prepare import FEATURES, TARGET
from src.train import EXPERIMENT, TRACKING_URI, check_server, load_split

MODEL_NAME = "taxi-duration"  # the name in the registry
ALIAS = "production"  # the tag the API looks for


def best_run_id() -> str:
    """The finished run with the lowest validation error (parent tuning runs have no rmse_val, so they're skipped)."""
    runs = mlflow.search_runs(
        experiment_names=[EXPERIMENT],
        filter_string="metrics.rmse_val > 0 and attributes.status = 'FINISHED'",
        order_by=["metrics.rmse_val ASC"],
        max_results=1,
    )
    if runs.empty:
        raise SystemExit("No finished runs found. Train first: python -m src.train")
    return runs.iloc[0]["run_id"]


def score(model_uri: str, val) -> float:
    """Load a model from MLflow exactly like the API will, and measure it on the validation data."""
    model = mlflow.pyfunc.load_model(model_uri)
    return root_mean_squared_error(val[TARGET], model.predict(val[FEATURES]))


def current_champion(client: MlflowClient):
    try:
        return client.get_model_version_by_alias(MODEL_NAME, ALIAS)
    except MlflowException:
        return None  # nothing registered yet, or no version has the alias


def main() -> None:
    parser = argparse.ArgumentParser(description="Promote a model to @production if it beats the current one.")
    parser.add_argument("--run-id", help="run to consider (default: best run in the experiment)")
    args = parser.parse_args()

    check_server(TRACKING_URI)
    mlflow.set_tracking_uri(TRACKING_URI)
    client = MlflowClient()
    val = load_split("val")

    run_id = args.run_id or best_run_id()
    challenger_rmse = score(f"runs:/{run_id}/model", val)
    print(f"Challenger: run {run_id}  val RMSE {challenger_rmse:.3f}")

    champion = current_champion(client)
    if champion is None:
        print(f"Champion:   none yet (no {MODEL_NAME}@{ALIAS})")
    elif champion.run_id == run_id:
        print(f"Champion:   version {champion.version} is already this run. Nothing to do.")
        return
    else:
        champion_rmse = score(f"models:/{MODEL_NAME}@{ALIAS}", val)
        print(f"Champion:   version {champion.version} (run {champion.run_id})  val RMSE {champion_rmse:.3f}")
        if challenger_rmse >= champion_rmse:
            print(f"Challenger is NOT better -> keep version {champion.version} as @{ALIAS}.")
            return

    # Register: creates "taxi-duration" the first time, then version 1, 2, 3...
    version = mlflow.register_model(f"runs:/{run_id}/model", MODEL_NAME)
    client.set_model_version_tag(MODEL_NAME, version.version, "rmse_val", f"{challenger_rmse:.4f}")
    # Move the alias: from now on models:/taxi-duration@production means this version
    client.set_registered_model_alias(MODEL_NAME, ALIAS, version.version)
    print(f"Promoted: {MODEL_NAME} version {version.version} is now @{ALIAS}")


if __name__ == "__main__":
    main()
