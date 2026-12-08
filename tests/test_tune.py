"""Tests for src/tune.py's random search picker. No MLflow server needed."""

import numpy as np

from src.tune import SEARCH_SPACE, sample_params


def test_every_value_stays_inside_its_range():
    rng = np.random.default_rng(0)
    for _ in range(200):
        params = sample_params(rng)
        for name, (kind, low, high) in SEARCH_SPACE.items():
            assert low <= params[name] <= high, f"{name}={params[name]} outside [{low}, {high}]"
            if kind == "int":
                assert isinstance(params[name], int)


def test_same_seed_gives_same_trials():
    """Reproducibility: rerunning the search with the same seed tries the same settings."""
    a = [sample_params(np.random.default_rng(42)) for _ in range(1)]
    b = [sample_params(np.random.default_rng(42)) for _ in range(1)]
    assert a == b
