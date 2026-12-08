"""Tests for src/tune.py's Optuna settings. No MLflow server needed, no models trained."""

import optuna
import pytest

from src.tune import SEARCH_SPACE, make_sampler, suggest_params

optuna.logging.set_verbosity(optuna.logging.WARNING)


def sample(sampler_name: str, seed: int, n: int) -> list[dict]:
    """Ask Optuna for n sets of settings without training anything (score = 0)."""
    study = optuna.create_study(direction="minimize", sampler=make_sampler(sampler_name, seed, startup_trials=5))
    picked = []
    for _ in range(n):
        trial = study.ask()
        picked.append(suggest_params(trial))
        study.tell(trial, 0.0)
    return picked


@pytest.mark.parametrize("sampler_name", ["tpe", "random"])
def test_every_value_stays_inside_its_range(sampler_name):
    for params in sample(sampler_name, seed=0, n=30):
        for name, (kind, low, high) in SEARCH_SPACE.items():
            assert low <= params[name] <= high, f"{name}={params[name]} outside [{low}, {high}]"
            if kind == "int":
                assert isinstance(params[name], int)


@pytest.mark.parametrize("sampler_name", ["tpe", "random"])
def test_same_seed_gives_same_trials(sampler_name):
    """Reproducibility: rerunning the search with the same seed tries the same settings."""
    assert sample(sampler_name, seed=42, n=8) == sample(sampler_name, seed=42, n=8)
