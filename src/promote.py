"""Copy (promote) a registered model from one MLflow server to another, e.g. laptop -> AWS.

Every environment has its OWN registry, so a problem in one can't break the other. A model reaches
the next environment only by being copied there on purpose: the same model files, plus where it
came from (lineage), so anyone looking at the AWS registry can trace it back:

    AWS  taxi-duration v1 @production
         tags: source.run_id = c85ea613...   source.model_version = 4   source.tracking_uri = ...
         run:  the same params, metrics and data-version tags as the original training run

Running it again copies nothing new: it finds the earlier copy by source.run_id and only moves
the alias (idempotent).

Usage (from the project folder; laptop MLflow running):
    kubectl --context aws-taxi -n taxi port-forward svc/mlflow 5001:5000      # another terminal
    python -m src.promote --to http://127.0.0.1:5001
    python -m src.promote --to http://127.0.0.1:5001 --version 3              # a specific version
"""

from __future__ import annotations

import argparse
import tempfile

import mlflow
from mlflow import MlflowClient

from src.register import ALIAS, MODEL_NAME
from src.train import TRACKING_URI


def find_copy(client: MlflowClient, name: str, source_run_id: str):
    """The destination's version that was copied from this source run, if any."""
    for version in client.search_model_versions(f"name = '{name}'"):
        if version.tags.get("source.run_id") == source_run_id:
            return version
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Copy a registered model to another MLflow server.")
    parser.add_argument("--source", default=TRACKING_URI, help=f"MLflow to copy from (default {TRACKING_URI})")
    parser.add_argument("--to", required=True, dest="dest", help="MLflow to copy to, e.g. http://127.0.0.1:5001")
    parser.add_argument("--name", default=MODEL_NAME)
    parser.add_argument("--alias", default=ALIAS, help="copy the version with this alias, and set it at the destination")
    parser.add_argument("--version", help="copy this version number instead of the alias")
    args = parser.parse_args()

    # 1. Which version, and the run that trained it (params, metrics, data-version tags).
    src = MlflowClient(args.source)
    version = src.get_model_version(args.name, args.version) if args.version else (
        src.get_model_version_by_alias(args.name, args.alias))
    run = src.get_run(version.run_id)
    experiment = src.get_experiment(run.info.experiment_id).name
    print(f"Source: {args.name} v{version.version} (run {run.info.run_id}) at {args.source}")

    dst = MlflowClient(args.dest)
    copy = find_copy(dst, args.name, run.info.run_id)
    if copy:
        print(f"Already copied earlier as v{copy.version}: only setting @{args.alias}")
    else:
        # 2. Download the model's files and upload the SAME files to the destination, unchanged
        #    (no load + save: that would rebuild the model with today's code and libraries).
        with tempfile.TemporaryDirectory() as tmp:
            mlflow.set_tracking_uri(args.source)
            local = mlflow.artifacts.download_artifacts(f"models:/{args.name}/{version.version}", dst_path=tmp)

            mlflow.set_tracking_uri(args.dest)
            mlflow.set_experiment(experiment)
            lineage = {
                "source.tracking_uri": args.source,
                "source.run_id": run.info.run_id,
                "source.model_version": version.version,
            }
            with mlflow.start_run(run_name=f"copy of {args.name} v{version.version}") as new_run:
                mlflow.log_params(run.data.params)
                mlflow.log_metrics(run.data.metrics)
                mlflow.set_tags({k: v for k, v in run.data.tags.items() if not k.startswith("mlflow.")} | lineage)
                # An MLflow 3 "logged model": create it, upload the folder, mark it ready.
                logged = mlflow.initialize_logged_model(name="model", source_run_id=new_run.info.run_id, tags=lineage)
                dst.log_model_artifacts(logged.model_id, local)
                mlflow.finalize_logged_model(logged.model_id, "READY")
            copy = mlflow.register_model(f"models:/{logged.model_id}", args.name, tags=lineage | dict(version.tags))
        print(f"Copied as {args.name} v{copy.version} at {args.dest}")

    # 3. Point the alias at it: from now on the destination's API loads this version.
    dst.set_registered_model_alias(args.name, args.alias, copy.version)
    print(f"{args.dest}: models:/{args.name}@{args.alias} -> v{copy.version}")


if __name__ == "__main__":
    main()
