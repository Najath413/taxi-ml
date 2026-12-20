"""The prediction API, with a fake model (no MLflow needed)."""

import socket

import numpy as np
import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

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


# ---- /metrics (Prometheus) -------------------------------------------------------------------
# The numbers live in one shared registry for the whole test run, so each test compares
# "before" and "after" instead of expecting exact totals.


def sample(metric: str, /, **labels: str) -> float:
    return REGISTRY.get_sample_value(metric, labels) or 0.0


def test_metrics_count_requests_by_endpoint_and_status(api):
    client, _ = api
    ok = {"method": "POST", "path": "/predict", "status": "200"}
    bad = {"method": "POST", "path": "/predict", "status": "422"}
    before_ok, before_bad = sample("taxi_api_requests_total", **ok), sample("taxi_api_requests_total", **bad)

    client.post("/predict", json=TRIP)
    client.post("/predict", json={**TRIP, "trip_distance": -1})  # invalid -> 422

    assert sample("taxi_api_requests_total", **ok) == before_ok + 1
    assert sample("taxi_api_requests_total", **bad) == before_bad + 1
    assert sample("taxi_api_request_duration_seconds_count", method="POST", path="/predict") >= 2


def test_metrics_record_what_the_model_saw_and_said(api):
    client, _ = api
    count, total = sample("taxi_api_predicted_duration_minutes_count"), sample("taxi_api_predicted_duration_minutes_sum")
    distance = sample("taxi_api_trip_distance_miles_sum")

    client.post("/predict", json=TRIP)

    assert sample("taxi_api_predicted_duration_minutes_count") == count + 1
    assert sample("taxi_api_predicted_duration_minutes_sum") == total + 12.5  # the fake model's answer
    assert sample("taxi_api_trip_distance_miles_sum") == distance + 1.8


def test_metrics_show_which_model_is_live_after_a_reload(api):
    client, _ = api
    info = {"name": "taxi-duration", "alias": "production"}
    assert sample("taxi_api_model_info", version="7", **info) == 1

    client.post("/reload")

    assert sample("taxi_api_model_info", version="8", **info) == 1
    assert REGISTRY.get_sample_value("taxi_api_model_info", {"version": "7", **info}) is None  # the old one is gone


def test_unknown_urls_share_one_label(api):
    """Scanners try thousands of URLs; one label each would flood Prometheus."""
    client, _ = api
    before = sample("taxi_api_requests_total", method="GET", path="other", status="404")

    assert client.get("/wp-admin/setup.php").status_code == 404

    assert sample("taxi_api_requests_total", method="GET", path="other", status="404") == before + 1
    assert REGISTRY.get_sample_value("taxi_api_requests_total", {"method": "GET", "path": "/wp-admin/setup.php", "status": "404"}) is None


def test_metrics_page_is_prometheus_text_and_not_counted_as_traffic(api):
    client, _ = api
    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "taxi_api_requests_total" in response.text
    assert "/metrics" not in client.get("/openapi.json").text  # hidden from /docs
    assert REGISTRY.get_sample_value("taxi_api_requests_total", {"method": "GET", "path": "/metrics", "status": "200"}) is None
