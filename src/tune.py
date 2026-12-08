"""Hyperparameter tuning: try many XGBoost settings, log each one to MLflow.

Method: random search. For each trial, pick a random value for every setting
inside a range we define (the "search space"), train, measure. Random search
is simple and, with few trials, usually finds good settings faster than trying
every combination (grid search).

Usage (from the project folder, MLflow running, data prepared):
    python -m src.tune                 # 15 trials
    python -m src.tune --trials 30

In MLflow you get ONE parent run ("tune-...") with one child run per trial.
"""

from __future__ import annotations

import argparse
import time

import mlflow
import numpy as np

from src.train import EXPERIMENT, TRACKING_URI, check_server, load_split, train_and_log

# The search space: the range each XGBoost setting is picked from.
SEARCH_SPACE = {
    "max_depth": ("int", 3, 12),  # questions per tree: deeper = more complex
    "n_estimators": ("int", 200, 800),  # number of trees
    "learning_rate": ("log", 0.02, 0.3),  # how much each tree corrects
    "min_child_weight": ("int", 1, 20),  # min trips in a leaf: higher = less memorising
    "subsample": ("float", 0.6, 1.0),  # share of trips each tree sees: <1 = less memorising
}


def sample_params(rng: np.random.Generator) -> dict:
    """Pick one random value for each setting in SEARCH_SPACE."""
    params = {}
    for name, (kind, low, high) in SEARCH_SPACE.items():
        if kind == "int":
            params[name] = int(rng.integers(low, high + 1))
        elif kind == "log":
            # Log scale: 0.02->0.05 is as big a step as 0.1->0.25, so small values get a fair chance
            params[name] = round(float(np.exp(rng.uniform(np.log(low), np.log(high)))), 4)
        else:
            params[name] = round(float(rng.uniform(low, high)), 3)
    return params


def run_trial(i: int, params: dict, train, val, attempts: int = 2) -> dict | None:
    """Train + log one trial. If it fails (e.g. the server drops the connection),
    wait and try once more; if it still fails, return None so tuning can go on."""
    for attempt in range(1, attempts + 1):
        try:
            return train_and_log("xgboost", params, train, val, run_name=f"trial-{i:02d}", nested=True)
        except Exception as e:  # noqa: BLE001 - one bad trial must not stop the whole search
            print(f"  trial {i:2d}: attempt {attempt} failed: {type(e).__name__}: {str(e)[:120]}")
            if attempt < attempts:
                time.sleep(10)
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Random-search XGBoost settings, logged to MLflow.")
    parser.add_argument("--trials", type=int, default=15)
    parser.add_argument("--seed", type=int, default=42, help="same seed = same trials (reproducible)")
    args = parser.parse_args()

    check_server(TRACKING_URI)
    mlflow.set_tracking_uri(TRACKING_URI)
    mlflow.set_experiment(EXPERIMENT)
    train, val = load_split("train"), load_split("val")
    rng = np.random.default_rng(args.seed)

    results = []
    with mlflow.start_run(run_name=f"tune-{time.strftime('%Y%m%d-%H%M')}") as parent:
        mlflow.log_params({"method": "random_search", "trials": args.trials, "seed": args.seed})
        for i in range(1, args.trials + 1):
            params = sample_params(rng)
            m = run_trial(i, params, train, val)
            if m is None:
                continue  # this trial failed twice: skip it, keep tuning
            results.append((m["rmse_val"], m["rmse_train"], params, m["run_id"]))
            print(f"  trial {i:2d}/{args.trials}: val {m['rmse_val']:.3f}  train {m['rmse_train']:.3f}  {params}")

        if not results:
            raise SystemExit("All trials failed. Is the MLflow server healthy? docker compose ps")
        mlflow.log_metric("failed_trials", args.trials - len(results))
        best_val, best_train, best_params, best_run = min(results, key=lambda r: r[0])
        # Summary on the parent run, so the best result is visible without opening every child
        mlflow.log_metrics({"best_rmse_val": best_val, "best_rmse_train": best_train})
        mlflow.set_tag("best_run_id", best_run)

    print(f"\nBest trial: val RMSE {best_val:.3f} (train {best_train:.3f})")
    print(f"  settings: {best_params}")
    print(f"  run id:   {best_run}")
    print(f"  parent:   {parent.info.run_id}  -> see all trials at {TRACKING_URI}")
    print("Next: python -m src.register")


if __name__ == "__main__":
    main()
