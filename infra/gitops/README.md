# GitOps: deploys through Git, with Argo CD (Phase 7)

Nobody runs `kubectl apply` any more. **Git says what runs in the cluster; Argo CD, inside the
cluster, makes it so.** A deploy is a commit, a rollback is a commit, and the cluster's keys never
leave the cluster.

```
 merge to main ──► CI: test, build the image for amd64 + arm64, push ghcr.io/…/api:<commit id>
                                       │
 you: GitHub → Actions → Deploy ───────┤ choose environment + commit id (empty = newest that passed CI)
                                       ▼
            Deploy workflow: commit on main? image exists? manifest tests pass?
            → edits ONE line: infra/k8s/overlays/<env>/kustomization.yaml  newTag: <commit id>
            → commits "Deploy 3d3e1e4 to local" to main
                                       │
                                       ▼  Argo CD asks Git every 60 s ("pull", not "push")
 ┌──── cluster ───────────────────────────────────────────────────────────────────────────┐
 │ Argo CD: Git changed → rolling update of taxi-api, copy by copy (zero downtime)        │
 │          someone changed the cluster by hand → put back to Git's version (self-heal)   │
 │ Prometheus finds the new Pods by itself (ServiceMonitor) · alerts · Grafana dashboard  │
 └────────────────────────────────────────────────────────────────────────────────────────┘
```

## Files

| File | What it is |
|---|---|
| `argocd/` | Argo CD v3.6.7 from its official manifest (pinned), plus our settings (`argocd-cm.yaml`: check Git every 60 s) |
| `root-local.yaml` | The **root app** ("app of apps"): the only thing applied by hand. It deploys everything in `apps/local/` |
| `apps/local/project.yaml` | AppProject `taxi`: which repos the apps may come from and which namespaces they may touch |
| `apps/local/argocd.yaml` | Argo CD manages **itself** from `argocd/`: upgrading it = a PR changing the version |
| `apps/local/taxi-api.yaml` | The API = `infra/k8s/overlays/local` on main. Auto-sync, prune, self-heal |
| `apps/local/monitoring-stack.yaml` | kube-prometheus-stack 96.9.1 (Helm chart): Prometheus Operator, Prometheus, Alertmanager, Grafana, node + kube-state metrics, with `values/kube-prometheus-stack-local.yaml` |
| `apps/local/taxi-monitoring.yaml` | Our app's monitoring: `../../monitoring/kustomization.yaml` (ServiceMonitor, the 4 alerts, the dashboard) |
| `values/kube-prometheus-stack-local.yaml` | Our chart settings: find every ServiceMonitor/rule, small resources, Grafana password from a Secret, parts kind can't scrape switched off |
| `bootstrap-local.sh` | One-time setup: kind cluster, MLflow on kind's network, Argo CD, Grafana password, root app |
| `add-pull-secret.sh` | You run it once: stores a `read:packages` token as the Secret `ghcr-pull` (the image is private) |
| `set_image.py` | What the Deploy workflow runs: changes the `newTag` line only, keeps the file's comments |
| `../../.github/workflows/deploy.yml` | The **Deploy** button |

Rules for all of this: `tests/test_gitops.py` (apps follow main, charts pinned, the alerts in
Kubernetes equal `monitoring/prometheus/alerts.yml`, the Deploy workflow only runs by hand, ...).
CI also dry-runs every Application and monitoring object against the real CRDs on a kind cluster.

## Set up (once per cluster)

```bash
docker compose up -d mlflow           # the API loads its model from here (@production)
make gitops                           # = infra/gitops/bootstrap-local.sh   (~3 min)
make pull-secret                      # = infra/gitops/add-pull-secret.sh   (asks for the token, hidden)
kubectl -n argocd get applications    # after a few minutes: all Synced + Healthy
```

