#!/usr/bin/env bash
# One-time setup of GitOps on the laptop's kind cluster. After this, Git is the only way in:
# Argo CD keeps the cluster equal to what main says (infra/gitops/README.md).
#
#   docker compose up -d mlflow          # the API loads its model from here
#   infra/gitops/bootstrap-local.sh      # or: make gitops
#   infra/gitops/add-pull-secret.sh      # once: lets the cluster pull the private image
set -euo pipefail
cd "$(dirname "$0")/../.."

# 1. The cluster (3 nodes, infra/k8s/kind-cluster.yaml), unless it exists already
if ! kind get clusters 2>/dev/null | grep -qx taxi; then
  kind create cluster --config infra/k8s/kind-cluster.yaml --wait 240s
fi
kubectl config use-context kind-taxi >/dev/null

# 2. Let the Pods reach MLflow (Docker Compose) as http://mlflow:5000
if docker inspect mlflow >/dev/null 2>&1; then
  docker network connect kind mlflow 2>/dev/null || true   # "already connected" is fine
else
  echo "Note: start MLflow first (docker compose up -d mlflow), then run: docker network connect kind mlflow"
fi

# 3. Argo CD (the pinned release in infra/gitops/argocd). Server-side: its CRDs are large.
kubectl apply -k infra/gitops/argocd --server-side --force-conflicts >/dev/null
for d in argocd-server argocd-repo-server argocd-applicationset-controller; do
  kubectl -n argocd rollout status deployment/$d --timeout=300s
done
kubectl -n argocd rollout status statefulset/argocd-application-controller --timeout=300s

# 4. Grafana's admin password: random, in a Secret, never in Git
kubectl create namespace monitoring --dry-run=client -o yaml | kubectl apply -f - >/dev/null
if ! kubectl -n monitoring get secret grafana-admin >/dev/null 2>&1; then
  kubectl -n monitoring create secret generic grafana-admin \
    --from-literal=admin-user=admin --from-literal=admin-password="$(openssl rand -hex 16)" >/dev/null
fi

# 5. The root app: from here on, Argo CD deploys everything listed in infra/gitops/apps/local
kubectl apply -f infra/gitops/root-local.yaml

cat <<'MSG'

Argo CD is running and syncing from GitHub (main). Next:
  infra/gitops/add-pull-secret.sh                                   # once, if not done yet
  kubectl -n argocd port-forward svc/argocd-server 8443:443         # https://localhost:8443  (user admin)
  kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d; echo
  kubectl -n monitoring port-forward svc/monitoring-grafana 3001:80 # http://localhost:3001
  kubectl -n argocd get applications                                # all Synced + Healthy?
MSG
