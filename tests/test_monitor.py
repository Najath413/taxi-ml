"""src/monitor.py: does the drift check notice changed trips, and does the retrain rule decide right?

Made-up trips, no MLflow and no data files needed. Also proves Evidently still works with pandas 3
(src/monitor.py patches one removed pandas function before importing it).
"""

import os

import numpy as np
import pandas as pd
import pytest

from src import monitor

N = 5_000  # enough rows for Evidently to use distance measures, like a real month (~45,000)


def trips(seed: int, distance_scale: float = 3.0, rush_hour_share: float = 0.0) -> pd.DataFrame:
    """N made-up trips. distance_scale = average distance; rush_hour_share = extra trips at 17:00."""
    rng = np.random.default_rng(seed)
    hours = rng.integers(0, 24, N)
    hours[rng.random(N) < rush_hour_share] = 17
    return pd.DataFrame(
        {
            "trip_distance": rng.exponential(distance_scale, N),
            "hour": hours.astype(str),
            "weekday": rng.integers(0, 7, N).astype(str),
            "PULocationID": rng.choice(["74", "75", "41", "166"], N),
            "DOLocationID": rng.choice(["74", "75", "41", "166"], N),
        }
    )


def test_usage_reporting_is_off():
    assert os.environ.get("DO_NOT_TRACK"), "Evidently's telemetry must be off (DO_NOT_TRACK)"


def test_the_same_kind_of_trips_is_not_drift():
    scores, drifted, _ = monitor.column_drift(trips(1), trips(2), monitor.INPUTS)
    assert drifted == []
    assert set(scores) == set(monitor.INPUTS)


def test_longer_trips_and_a_new_rush_hour_are_drift():
    reference = trips(1)
    current = trips(2, distance_scale=4.5, rush_hour_share=0.3)  # 50% longer trips, 30% more at 17:00
    scores, drifted, _ = monitor.column_drift(reference, current, monitor.INPUTS)
    assert sorted(drifted) == ["hour", "trip_distance"]
    assert scores["trip_distance"] > scores["weekday"]


def test_the_report_has_error_charts_when_real_times_are_known():
    reference, current = trips(1), trips(2)
    for df in (reference, current):
        df["duration"] = df["trip_distance"] * 4
        df["prediction"] = df["duration"] + 1
    columns = monitor.INPUTS + ["duration", "prediction"]
    _, _, snapshot = monitor.column_drift(reference, current, columns)
    names = [m["metric_name"] for m in snapshot.dict()["metrics"]]
    assert any(name.startswith("RMSE") for name in names), names


@pytest.mark.parametrize(
    ("drift_share", "error_increase", "retrain"),
    [
        (0.0, 0.02, False),  # normal month
        (0.4, 0.09, False),  # some change, still fine
        (0.6, 0.00, True),  # most inputs changed: retrain before the error shows
        (0.0, 0.15, True),  # inputs look the same, but the model got 15% worse
    ],
)
def test_retrain_rule(drift_share, error_increase, retrain):
    decision, reasons = monitor.decide(drift_share, error_increase)
    assert decision is retrain
    assert bool(reasons) is retrain
