"""Train a trip-duration model and log the run to MLflow.

Based on notebooks/02_train.ipynb.

Needs the MLflow server running (docker compose up -d) and the processed data
(python -m src.prepare).

Usage (from the project folder):
    python -m src.train                                  # XGBoost, default settings
    python -m src.train --model linreg                   # Linear Regression
    python -m src.train --max-depth 8 --n-estimators 500 # try other XGBoost settings

Every run is saved in MLflow (http://localhost:5000) with:
    parameters  - the settings we chose
    metrics     - rmse_train, rmse_val, rmse_baseline, train_seconds
    model       - the whole Pipeline, ready to load and predict
"""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.request

import mlflow
import mlflow.data
import mlflow.sklearn
import numpy as np
import pandas as pd
from mlflow.models import infer_signature
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LinearRegression
from sklearn.metrics import root_mean_squared_error
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import FunctionTransformer
from xgboost import XGBRegressor

from src.prepare import FEATURES, METADATA_FILE, PROCESSED_DIR, ROOT, TARGET, features_to_dicts

TRACKING_URI = os.getenv("MLFLOW_TRACKING_URI", "http://localhost:5000")
EXPERIMENT = "taxi-duration"

# MLflow saves sklearn models in the "skops" format, which (unlike pickle) refuses to
# load code it doesn't know. These are the non-sklearn types inside our Pipeline:
# our own function and XGBoost's classes. We wrote/installed them, so we trust them.
TRUSTED_TYPES = [
    "src.prepare.features_to_dicts",
    "xgboost.core.Booster",
    "xgboost.sklearn.XGBRegressor",
]


def build_model(name: str, params: dict) -> Pipeline:
    """table -> dicts -> one-hot columns -> model, all saved as ONE object.

    Saving them together means whoever loads the model can never pair it with
    a different encoder than the one it was trained with.
    """
    if name == "linreg":
        estimator = LinearRegression()
    else:
        estimator = XGBRegressor(tree_method="hist", random_state=42, **params)
    return make_pipeline(FunctionTransformer(features_to_dicts), DictVectorizer(), estimator)


def load_split(split: str) -> pd.DataFrame:
    path = PROCESSED_DIR / f"{split}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found. Run first: python -m src.prepare")
    return pd.read_parquet(path)


def load_metadata() -> dict:
    """Which data the processed files came from (written by src.prepare)."""
    if not METADATA_FILE.exists():
        return {}
    return json.loads(METADATA_FILE.read_text())


def log_data_lineage(train: pd.DataFrame, val: pd.DataFrame) -> None:
    """Record WHICH data trained this run, so every model can be traced back to its data."""
    meta = load_metadata()
    # as parameters: easy to see, filter and compare in the runs table
    mlflow.log_params({f"data_{k}": v for k, v in meta.items()})
    # as MLflow datasets: fills the "Dataset" column in the UI, with a fingerprint of the exact rows
    for df, split, context in [(train, "train", "training"), (val, "val", "validation")]:
        month = meta.get(f"{split}_month", "unknown")
        dataset = mlflow.data.from_pandas(
            df, source=str(PROCESSED_DIR / f"{split}.parquet"), targets=TARGET, name=f"{split}-{month}"
        )
        mlflow.log_input(dataset, context=context)


def check_server(uri: str) -> None:
    """Fail in 3 seconds with a clear message, instead of MLflow retrying for minutes."""
    if not uri.startswith("http"):
        return  # a local folder or database, no server needed
    try:
        urllib.request.urlopen(f"{uri}/health", timeout=3)
    except OSError as e:
        raise SystemExit(f"MLflow server not reachable at {uri} ({e}).\nStart it with: docker compose up -d") from e


def train_and_log(
    model_name: str,
    params: dict,
    train: pd.DataFrame,
    val: pd.DataFrame,
    run_name: str | None = None,
    nested: bool = False,
) -> dict:
    """Train one model, log everything to the active MLflow experiment, return the metrics.

    nested=True makes this run a child of the run that is already open (used by tune.py).
    """
    X_train, X_val = train[FEATURES], val[FEATURES]
    y_train, y_val = train[TARGET].to_numpy(), val[TARGET].to_numpy()

    with mlflow.start_run(run_name=run_name, nested=nested) as run:
        # 1. parameters: what we chose BEFORE training
        mlflow.log_params({"model": model_name, **params, "train_rows": len(train), "val_rows": len(val)})
        log_data_lineage(train, val)  # which data: months + DVC version + row fingerprints

        # 2. train
        model = build_model(model_name, params)
        start = time.perf_counter()
        model.fit(X_train, y_train)
        seconds = time.perf_counter() - start

        # 3. metrics: what we measured AFTER training
        metrics = {
            "rmse_train": root_mean_squared_error(y_train, model.predict(X_train)),
            "rmse_val": root_mean_squared_error(y_val, model.predict(X_val)),
            "rmse_baseline": root_mean_squared_error(y_val, np.full(len(y_val), y_train.mean())),
            "train_seconds": seconds,
        }
        mlflow.log_metrics(metrics)

        # 4. the model itself. signature = the input columns/types it expects and what it returns.
        #    code_paths ships src/ with the model, because the pipeline's first step lives in src/prepare.py.
        mlflow.sklearn.log_model(
            model,
            name="model",
            signature=infer_signature(X_val.head(100), model.predict(X_val.head(100))),
            input_example=X_val.head(3),
            code_paths=[str(ROOT / "src")],
            skops_trusted_types=TRUSTED_TYPES,
        )
        metrics["run_id"] = run.info.run_id
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(description="Train a trip-duration model and log it to MLflow.")
    parser.add_argument("--model", default="xgboost", choices=["xgboost", "linreg"])
    parser.add_argument("--n-estimators", type=int, default=300, help="XGBoost: number of trees")
    parser.add_argument("--max-depth", type=int, default=6, help="XGBoost: max questions per tree")
    parser.add_argument("--learning-rate", type=float, default=0.1, help="XGBoost: how much each tree corrects")
    parser.add_argument("--run-name", default=None, help="optional name shown in the MLflow UI")
    args = parser.parse_args()

    params = (
        {}
        if args.model == "linreg"
        else {"n_estimators": args.n_estimators, "max_depth": args.max_depth, "learning_rate": args.learning_rate}
    )

    check_server(TRACKING_URI)
    mlflow.set_tracking_uri(TRACKING_URI)
    mlflow.set_experiment(EXPERIMENT)  # a folder for related runs; created on first use

    train, val = load_split("train"), load_split("val")
    print(f"Training {args.model} {params} on {len(train):,} trips...")
    m = train_and_log(args.model, params, train, val, run_name=args.run_name)

    print(f"  RMSE train:    {m['rmse_train']:.2f} min")
    print(f"  RMSE val:      {m['rmse_val']:.2f} min   (baseline {m['rmse_baseline']:.2f})")
    print(f"  took {m['train_seconds']:.1f}s -> logged to MLflow, run id {m['run_id']}")
    print(f"  view it: {TRACKING_URI}")


if __name__ == "__main__":
    main()
