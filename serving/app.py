"""Prediction API: trip details in, predicted trip duration out.

    POST /predict   {"PULocationID": 74, "DOLocationID": 75, "trip_distance": 1.8,
                     "pickup_datetime": "2025-03-04T08:15:00"}
                 -> {"duration_minutes": 9.7, "model_version": "4", ...}
    GET  /health    is it up, with a model loaded? (Docker / Kubernetes ask this)
    GET  /model     which model is serving: name, alias, version, run id
    POST /reload    load the CURRENT @production again (after register.py promoted a new one)
    GET  /metrics   numbers for Prometheus: requests, errors, speed, predictions (serving/metrics.py)
    GET  /docs      interactive documentation, made automatically by FastAPI

At startup it loads models:/taxi-duration@production from MLflow. If that fails, the app does not
start at all ("fail fast"): a running API without a model would only answer errors.

Run on the laptop (MLflow running):   uvicorn serving.app:app --port 8000
"""

from __future__ import annotations

import socket
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import datetime

import pandas as pd
from fastapi import FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field
from starlette.routing import Match

from serving import metrics
from serving.model import LoadedModel, load_production_model
from src.prepare import FEATURES, MAX_DISTANCE_MILES, build_features
from src.validate import ZONE_MAX, ZONE_MIN

NYC = "America/New_York"  # the training data's timestamps are New York local time
# Which copy of the API is answering: the container's hostname, which in Kubernetes is the Pod's
# name. With several copies behind one address, this shows the load balancing at work.
INSTANCE = socket.gethostname()


class Trip(BaseModel):
    """What the caller sends. Pydantic checks it BEFORE our code runs: bad input -> 422 error."""

    PULocationID: int = Field(ge=ZONE_MIN, le=ZONE_MAX, description="Pickup taxi zone (1-265)", examples=[74])
    DOLocationID: int = Field(ge=ZONE_MIN, le=ZONE_MAX, description="Drop-off taxi zone (1-265)", examples=[75])
    trip_distance: float = Field(gt=0, le=MAX_DISTANCE_MILES, description="Miles (as the taxi meter measures)", examples=[1.8])
    pickup_datetime: datetime = Field(
        description="Pickup time. Without a time zone it's read as New York local time.",
        examples=["2025-03-04T08:15:00"],
    )


class Prediction(BaseModel):
    duration_minutes: float
    model_name: str
    model_version: str
    run_id: str  # trace any answer back to its MLflow run -> code, data, settings


def to_features(trip: Trip) -> pd.DataFrame:
    """Trip -> the model's input columns, using the SAME build_features() as training.

    One shared function = no "training/serving skew" (the model getting features built differently
    in production than in training, which silently makes predictions worse).
    """
    pickup = pd.Timestamp(trip.pickup_datetime)
    if pickup.tzinfo is not None:  # e.g. "...T13:15:00Z" (UTC) -> 08:15 New York time
        pickup = pickup.tz_convert(NYC).tz_localize(None)
    raw = pd.DataFrame([{**trip.model_dump(), "pickup_datetime": pickup}])
    return build_features(raw)[FEATURES]


def create_app(load_model: Callable[[], LoadedModel] = load_production_model) -> FastAPI:
    """Build the app. Tests pass a fake load_model, so they run without MLflow."""

    def load() -> LoadedModel:
        m = load_model()
        metrics.set_model(m.name, m.alias, m.version)
        return m

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.model = load()  # at startup; an error here stops the app (fail fast)
        yield

    app = FastAPI(title="NYC taxi trip duration", version="1.0", lifespan=lifespan)

    def route_of(request: Request) -> str:
        """The endpoint's path as written in the code ("/predict"), not the URL that was asked for:
        random URLs (scanners trying /wp-admin ...) all count as "other", so labels stay few."""
        for route in app.router.routes:
            if route.matches(request.scope)[0] == Match.FULL:
                return route.path
        return "other"

    @app.middleware("http")
    async def measure(request: Request, call_next):
        """Runs around EVERY request: start a clock, let the endpoint answer, count and time it."""
        path = route_of(request)
        if path == "/metrics":  # Prometheus reading the numbers is not traffic
            return await call_next(request)
        start = time.perf_counter()
        response = await call_next(request)
        metrics.LATENCY.labels(request.method, path).observe(time.perf_counter() - start)
        metrics.REQUESTS.labels(request.method, path, str(response.status_code)).inc()
        return response

    @app.get("/metrics", include_in_schema=False)
    def prometheus_metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    def model_info(request: Request) -> dict:
        m: LoadedModel = request.app.state.model
        return {"name": m.name, "alias": m.alias, "version": m.version, "run_id": m.run_id, "loaded_at": m.loaded_at}

    @app.get("/health")
    def health(request: Request) -> dict:
        return {"status": "ok", "model_version": request.app.state.model.version, "instance": INSTANCE}

    @app.get("/model")
    def model(request: Request) -> dict:
        return model_info(request)

    @app.post("/predict", response_model=Prediction)
    def predict(trip: Trip, request: Request) -> Prediction:
        m: LoadedModel = request.app.state.model
        minutes = float(m.model.predict(to_features(trip))[0])
        metrics.PREDICTED_MINUTES.observe(minutes)
        metrics.TRIP_DISTANCE.observe(trip.trip_distance)
        return Prediction(duration_minutes=round(minutes, 2), model_name=m.name, model_version=m.version, run_id=m.run_id)

    @app.post("/reload")
    def reload(request: Request) -> dict:
        # Load first, then swap: requests keep using the old model until the new one is ready
        request.app.state.model = load()
        return model_info(request)

    return app


app = create_app()
