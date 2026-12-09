"""The data quality gate must PASS normal data and FAIL each kind of broken data."""

import pandas as pd

from src.validate import validate


def good_month(n: int = 100) -> pd.DataFrame:
    """A small, healthy March file: 12-minute trips from zone 74 to 75."""
    pickup = pd.date_range("2025-03-01 08:00", periods=n, freq="5min")
    return pd.DataFrame(
        {
            "pickup_datetime": pickup,
            "dropoff_datetime": pickup + pd.Timedelta(minutes=12),
            "PULocationID": 74,
            "DOLocationID": 75,
            "trip_distance": 2.0,
        }
    )


def failed(df: pd.DataFrame, min_rows: int = 50) -> set[str]:
    return {c.name for c in validate(df, "2025-03", min_rows=min_rows) if not c.passed}


def test_healthy_data_passes():
    assert failed(good_month()) == set()


def test_missing_column_fails_without_crashing():
    assert failed(good_month().drop(columns="trip_distance")) == {"columns and types"}


def test_wrong_type_fails():
    df = good_month()
    df["pickup_datetime"] = df["pickup_datetime"].astype(str)  # dates arrived as text
    assert failed(df) == {"columns and types"}


def test_too_few_rows_fails():
    assert "row count" in failed(good_month(n=10))


def test_missing_values_fail():
    df = good_month()
    df.loc[:9, "trip_distance"] = None  # 10% missing
    assert "missing values" in failed(df)


def test_unknown_zone_fails():
    df = good_month()
    df.loc[:4, "PULocationID"] = 999
    assert "zone IDs" in failed(df)


def test_wrong_month_fails():
    # e.g. the February file saved under March's name
    assert "pickups in month" in failed(good_month().assign(pickup_datetime=lambda d: d.pickup_datetime - pd.Timedelta(days=28)))


def test_broken_timestamps_fail():
    df = good_month()
    df["dropoff_datetime"] = df["pickup_datetime"] - pd.Timedelta(minutes=5)  # dropoff before pickup
    assert {"kept after cleaning", "median duration"} <= failed(df)


def test_implausible_durations_fail():
    df = good_month()
    df["dropoff_datetime"] = df["pickup_datetime"] + pd.Timedelta(minutes=45)  # every trip 45 min
    assert failed(df) == {"median duration"}
