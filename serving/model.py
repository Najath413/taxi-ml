"""Load the production model from the MLflow Model Registry."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

MODEL_NAME = os.getenv("MODEL_NAME", "taxi-duration")
MODEL_ALIAS = os.getenv("MODEL_ALIAS", "production")
TRACKING_URI = os.getenv("MLFLOW_TRACKING_URI", "http://localhost:5000")


@dataclass
class LoadedModel:
    """The model plus where it came from, so every prediction can say which model made it."""

    model: Any  # anything with .predict(table) -> numbers (an MLflow pyfunc model)
    name: str
    alias: str
    version: str
    run_id: str
    loaded_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


def load_production_model() -> LoadedModel:
    """Find which version @production points to, then load exactly that version.

    Two steps on purpose: if we loaded "models:/taxi-duration@production" directly and then asked
    "which version is that?", the alias could move in between (register.py promoting a new model),
    and we would report the wrong version. Resolving first, then loading that NUMBER, can't mismatch.
    """
    import mlflow  # imported here so tests (which use a fake model) don't need MLflow

    mlflow.set_tracking_uri(TRACKING_URI)
    version = mlflow.MlflowClient().get_model_version_by_alias(MODEL_NAME, MODEL_ALIAS)
    model = mlflow.pyfunc.load_model(f"models:/{MODEL_NAME}/{version.version}")
    return LoadedModel(model=model, name=MODEL_NAME, alias=MODEL_ALIAS, version=version.version, run_id=version.run_id)
