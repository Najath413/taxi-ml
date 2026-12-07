"""Train a trip-duration model, measure it, and save it.

Based on notebooks/02_train.ipynb.

Usage (from the project folder, after `python -m src.prepare`):
    python -m src.train                                  # XGBoost, default settings
    python -m src.train --model linreg                   # Linear Regression
    python -m src.train --max-depth 8 --n-estimators 500 # try other XGBoost settings

Reads  data/processed/train.parquet, data/processed/val.parquet
Writes models/model.joblib   (the trained model, ready to load and predict)
       models/metrics.json   (scores + settings of this run)
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone

import joblib
import numpy as np
import pandas as pd
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LinearRegression
from sklearn.metrics import root_mean_squared_error
from sklearn.pipeline import Pipeline, make_pipeline
from xgboost import XGBRegressor

from src.prepare import FEATURES, PROCESSED_DIR, ROOT, TARGET

MODELS_DIR = ROOT / "models"


def to_dicts(df: pd.DataFrame) -> list[dict]:
    """DictVectorizer wants one dict per trip: {'PU_DO': '74_75', 'hour': '8', ...}"""
    return df[FEATURES].to_dict(orient="records")


def build_model(name: str, params: dict) -> Pipeline:
    """A Pipeline = encoder + model glued together as ONE object.

    Saving them together means the API can never use a different encoder than
    the one the model was trained with.
    """
    if name == "linreg":
        estimator = LinearRegression()
    else:
        estimator = XGBRegressor(tree_method="hist", random_state=42, **params)
    return make_pipeline(DictVectorizer(), estimator)


def load_split(split: str) -> pd.DataFrame:
    path = PROCESSED_DIR / f"{split}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found. Run first: python -m src.prepare")
    return pd.read_parquet(path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Train and save a trip-duration model.")
    parser.add_argument("--model", default="xgboost", choices=["xgboost", "linreg"])
    parser.add_argument("--n-estimators", type=int, default=300, help="XGBoost: number of trees")
    parser.add_argument("--max-depth", type=int, default=6, help="XGBoost: max questions per tree")
    parser.add_argument("--learning-rate", type=float, default=0.1, help="XGBoost: how much each tree corrects")
    args = parser.parse_args()

    params = (
        {}
        if args.model == "linreg"
        else {"n_estimators": args.n_estimators, "max_depth": args.max_depth, "learning_rate": args.learning_rate}
    )

    train = load_split("train")
    val = load_split("val")
    y_train, y_val = train[TARGET].to_numpy(), val[TARGET].to_numpy()

    print(f"Training {args.model} {params} on {len(train):,} trips...")
    model = build_model(args.model, params)
    start = time.perf_counter()
    model.fit(to_dicts(train), y_train)
    seconds = time.perf_counter() - start

    metrics = {
        "model": args.model,
        "params": params,
        "rmse_train": root_mean_squared_error(y_train, model.predict(to_dicts(train))),
        "rmse_val": root_mean_squared_error(y_val, model.predict(to_dicts(val))),
        "rmse_baseline": root_mean_squared_error(y_val, np.full(len(y_val), y_train.mean())),
        "train_rows": len(train),
        "val_rows": len(val),
        "train_seconds": round(seconds, 1),
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }

    MODELS_DIR.mkdir(exist_ok=True)
    joblib.dump(model, MODELS_DIR / "model.joblib")
    (MODELS_DIR / "metrics.json").write_text(json.dumps(metrics, indent=2))

    print(f"  RMSE train:    {metrics['rmse_train']:.2f} min")
    print(f"  RMSE val:      {metrics['rmse_val']:.2f} min   (baseline {metrics['rmse_baseline']:.2f})")
    print(f"  took {seconds:.1f}s -> saved models/model.joblib and models/metrics.json")


if __name__ == "__main__":
    main()
