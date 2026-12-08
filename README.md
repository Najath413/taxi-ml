# NYC Taxi Trip Duration — MLOps Project

End-to-end MLOps platform that predicts taxi trip duration and keeps the model healthy in production:
experiment tracking, data versioning, orchestrated training, CI/CD, Kubernetes serving, drift monitoring and automatic retraining.

## Status

- [x] Phase 0 — Setup and data download
- [x] Phase 1 — Model (EDA, features, baseline, XGBoost)
- [x] Phase 2 — Experiment tracking (MLflow): tracking, Optuna tuning, model registry
- [ ] Phase 3 — Pipelines + data versioning (Airflow, DVC)
- [ ] Phase 4 — Serving (FastAPI, Docker)
- [ ] Phase 5 — CI/CD + Kubernetes
- [ ] Phase 6 — Monitoring + auto-retraining (Evidently, Prometheus, Grafana)
- [ ] Phase 7 — Polish

## Data

NYC TLC Trip Record Data — https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page

- January 2025 → training
- February 2025 → validation
- March 2025 → "new production data" (used later for drift detection)

## Quick start

Needs Python 3.12 and Docker. Start the services first:

```bash
docker compose up -d     # MLflow at http://localhost:5000
```

Linux / macOS:

```bash
make setup     # create venv + install packages
make data      # download data into data/raw/
make check     # sanity check the data
make prepare   # clean data + build features -> data/processed/
make train     # train XGBoost, log the run (params, metrics, model) to MLflow
make tune      # Optuna (TPE): 20 XGBoost settings, each logged to MLflow
make register  # best run vs current models:/taxi-duration@production, promote only if better
make test      # run the tests
make notebook  # open JupyterLab
```

Windows (PowerShell):

```powershell
.\tasks.ps1 setup
.\tasks.ps1 data
.\tasks.ps1 check
.\tasks.ps1 prepare
.\tasks.ps1 train                  # or: .\tasks.ps1 train --model linreg --max-depth 8
.\tasks.ps1 tune                   # or: .\tasks.ps1 tune --trials 40   /   --sampler random
.\tasks.ps1 register
.\tasks.ps1 test
.\tasks.ps1 notebook
```

## Project structure

```
taxi-mlops/
├── data/
│   ├── raw/          # downloaded parquet files (not in Git)
│   └── processed/
├── notebooks/        # exploration only
├── src/              # production code
├── pipelines/        # Airflow DAGs (Phase 3)
├── serving/          # FastAPI app (Phase 4)
├── monitoring/       # Evidently, Grafana (Phase 6)
├── infra/            # k8s, Terraform (Phase 5)
├── tests/
└── docker-compose.yml  # local services: MLflow (more added in later phases)
```
