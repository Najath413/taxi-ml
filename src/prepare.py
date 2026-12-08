"""Clean raw taxi data and build the model features.

The rules here come from notebooks/01_explore.ipynb.

Usage (from the project folder):
    python -m src.prepare                                        # train 2025-01, validate 2025-02
    python -m src.prepare --train-month 2025-02 --val-month 2025-03

Reads  data/raw/<taxi>_tripdata_<month>.parquet
Writes data/processed/train.parquet and data/processed/val.parquet
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
PROCESSED_DIR = ROOT / "data" / "processed"

# Model inputs (X) and output (y). train.py and, later, the API import these,
# so every part of the project agrees on the same feature names.
CATEGORICAL = ["PU_DO", "hour", "weekday"]
NUMERICAL = ["trip_distance"]
FEATURES = CATEGORICAL + NUMERICAL
TARGET = "duration"

# Cleaning rules (see notebook 01, sections 4-6)
MIN_DURATION_MIN = 1
MAX_DURATION_MIN = 60
MAX_DISTANCE_MILES = 50


def read_month(taxi: str, month: str) -> pd.DataFrame:
    """Read one raw monthly file and give the time columns common names."""
    path = RAW_DIR / f"{taxi}_tripdata_{month}.parquet"
    if not path.exists():
        raise FileNotFoundError(
            f"{path} not found. Download it first: python src/download_data.py --taxi {taxi} --months {month}"
        )
    df = pd.read_parquet(path)
    # Green taxi files say lpep_pickup_datetime, yellow say tpep_pickup_datetime.
    # Rename both to pickup_datetime / dropoff_datetime so the rest of the code works for either.
    return df.rename(columns=lambda c: c.removeprefix("lpep_").removeprefix("tpep_"))


def clean(df: pd.DataFrame, month: str) -> pd.DataFrame:
    """Add the target (duration in minutes) and drop rows that can't be real trips."""
    df = df.copy()
    df[TARGET] = (df["dropoff_datetime"] - df["pickup_datetime"]).dt.total_seconds() / 60

    start = pd.Timestamp(f"{month}-01")
    end = start + pd.offsets.MonthBegin(1)
    keep = (
        df[TARGET].between(MIN_DURATION_MIN, MAX_DURATION_MIN)  # rule 1: 1-60 minutes
        & df["trip_distance"].between(0, MAX_DISTANCE_MILES, inclusive="right")  # rule 2: >0 and <=50 miles
        & (df["pickup_datetime"] >= start)  # rule 3: pickup inside the month
        & (df["pickup_datetime"] < end)
    )
    return df[keep]


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    """Create the model's input columns from raw trip columns.

    Training uses this now; the prediction API will call the SAME function in
    Phase 4. One shared function means the model always gets features built the
    same way (no "training/serving skew").
    """
    df = df.copy()
    df["PU_DO"] = df["PULocationID"].astype(str) + "_" + df["DOLocationID"].astype(str)
    # As text, so each hour/weekday is its own category (see notebook 02, section 2)
    df["hour"] = df["pickup_datetime"].dt.hour.astype(str)
    df["weekday"] = df["pickup_datetime"].dt.day_of_week.astype(str)
    return df


def features_to_dicts(df: pd.DataFrame) -> list[dict]:
    """Table -> one dict per trip, e.g. {'PU_DO': '74_75', 'hour': '8', ...}.

    First step of the model Pipeline (train.py): it lets the saved model accept a
    normal table, which is what MLflow sends when it loads or serves a model.
    """
    return df[FEATURES].to_dict(orient="records")


def prepare_month(taxi: str, month: str) -> pd.DataFrame:
    """Raw file -> clean rows with only feature + target columns."""
    raw = read_month(taxi, month)
    df = build_features(clean(raw, month))
    print(f"  {taxi} {month}: kept {len(df):,} of {len(raw):,} trips ({len(df) / len(raw):.1%})")
    return df[FEATURES + [TARGET]].reset_index(drop=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Clean raw data and build features.")
    parser.add_argument("--taxi", default="green", choices=["green", "yellow"])
    parser.add_argument("--train-month", default="2025-01")
    parser.add_argument("--val-month", default="2025-02")
    args = parser.parse_args()

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    for split, month in [("train", args.train_month), ("val", args.val_month)]:
        df = prepare_month(args.taxi, month)
        out = PROCESSED_DIR / f"{split}.parquet"
        df.to_parquet(out, index=False)
        print(f"  -> {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
