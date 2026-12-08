"""Hyperparameter tuning with Optuna: find good XGBoost settings, log every trial to MLflow.

Two ways to choose the next settings to try (the "sampler"):
    tpe    (default) Optuna's smart search. The first few trials are random; after that,
           it builds a picture of which settings gave low errors and tries more settings
           like those. multivariate=True lets it learn how settings work TOGETHER
           (e.g. depth 7 is good only with many trees).
    random every trial picks blindly, ignoring earlier results. Kept to compare against.

Usage (from the project folder, MLflow running, data prepared):
    python -m src.tune                       # Optuna TPE, 20 trials
    python -m src.tune --trials 40
    python -m src.tune --sampler random      # plain random search, for comparison

In MLflow you get ONE parent run ("tune-tpe-...") with one child run per trial,
plus two charts on the parent: how the best score improved, and which setting mattered most.
"""

from __future__ import annotations

import argparse
import tempfile
import time
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # draw charts to files, no window

import mlflow
import optuna
from optuna.samplers import RandomSampler, TPESampler

from src.train import EXPERIMENT, TRACKING_URI, check_server, load_split, train_and_log

# The search space: the range each XGBoost setting is picked from.
SEARCH_SPACE = {
    "max_depth": ("int", 3, 12),  # questions per tree: deeper = more complex
    "n_estimators": ("int", 200, 800),  # number of trees
    "learning_rate": ("log", 0.02, 0.3),  # how much each tree corrects (log scale: small values get a fair chance)
    "min_child_weight": ("int", 1, 20),  # min trips in a leaf: higher = less memorising
    "subsample": ("float", 0.6, 1.0),  # share of trips each tree sees: <1 = less memorising
}


def suggest_params(trial: optuna.Trial) -> dict:
    """Ask Optuna for one value per setting. The sampler decides HOW it picks them."""
    params = {}
    for name, (kind, low, high) in SEARCH_SPACE.items():
        if kind == "int":
            params[name] = trial.suggest_int(name, low, high)
        elif kind == "log":
            params[name] = trial.suggest_float(name, low, high, log=True)
        else:
            params[name] = trial.suggest_float(name, low, high)
    return params


def make_sampler(name: str, seed: int, startup_trials: int) -> optuna.samplers.BaseSampler:
    if name == "random":
        return RandomSampler(seed=seed)
    # n_startup_trials: how many random trials before TPE starts using what it learned
    return TPESampler(seed=seed, n_startup_trials=startup_trials, multivariate=True)


def run_trial(i: int, params: dict, train, val, attempts: int = 2) -> dict:
    """Train + log one trial; if it fails (e.g. the server drops the connection), retry once."""
    for attempt in range(1, attempts + 1):
        try:
            return train_and_log("xgboost", params, train, val, run_name=f"trial-{i:02d}", nested=True)
        except Exception as e:  # noqa: BLE001 - retry any failure once
            print(f"  trial {i:2d}: attempt {attempt} failed: {type(e).__name__}: {str(e)[:120]}")
            if attempt < attempts:
                time.sleep(10)
    raise RuntimeError(f"trial {i} failed {attempts} times")


def log_charts(study: optuna.Study) -> None:
    """Save Optuna's charts to the parent MLflow run. Charts are nice-to-have: never fail tuning for them."""
    import optuna.visualization.matplotlib as vis

    charts = {
        "optimization_history.png": vis.plot_optimization_history,  # best score so far, trial by trial
        "param_importances.png": vis.plot_param_importances,  # which setting changed the score most
    }
    with tempfile.TemporaryDirectory() as tmp:
        for filename, plot in charts.items():
            try:
                ax = plot(study)
                ax.figure.set_size_inches(8, 4.5)
                ax.figure.tight_layout()
                path = Path(tmp) / filename
                ax.figure.savefig(path, dpi=110)
                mlflow.log_artifact(str(path), artifact_path="optuna")
            except Exception as e:  # noqa: BLE001
                print(f"  (skipped chart {filename}: {e})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Tune XGBoost with Optuna, log trials to MLflow.")
    parser.add_argument("--trials", type=int, default=20)
    parser.add_argument("--sampler", choices=["tpe", "random"], default="tpe")
    parser.add_argument("--startup-trials", type=int, default=5, help="TPE: random trials before it starts learning")
    parser.add_argument("--seed", type=int, default=42, help="same seed = same trials (reproducible)")
    args = parser.parse_args()

    check_server(TRACKING_URI)
    mlflow.set_tracking_uri(TRACKING_URI)
    mlflow.set_experiment(EXPERIMENT)
    train, val = load_split("train"), load_split("val")
    optuna.logging.set_verbosity(optuna.logging.WARNING)  # we print our own one line per trial

    # direction="minimize": lower RMSE is better
    study = optuna.create_study(direction="minimize", sampler=make_sampler(args.sampler, args.seed, args.startup_trials))
    run_ids: dict[int, str] = {}

    def objective(trial: optuna.Trial) -> float:
        """Optuna calls this once per trial and tries to make the returned number as small as possible."""
        params = suggest_params(trial)
        m = run_trial(trial.number + 1, params, train, val)
        run_ids[trial.number] = m["run_id"]
        phase = "random" if args.sampler == "random" or trial.number < args.startup_trials else "TPE"
        print(
            f"  trial {trial.number + 1:2d}/{args.trials} [{phase:6s}]: val {m['rmse_val']:.3f}  train {m['rmse_train']:.3f}  "
            + ", ".join(f"{k}={round(v, 4)}" for k, v in params.items())
        )
        return m["rmse_val"]

    with mlflow.start_run(run_name=f"tune-{args.sampler}-{time.strftime('%Y%m%d-%H%M')}") as parent:
        mlflow.log_params(
            {"method": f"optuna_{args.sampler}", "trials": args.trials, "seed": args.seed, "startup_trials": args.startup_trials}
        )
        # catch=(Exception,): a trial that fails twice is marked FAIL and the study goes on
        study.optimize(objective, n_trials=args.trials, catch=(Exception,))

        done = [t for t in study.trials if t.state == optuna.trial.TrialState.COMPLETE]
        if not done:
            raise SystemExit("All trials failed. Is the MLflow server healthy? docker compose ps")
        best = study.best_trial
        mlflow.log_metrics({"best_rmse_val": best.value, "failed_trials": args.trials - len(done)})
        mlflow.set_tag("best_run_id", run_ids[best.number])
        log_charts(study)

    print(f"\nBest trial: #{best.number + 1}  val RMSE {best.value:.3f}")
    print(f"  settings: {best.params}")
    print(f"  run id:   {run_ids[best.number]}")
    print(f"  parent:   {parent.info.run_id}  -> charts in its 'optuna' artifacts at {TRACKING_URI}")
    print("Next: python -m src.register")


if __name__ == "__main__":
    main()
