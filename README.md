# NYC Taxi Trip Duration — MLOps Project

End-to-end MLOps platform that predicts taxi trip duration and keeps the model healthy in production:
experiment tracking, data versioning, orchestrated training, CI/CD, Kubernetes serving, drift monitoring and automatic retraining.

## Status

- [x] Phase 0 — Setup and data download
- [x] Phase 1 — Model (EDA, features, baseline, XGBoost)
- [x] Phase 2 — Experiment tracking (MLflow): tracking, Optuna tuning, model registry
- [ ] Phase 3 — Pipelines + data versioning (Airflow, DVC) — *in progress: DVC + S3 storage, data validation, test month + promotion rule done; Airflow next*
- [ ] Phase 4 — Serving (FastAPI, Docker)
- [ ] Phase 5 — CI/CD + Kubernetes
- [ ] Phase 6 — Monitoring + auto-retraining (Evidently, Prometheus, Grafana)
- [ ] Phase 7 — Polish

## Data

NYC TLC Trip Record Data — https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page

- January 2025 → training
- February 2025 → validation
- March 2025 → test: the final, honest score used to decide promotion (later also drift detection)

## Quick start

Needs Python 3.12 and Docker. Start the services first:

```bash
cp .env.example .env     # then set your own STORAGE_SECRET_KEY (Windows: Copy-Item .env.example .env)
docker compose up -d     # RustFS (S3) at :9000, console :9001 · MLflow at http://localhost:5000
```

Data is versioned with DVC; the files live in the `dvc` bucket, Git only stores `data/raw.dvc`:

```bash
dvc remote modify --local storage access_key_id <STORAGE_ACCESS_KEY from .env>
dvc remote modify --local storage secret_access_key <STORAGE_SECRET_KEY from .env>
dvc pull                 # download data/raw (instead of make data)
dvc add data/raw && dvc push   # after downloading new months: new data version
```

Linux / macOS:

```bash
make setup     # create venv + install packages
make data      # download data into data/raw/
make check     # sanity check the data
make validate  # data quality gate: exit code 1 if a month looks broken
make prepare   # clean + build features -> data/processed/ (train Jan, val Feb, test Mar)
make train     # train XGBoost, log the run (params, metrics, model) to MLflow
make tune      # Optuna (TPE): 20 XGBoost settings, each logged to MLflow
make register  # best run vs @production on the TEST month; promote only if >=1% better
make test      # run the tests
make notebook  # open JupyterLab
```

Windows (PowerShell):

```powershell
.\tasks.ps1 setup
.\tasks.ps1 data
.\tasks.ps1 check
.\tasks.ps1 validate
.\tasks.ps1 prepare
.\tasks.ps1 train                  # or: .\tasks.ps1 train --model linreg --max-depth 8
.\tasks.ps1 tune                   # or: .\tasks.ps1 tune --trials 40   /   --sampler random
.\tasks.ps1 register               # or: .\tasks.ps1 register --run-id <id> --min-improvement 0.02
.\tasks.ps1 test
.\tasks.ps1 notebook
```

## Project structure

```
taxi-mlops/
├── data/
│   ├── raw/          # downloaded parquet files (DVC-tracked, not in Git)
│   ├── raw.dvc       # DVC pointer file: the data version Git stores
│   └── processed/
├── notebooks/        # exploration only
├── src/              # production code
├── pipelines/        # Airflow DAGs (Phase 3)
├── serving/          # FastAPI app (Phase 4)
├── monitoring/       # Evidently, Grafana (Phase 6)
├── infra/            # k8s, Terraform (Phase 5)
├── tests/
├── docker/           # custom images (mlflow = official + boto3)
└── docker-compose.yml  # local services: RustFS (S3), MLflow (more added in later phases)
```
