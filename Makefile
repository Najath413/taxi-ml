.PHONY: setup data check validate prepare train tune register serve lint test notebook cluster cluster-delete image deploy traffic gitops pull-secret

setup:
	python3 -m venv .venv
	.venv/bin/pip install --upgrade pip
	.venv/bin/pip install -r requirements-dev.txt

data:
	.venv/bin/python src/download_data.py

check:
	.venv/bin/python src/check_data.py

validate:
	.venv/bin/python -m src.validate

prepare:
	.venv/bin/python -m src.prepare

train:
	.venv/bin/python -m src.train

tune:
	.venv/bin/python -m src.tune

register:
	.venv/bin/python -m src.register

# API on the laptop (port 8001; the Docker API uses 8000)
serve:
	.venv/bin/uvicorn serving.app:app --reload --port 8001

# The same two checks CI runs on every push (.github/workflows/ci.yml)
lint:
	.venv/bin/ruff check .

test:
	.venv/bin/python -m pytest -q

notebook:
	.venv/bin/jupyter lab

# ---- Kubernetes: local kind cluster (see infra/k8s/README.md) ----
API_IMAGE := ghcr.io/najath413/taxi-ml/api

# The Pods reach MLflow (Docker Compose) as http://mlflow:5000: attach the mlflow container to kind's network.
cluster:
	kind create cluster --config infra/k8s/kind-cluster.yaml --wait 240s
	docker network connect kind mlflow 2>/dev/null || echo "(start MLflow, then: docker network connect kind mlflow)"

cluster-delete:
	kind delete cluster --name taxi

# Build the API image for the CURRENT commit and copy it into the cluster's nodes.
# Refuses when src/, serving/ or docker/api have uncommitted changes: the tag must match the code.
image:
	git diff --quiet HEAD -- src serving requirements-serving.txt docker/api || { echo "Commit your changes first: the image tag must match the code."; exit 1; }
	docker build -f docker/api/Dockerfile -t $(API_IMAGE):$$(git rev-parse HEAD) .
	kind load docker-image $(API_IMAGE):$$(git rev-parse HEAD) --name taxi
	@echo "To deploy it: set  newTag: $$(git rev-parse HEAD)  in infra/k8s/overlays/local/kustomization.yaml, then make deploy"

deploy:
	kubectl apply -k infra/k8s/overlays/local
	kubectl -n taxi rollout status deployment/taxi-api --timeout=600s

traffic:
	.venv/bin/python infra/k8s/traffic.py

# GitOps (infra/gitops/README.md): Argo CD deploys from Git; deploys start in GitHub Actions -> Deploy.
gitops:
	infra/gitops/bootstrap-local.sh

pull-secret:
	infra/gitops/add-pull-secret.sh
