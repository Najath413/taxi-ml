"""
Quick sanity check of downloaded data.

Usage:
    python src/check_data.py
"""
from pathlib import Path

import pandas as pd

RAW_DIR = Path(__file__).resolve().parent.parent / "data" / "raw"


def main() -> None:
    files = sorted(RAW_DIR.glob("*_tripdata_*.parquet"))
    if not files:
        print("No parquet files found. Run: python src/download_data.py")
        return

    for f in files:
        df = pd.read_parquet(f)
        print(f"\n=== {f.name} ===")
        print(f"rows: {len(df):,}   columns: {len(df.columns)}")

        # pickup/dropoff column names differ: lpep_* (green) vs tpep_* (yellow)
        pickup = next(c for c in df.columns if c.endswith("pickup_datetime"))
        dropoff = next(c for c in df.columns if c.endswith("dropoff_datetime"))
        duration = (df[dropoff] - df[pickup]).dt.total_seconds() / 60

        print(f"duration (min): mean={duration.mean():.1f}  "
              f"median={duration.median():.1f}  max={duration.max():.0f}")
        print(f"trips between 1 and 60 min: {((duration >= 1) & (duration <= 60)).mean():.1%}")

    print("\nColumns:", list(df.columns))


if __name__ == "__main__":
    main()
