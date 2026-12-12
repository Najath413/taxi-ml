"""The prediction API, with a fake model (no MLflow needed)."""

import socket

import numpy as np
import pytest
from fastapi.testclient import TestClient

from serving.app import create_app
from serving.model import LoadedModel
from src.prepare import FEATURES

TRIP = {"PULocationID": 74, "DOLocationID": 75, "trip_distance": 1.8, "pickup_datetime": "2025-03-04T08:15:00"}


class FakeModel:
    """Always predicts 12.5 minutes, and remembers the table it was given."""

    def __init__(self):
        self.seen = None

    def predict(self, table):
        self.seen = table
        return np.full(len(table), 12.5)


@pytest.fixture
def api():
    fake = FakeModel()
    versions = iter(["7", "8"])  # each load returns the next version (to test /reload)

    def load():
        return LoadedModel(model=fake, name="taxi-duration", alias="production", version=next(versions), run_id="run-abc")

    with TestClient(create_app(load_model=load)) as client:  # "with" runs the startup (model load)
        yield client, fake


def test_predict_returns_duration_and_which_model(api):
    client, _ = api
    response = client.post("/predict", json=TRIP)

    assert response.status_code == 200
    assert response.json() == {"duration_minutes": 12.5, "model_name": "taxi-duration", "model_version": "7", "run_id": "run-abc"}


def test_model_gets_the_same_features_as_in_training(api):
    client, fake = api
    client.post("/predict", json=TRIP)

    assert list(fake.seen.columns) == FEATURES
    row = fake.seen.iloc[0].to_dict()
    # 2025-03-04 was a Tuesday -> weekday "1" (Monday = 0); text, like in training
    assert row == {"PU_DO": "74_75", "hour": "8", "weekday": "1", "trip_distance": 1.8}


def test_time_with_timezone_is_converted_to_new_york_time(api):
    client, fake = api
    client.post("/predict", json={**TRIP, "pickup_datetime": "2025-03-04T13:15:00Z"})  # 13:15 UTC

    assert fake.seen.iloc[0]["hour"] == "8"  # = 08:15 in New York (UTC-5 in early March)


@pytest.mark.parametrize(
    "bad",
    [
        {"PULocationID": 999},  # unknown zone
        {"DOLocationID": 0},
        {"trip_distance": -1},  # impossible distance
        {"trip_distance": 80},  # above the 50-mile limit used in training
        {"pickup_datetime": "yesterday"},
    ],
)
def test_bad_input_is_rejected_before_the_model(api, bad):
    client, fake = api
    response = client.post("/predict", json={**TRIP, **bad})

    assert response.status_code == 422  # "Unprocessable Content": the caller's input is wrong
    assert fake.seen is None  # the model was never called


def test_missing_field_is_rejected(api):
    client, _ = api
    trip = {k: v for k, v in TRIP.items() if k != "trip_distance"}
    assert client.post("/predict", json=trip).status_code == 422


def test_health_and_model_info(api):
    client, _ = api
    health = client.get("/health").json()
    assert health == {"status": "ok", "model_version": "7", "instance": socket.gethostname()}
    info = client.get("/model").json()
    assert (info["name"], info["alias"], info["version"], info["run_id"]) == ("taxi-duration", "production", "7", "run-abc")


def test_reload_picks_up_the_new_production_version(api):
    client, _ = api
    assert client.post("/reload").json()["version"] == "8"
    assert client.post("/predict", json=TRIP).json()["model_version"] == "8"
