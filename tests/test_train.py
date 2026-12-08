"""Tests for src/train.py. No MLflow server needed: we only test the model Pipeline."""

import numpy as np
import pandas as pd
import pytest

from src.prepare import FEATURES
from src.train import build_model


def fake_trips(n: int = 40) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    distance = rng.uniform(0.5, 10, n)
    return pd.DataFrame(
        {
            "PU_DO": rng.choice(["74_75", "75_74", "74_236"], n),
            "hour": rng.choice(["8", "15", "23"], n),
            "weekday": rng.choice(["0", "3", "6"], n),
            "trip_distance": distance,
            "duration": 3 * distance + 2,  # a simple rule the model can learn
        }
    )


@pytest.mark.parametrize("model_name", ["linreg", "xgboost"])
def test_pipeline_accepts_a_table_and_predicts(model_name):
    df = fake_trips()
    model = build_model(model_name, {} if model_name == "linreg" else {"n_estimators": 20, "max_depth": 3})

    model.fit(df[FEATURES], df["duration"])
    pred = model.predict(df[FEATURES])

    assert pred.shape == (len(df),)  # one prediction per trip
    assert np.isfinite(pred).all()  # no NaN / infinity


def test_route_never_seen_in_training_still_works():
    """A new route must not crash the model: the encoder simply ignores it."""
    df = fake_trips()
    model = build_model("linreg", {}).fit(df[FEATURES], df["duration"])

    new_trip = pd.DataFrame([{"PU_DO": "1_265", "hour": "8", "weekday": "0", "trip_distance": 2.0}])

    assert model.predict(new_trip).shape == (1,)
