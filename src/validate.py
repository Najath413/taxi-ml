"""Check raw monthly data BEFORE it is used for training. A "data quality gate".

If any check fails, the script exits with code 1. A pipeline (Airflow, Part C) sees
that and stops, so a broken file never becomes a broken model.

Usage (from the project folder):
    python -m src.validate                              # 2025-01, 2025-02, 2025-03
    python -m src.validate --months 2025-04

What "normal" looks like (green taxi, Jan-Mar 2025), measured before choosing the limits:
    rows per month        46,000 - 52,000
    missing values        0% in the columns we use
    zone IDs              1 - 265 (taxi_zone_lookup.csv)
    pickups in the month  99.9%
    kept after cleaning   90 - 92%
The limits below leave a safe margin around those numbers: they catch real breakage
(half-downloaded file, renamed column, changed units) without failing on normal noise.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass

import pandas as pd
from pandas.api import types

from src.prepare import TARGET, clean, read_month

# Column -> the kind of values it must hold
REQUIRED_COLUMNS = {
    "pickup_datetime": "datetime",
    "dropoff_datetime": "datetime",
    "PULocationID": "integer",
    "DOLocationID": "integer",
    "trip_distance": "number",
}
TYPE_CHECKS = {
    "datetime": types.is_datetime64_any_dtype,
    "integer": types.is_integer_dtype,
    "number": types.is_numeric_dtype,
}

MIN_ROWS = 10_000  # normal ~46k; far fewer = partial download or wrong file
MAX_NULL_SHARE = 0.01  # at most 1% missing per column (normal: 0%)
ZONE_MIN, ZONE_MAX = 1, 265  # valid taxi zone IDs
MAX_BAD_ZONE_SHARE = 0.001  # at most 0.1% unknown zone IDs
MIN_IN_MONTH_SHARE = 0.95  # at least 95% of pickups inside the month (normal: 99.9%)
MIN_KEPT_SHARE = 0.80  # at least 80% survive cleaning (normal: 90-92%)
MEDIAN_DURATION_RANGE = (5, 30)  # minutes; outside = units changed or timestamps broken


@dataclass
class Check:
    name: str
    passed: bool
    detail: str


def validate(df: pd.DataFrame, month: str, min_rows: int = MIN_ROWS) -> list[Check]:
    """Run every check on one raw month. Returns all results (passed and failed)."""
    # 1. Schema: are the columns there, with the right kind of values?
    problems = []
    for col, kind in REQUIRED_COLUMNS.items():
        if col not in df.columns:
            problems.append(f"{col} missing")
        elif not TYPE_CHECKS[kind](df[col]):
            problems.append(f"{col} is {df[col].dtype}, expected {kind}")
    schema = Check("columns and types", not problems, "; ".join(problems) or f"all {len(REQUIRED_COLUMNS)} OK")
    if not schema.passed:
        return [schema]  # the checks below need these columns, so stop here

    checks = [schema]

    # 2. Volume: enough rows?
    checks.append(Check("row count", len(df) >= min_rows, f"{len(df):,} (minimum {min_rows:,})"))

    # 3. Completeness: missing values
    null_share = df[list(REQUIRED_COLUMNS)].isna().mean()
    worst = null_share.idxmax()
    checks.append(
        Check("missing values", null_share.max() <= MAX_NULL_SHARE, f"worst {worst} {null_share.max():.2%} (max {MAX_NULL_SHARE:.0%})")
    )

    # 4. Valid values: zone IDs exist in the zone lookup
    bad_zone = ~(df["PULocationID"].between(ZONE_MIN, ZONE_MAX) & df["DOLocationID"].between(ZONE_MIN, ZONE_MAX))
    checks.append(
        Check("zone IDs", bad_zone.mean() <= MAX_BAD_ZONE_SHARE, f"{bad_zone.mean():.2%} outside {ZONE_MIN}-{ZONE_MAX} (max {MAX_BAD_ZONE_SHARE:.1%})")
    )

    # 5. Right file: the pickups belong to this month
    start = pd.Timestamp(f"{month}-01")
    in_month = df["pickup_datetime"].between(start, start + pd.offsets.MonthBegin(1), inclusive="left").mean()
    checks.append(Check("pickups in month", in_month >= MIN_IN_MONTH_SHARE, f"{in_month:.1%} (minimum {MIN_IN_MONTH_SHARE:.0%})"))

    # 6. Cleaning didn't throw most of it away
    cleaned = clean(df, month)
    kept = len(cleaned) / len(df) if len(df) else 0.0
    checks.append(Check("kept after cleaning", kept >= MIN_KEPT_SHARE, f"{kept:.1%} (minimum {MIN_KEPT_SHARE:.0%})"))

    # 7. Plausible target: typical trip length looks like a city taxi ride
    low, high = MEDIAN_DURATION_RANGE
    if cleaned.empty:
        checks.append(Check("median duration", False, "no trips left after cleaning"))
    else:
        median = cleaned[TARGET].median()
        checks.append(Check("median duration", low <= median <= high, f"{median:.1f} min (expected {low}-{high})"))

    return checks


def main() -> None:
    parser = argparse.ArgumentParser(description="Check raw monthly data; exit code 1 if anything fails.")
    parser.add_argument("--taxi", default="green", choices=["green", "yellow"])
    parser.add_argument("--months", nargs="+", default=["2025-01", "2025-02", "2025-03"])
    args = parser.parse_args()

    failed_months = []
    for month in args.months:
        try:
            df = read_month(args.taxi, month)
            checks = validate(df, month)
        except FileNotFoundError as e:
            checks = [Check("file exists", False, str(e))]
        ok = all(c.passed for c in checks)
        print(f"{args.taxi} {month}: {'PASS' if ok else 'FAIL'}")
        for c in checks:
            print(f"  {'ok  ' if c.passed else 'FAIL'}  {c.name:<20} {c.detail}")
        if not ok:
            failed_months.append(month)

    if failed_months:
        print(f"\nData validation FAILED for {', '.join(failed_months)}. Fix the data before training.")
        sys.exit(1)  # non-zero exit code = "stop the pipeline"
    print("\nAll data checks passed.")


if __name__ == "__main__":
    main()
