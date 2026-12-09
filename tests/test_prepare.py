"""Tests for src/prepare.py. Run: python -m pytest

Each test builds a tiny fake table where we KNOW the right answer,
runs our function, and checks the result. If someone changes a cleaning
rule by accident, these tests fail before a bad model is trained.
"""

import pandas as pd

from src.prepare import FEATURES, build_features, clean, raw_data_version


def trip(pickup: str, minutes: float, miles: float, pu: int = 74, do: int = 75) -> dict:
    start = pd.Timestamp(pickup)
    return {
        "pickup_datetime": start,
        "dropoff_datetime": start + pd.Timedelta(minutes=minutes),
        "trip_distance": miles,
        "PULocationID": pu,
        "DOLocationID": do,
    }


def test_clean_keeps_normal_trip_and_drops_bad_ones():
    df = pd.DataFrame(
        [
            trip("2025-01-10 08:00", minutes=12, miles=2.0),  # normal -> keep
            trip("2025-01-10 09:00", minutes=0.5, miles=0.1),  # under 1 minute -> drop
            trip("2025-01-10 10:00", minutes=600, miles=3.0),  # 10 hours -> drop
            trip("2025-01-10 11:00", minutes=12, miles=0.0),  # 0 miles -> drop
            trip("2025-01-10 12:00", minutes=12, miles=84731.0),  # broken meter -> drop
            trip("2024-12-31 23:50", minutes=12, miles=2.0),  # wrong month -> drop
        ]
    )

    result = clean(df, month="2025-01")

    assert len(result) == 1
    assert result["duration"].iloc[0] == 12


def test_clean_keeps_trips_exactly_on_the_limits():
    df = pd.DataFrame(
        [
            trip("2025-01-10 08:00", minutes=1, miles=50),  # both limits are allowed
            trip("2025-01-10 08:00", minutes=60, miles=0.01),
        ]
    )
    assert len(clean(df, month="2025-01")) == 2


def test_raw_data_version_reads_the_dvc_pointer_file(tmp_path):
    dvc_file = tmp_path / "raw.dvc"
    dvc_file.write_text("outs:\n- md5: 560218b8f6e3d08d7e0a0519a7b3df88.dir\n  size: 3561766\n  nfiles: 4\n  path: raw\n")

    assert raw_data_version(dvc_file) == "560218b8f6e3d08d7e0a0519a7b3df88"  # ".dir" suffix removed
    assert raw_data_version(tmp_path / "missing.dvc") == "untracked"


def test_build_features():
    df = pd.DataFrame([trip("2025-01-14 08:30", minutes=10, miles=1.5, pu=74, do=236)])  # a Tuesday

    row = build_features(df).iloc[0]

    assert row["PU_DO"] == "74_236"
    assert row["hour"] == "8"
    assert row["weekday"] == "1"  # Monday = 0, Tuesday = 1
    assert set(FEATURES) <= set(build_features(df).columns)
