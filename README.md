# NYC Taxi Trip Duration — MLOps Project

End-to-end MLOps platform that predicts taxi trip duration and keeps the model healthy in production:
experiment tracking, data versioning, orchestrated training, CI/CD, Kubernetes serving, drift monitoring and automatic retraining.

## Status

- [x] Phase 0 — Setup and data download
- [x] Phase 1 — Model (EDA, features, baseline, XGBoost)
- [x] Phase 2 — Experiment tracking (MLflow): tracking, Optuna tuning, model registry
- [x] Phase 3 — Pipelines + data versioning: DVC + S3 storage (RustFS), data validation, test month + promotion rule, Airflow DAG
- [x] Phase 4 — Serving: FastAPI prediction API in Docker, loads the @production model from MLflow
- [x] Phase 5 — CI/CD + Kubernetes
  - [x] CI/CD: GitHub Actions runs lint + tests + an API image build + Terraform fmt/validate + a Trivy security scan on every PR; after a merge to main it publishes the image to ghcr.io
  - [x] Kubernetes: the API as 2 copies on a local 3-node kind cluster, with rolling updates, probes, rollback and a PDB; 6 failure scenarios tested ([infra/k8s/README.md](infra/k8s/README.md))
  - [x] AWS (Phase 5b, step 1): Terraform creates k3s on EC2 + S3 + ECR; the same manifests via Kustomize overlays (`overlays/local`, `overlays/aws`); the model is promoted laptop -> AWS registry ([infra/terraform/aws-k3s/README.md](infra/terraform/aws-k3s/README.md))
  - [x] AWS (Phase 5b, step 2): the same on Amazon EKS: managed control plane, 2 nodes in 2 zones, EBS disks, per-pod IAM roles (Pod Identity), an AWS load balancer ([infra/terraform/aws-eks/README.md](infra/terraform/aws-eks/README.md))