The token for `make pull-secret`: GitHub → Settings → Developer settings → Personal access tokens →
**Tokens (classic)** → scope **only** `read:packages` (ghcr.io doesn't take fine-grained tokens).
The script never writes it to disk and never puts it on a command line.

Look at it:

| What | How |
|---|---|
| Argo CD UI | `kubectl -n argocd port-forward svc/argocd-server 8443:443` → https://localhost:8443, user `admin`, password: `kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' \| base64 -d` |
| Grafana | `kubectl -n monitoring port-forward svc/monitoring-grafana 3001:80` → http://localhost:3001 (opens on the taxi dashboard; admin password: `kubectl -n monitoring get secret grafana-admin -o jsonpath='{.data.admin-password}' \| base64 -d`) |
| Prometheus | `kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-prometheus 9091:9090` → http://localhost:9091 (Status → Targets: both API Pods) |
| Alertmanager | `kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-alertmanager 9093:9093` |
| The API | http://127.0.0.1:30080/docs, as before (`make traffic` to watch a rollout) |

## Deploy and roll back

1. Merge to main. CI builds and pushes the image tagged with the merge commit's id.
2. GitHub → **Actions** → **Deploy** → **Run workflow** → environment `local`, version empty
   (= the newest main commit whose CI passed) or a commit id.
3. The run's summary shows old → new version and a link to the code changes between them.
   Within about a minute Argo CD rolls it out: `kubectl -n argocd get app taxi-api -w`.

**Rollback** = the same, with the previous commit id (the summary of every deploy shows it).
Git history is the deploy log: `git log --oneline -- infra/k8s/overlays/local/kustomization.yaml`.

Never `kubectl edit`/`scale`/`apply` the API: Argo CD puts it back within seconds (tested: scaled to
1 copy by hand, back to 2 after 2 s). Change Git instead.

## Tested (kind on an M-series Mac, 2026-12-20)

| Test | Result |
|---|---|
| Bootstrap | Argo CD v3.6.7 up in ~1 min; 4 apps Synced + Healthy (taxi-api, monitoring-stack, taxi-monitoring, argocd itself) |
| taxi-api from Git | 2 copies on 2 nodes, model v2 loaded from MLflow at `http://mlflow:5000` |
| Monitoring in the cluster | Prometheus found both Pods by itself (`up{job="taxi-api"}` = 1 each); the 4 taxi alerts loaded, none firing; Grafana dashboard (13 panels) with data |
| Traffic | 280 predictions, 0 failed, ~2.3/s per Pod |
| Self-heal | `kubectl scale --replicas=1` → back to 2 after 2 s |

Problems found on the way:
- **Port 5000 on macOS** is AirPlay Receiver, so `host.docker.internal:5000` reached the wrong
  thing. Now the compose `mlflow` container joins kind's Docker network and the Pods use
  `http://mlflow:5000`: the same on every computer.
- **The image was amd64 only** (built on GitHub's Intel runners); Apple Silicon kind nodes are arm64.
  CI now builds both.
- **The AppProject** must allow `kube-system`: the monitoring chart adds Services there to reach the
  kubelet's and CoreDNS's metrics.

## How companies do it (and what's simpler here)

| Topic | Here | Bigger setups |
|---|---|---|
| Where the manifests live | Same repo as the code | Often a separate **config repo** (only deploy changes, own reviewers) |
| Who changes the version | Deploy workflow, started by hand | The same for production; for dev/staging often automatic (CI commits, or **Argo CD Image Updater** watches the registry) |
| Approval | Anyone with write access can run Deploy | GitHub **Environment** with required reviewers on `production` (the workflow already uses an environment: add reviewers in Settings → Environments) |
| Rollout | Rolling update, readiness probes | **Argo Rollouts**: canary (5 % → 25 % → 100 %) that checks Prometheus metrics at each step and rolls back by itself |
| Secrets | Created by a script, never in Git | **External Secrets Operator** (from AWS Secrets Manager / Vault) or **Sealed Secrets** (encrypted in Git) |
| Clusters | One (kind), one root app | Many clusters and environments from one Argo CD, with **ApplicationSets** generating the apps |
| Git → Argo CD | Argo CD polls every 60 s | A GitHub **webhook**: instant (a laptop can't receive one) |
| Access to Argo CD | Admin password, port-forward | SSO (Okta, Google) + RBAC per team (the AppProject is the start of that) |
| Alerts | Visible in Alertmanager | Alertmanager → Slack / PagerDuty, with on-call rotations |

### Questions an interviewer may ask

- **Push vs pull deploys?** Push: CI runs `kubectl apply`, so CI needs cluster credentials, and
  drift (manual changes) goes unnoticed. Pull: an agent in the cluster applies Git, CI needs no
  cluster access, and drift is detected and reverted.
- **How do you roll back?** Deploy the previous commit id (or `git revert` the deploy commit).
  Argo CD also has a History/Rollback button, but with auto-sync on, Git wins: roll back in Git.
- **What if Argo CD itself breaks?** The cluster keeps running what it has: Argo CD is not in the
  request path. Re-run the bootstrap; it converges back to Git.
- **Why pin chart and Argo CD versions?** Reproducible: the same Git commit gives the same
  cluster, and an upgrade is a reviewed PR, not a surprise.
- **How does Prometheus find Pods that come and go?** ServiceMonitor → the Prometheus Operator turns
  it into scrape config that follows the Service's endpoints (Kubernetes service discovery).