- [x] Phase 6 — Monitoring + auto-retraining (Evidently, Prometheus, Grafana)
  - [x] Part A: the API reports metrics (/metrics); Prometheus collects them and checks 4 tested alerts; a Grafana dashboard as code ([monitoring/README.md](monitoring/README.md))
  - [x] Part B: data drift and real error per new month (Evidently report + MLflow, retrain rule: `src/monitor.py`)
  - [x] Part C: Airflow DAG `taxi_monitoring` checks each new month and starts `taxi_training` when needed; the API reloads the winner (full loop tested: [monitoring/README.md](monitoring/README.md#the-full-loop-on-a-machine-with-enough-memory-2026-12-17))
- [ ] Phase 7 — Production-style delivery
  - [x] Step 1: GitOps with Argo CD on kind: a **Deploy** button in GitHub Actions writes the version into Git, Argo CD rolls it out and self-heals; kube-prometheus-stack in the cluster finds the API Pods by itself; multi-arch images ([infra/gitops/README.md](infra/gitops/README.md))
  - [ ] Step 2: the same on EKS: GitHub → AWS login without keys (OIDC), images in ECR, Prometheus + Grafana on EKS

## Data

NYC TLC Trip Record Data — https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page

- January 2025 → training
- February 2025 → validation
- March 2025 → test: the final, honest score used to decide promotion (later also drift detection)

## Quick start

Needs Python 3.12 and Docker. Start the services first:

```bash
cp .env.example .env     # then set your own STORAGE_SECRET_KEY (Windows: Copy-Item .env.example .env)
docker compose up -d     # RustFS (S3) :9000/:9001 · MLflow :5000 · Airflow :8080 · API :8000
                         # macOS: AirPlay Receiver uses port 5000; set MLFLOW_PORT=5050 in .env
```

### Get a prediction

The API serves `models:/taxi-duration@production`. Interactive docs: http://localhost:8000/docs

```bash
curl -X POST http://localhost:8000/predict -H "Content-Type: application/json" \
  -d '{"PULocationID": 74, "DOLocationID": 75, "trip_distance": 1.8, "pickup_datetime": "2025-03-04T08:15:00"}'
# {"duration_minutes": 13.46, "model_name": "taxi-duration", "model_version": "4", "run_id": "c85ea613..."}
```

PowerShell: `Invoke-RestMethod -Method Post http://localhost:8000/predict -ContentType application/json -Body '{"PULocationID": 74, "DOLocationID": 75, "trip_distance": 1.8, "pickup_datetime": "2025-03-04T08:15:00"}'`

Other endpoints: `GET /health`, `GET /model` (which version is serving), `POST /reload` (load the
current @production again after a promotion). Bad input (zone outside 1-265, distance ≤ 0 or > 50) → HTTP 422.

### Run the whole pipeline with Airflow

Open http://localhost:8080 → DAG **taxi_training** → **Trigger** (choose a test month and number of trials):

```
plan_months → download → validate → version_data → prepare → tune → register
```

A failed step stops everything after it (e.g. bad data never reaches training).
From a terminal instead: `docker compose exec airflow airflow dags trigger taxi_training`.
The whole stack (with the API, Prometheus and Grafana) uses ~3.3 GB while training: give Docker ~8 GB.
With less (the old laptop had 3.5 GB), set MLflow to `--workers 1` and stop the API during training.

When a new month arrives, trigger **taxi_monitoring** with that month instead (Phase 6): it checks
drift and the real error, and only when needed starts taxi_training and reloads the API
([monitoring/README.md](monitoring/README.md#part-c-the-automatic-loop-airflow)):

```
download → validate → version_data → monitor → needs_retraining → retrain → reload_api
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
make setup     # create venv + install packages (requirements-dev.txt = pipeline + notebooks + tests)
make data      # download data into data/raw/
make check     # sanity check the data
make validate  # data quality gate: exit code 1 if a month looks broken
make prepare   # clean + build features -> data/processed/ (train Jan, val Feb, test Mar)
make train     # train XGBoost, log the run (params, metrics, model) to MLflow
make tune      # Optuna (TPE): 20 XGBoost settings, each logged to MLflow
make register  # best run vs @production on the TEST month; promote only if >=1% better
make serve     # API on the laptop at :8001, restarts on code changes
make lint      # code checker (ruff), the same check CI runs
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
.\tasks.ps1 serve                  # API on the laptop at :8001, restarts on code changes
.\tasks.ps1 lint                   # code checker (ruff), the same check CI runs
.\tasks.ps1 test
.\tasks.ps1 notebook
```

### CI/CD (GitHub Actions)

[.github/workflows/ci.yml](.github/workflows/ci.yml) runs on every pull request and every push to `main`,
on a fresh Linux machine:

1. **Lint and test**: install `requirements-dev.txt`, `ruff check .`, `pytest`
   (including the rules for the Kubernetes manifests in `tests/test_k8s_manifests.py`)
2. **Validate the Kubernetes manifests** on a real kind cluster (server-side dry run)
3. **Build the API image** from `docker/api/Dockerfile` and smoke test it (imports work, not running as root)
4. **Publish** (only after a merge to `main`): push the image to `ghcr.io/najath413/taxi-ml/api`,
   tagged with the commit id and `latest`

Run `lint` and `test` before pushing to catch problems before CI does.

### Kubernetes (local kind cluster)

```powershell
.\tasks.ps1 cluster      # 3-node cluster in Docker
.\tasks.ps1 image        # build + load the API image for this commit
.\tasks.ps1 deploy       # apply infra/k8s/overlays/local, wait for 2 ready copies -> http://127.0.0.1:30080
.\tasks.ps1 traffic      # steady requests: did anything fail?
.\tasks.ps1 kubectl -n taxi get pods -o wide
.\tasks.ps1 cluster-delete
```

Requirements, the 6 failure scenarios and what they showed: [infra/k8s/README.md](infra/k8s/README.md).

### GitOps (Argo CD) and deploys

Since Phase 7 the cluster follows Git: Argo CD runs in it and applies whatever main says.

```bash
docker compose up -d mlflow     # the API loads its model from here
make gitops                     # once: kind cluster + Argo CD + the root app (Windows: WSL or Git Bash)
make pull-secret                # once: a read:packages token, so the cluster can pull the private image
```

Deploy: GitHub → **Actions** → **Deploy** → Run workflow (environment, commit id). Rollback: the same with
an older commit id. Argo CD, Grafana and Prometheus in the cluster, and how companies do it:
[infra/gitops/README.md](infra/gitops/README.md).

## Project structure

```
taxi-mlops/
├── data/
│   ├── raw/          # downloaded parquet files (DVC-tracked, not in Git)
│   ├── raw.dvc       # DVC pointer file: the data version Git stores
│   └── processed/
├── notebooks/        # exploration only
├── src/              # production code
├── pipelines/        # Airflow DAGs: taxi_training.py, taxi_monitoring.py
├── serving/          # prediction API: app.py (FastAPI), model.py (load @production from MLflow)
├── monitoring/       # Prometheus (config, alerts + tests), Grafana (dashboard as code) (Phase 6); k8s/ for the cluster (Phase 7)
├── infra/k8s/        # Kubernetes: base/ (shared) + overlays/<env>/ (local, aws, eks) + mlflow/; kind cluster (Phase 5)
├── infra/terraform/  # AWS environments as code: aws-k3s (k3s on EC2), aws-eks (EKS); S3, ECR, IAM (Phase 5b)
├── infra/gitops/     # Argo CD: its install, the apps per environment, monitoring-stack values (Phase 7)
├── tests/
├── docker/           # custom images: mlflow (+ boto3), airflow (+ ML packages), api (self-contained)
├── requirements.txt          # pipeline packages, exact versions (laptop AND Airflow image)
├── requirements-serving.txt  # the API's smaller set (API image)
├── requirements-dev.txt      # + notebooks, tests, lint, API (laptop and CI)
├── pyproject.toml            # tool settings: pytest, ruff
├── .github/workflows/ci.yml  # CI/CD: lint, test, build and publish the API image (amd64 + arm64)
├── .github/workflows/deploy.yml  # the Deploy button: writes the version into Git for Argo CD
└── docker-compose.yml  # local services: RustFS (S3), MLflow, Airflow, API
```
