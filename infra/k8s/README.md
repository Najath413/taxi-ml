# Kubernetes: the prediction API on a local cluster

The API runs as **2 copies** on a local Kubernetes cluster made by [kind](https://kind.sigs.k8s.io/)
(each node is a Docker container). MLflow and RustFS stay in Docker Compose. The API reaches MLflow
as `http://mlflow:5000`: the compose container also joins kind's Docker network (`make cluster`).
Since Phase 7, Argo CD deploys these manifests from Git ([../gitops/README.md](../gitops/README.md)).

```
┌──── kind cluster "taxi" (Kubernetes 1.37) ─────────────┐        ┌── Docker Compose ──┐
│ control-plane   worker            worker2              │        │ mlflow  :5000      │
│                 [api copy]        [api copy]   ──────────────────► rustfs  :9000     │
│        Service taxi-api  ◄── http://127.0.0.1:30080    │  model └────────────────────┘
└────────────────────────────────────────────────────────┘
```

| File | What it is |
|---|---|
| `kind-cluster.yaml` | The cluster: 1 control plane + 2 workers, node image pinned by digest, port 30080 published on 127.0.0.1 |
| `base/` | What **every** environment shares (`base/kustomization.yaml` lists the files): |
| `base/namespace.yaml` | Namespace `taxi` |
| `base/serviceaccount.yaml` | The API's own identity, with no Kubernetes API token in its Pods |
| `base/configmap.yaml` | Settings that are the same everywhere: model name and alias |
| `base/deployment.yaml` | 2 copies, rolling updates without downtime, probes, resources, security, spread over nodes |
| `base/service.yaml` | One stable address in front of the ready copies (ClusterIP: inside the cluster only) |
| `base/pdb.yaml` | Keep at least 1 copy during planned maintenance (`kubectl drain`) |
| `overlays/local/` | What is **different on the laptop**: |
| `overlays/local/kustomization.yaml` | Starts from `base/`, applies the patches below, sets **the image version** (a commit id) |
| `overlays/local/service-nodeport.yaml` | Patch: Service type NodePort 30080, so the laptop can reach it |
| `overlays/local/mlflow-address.yaml` | Patch: adds the MLflow address (`http://mlflow:5000`, the compose container on kind's network) |
| `overlays/local/serviceaccount.yaml` | Patch: the pull secret `ghcr-pull` for the private ghcr.io image (the Secret itself is not in Git) |
| `overlays/aws/` | What is **different in AWS** (k3s on EC2, `infra/terraform/aws-k3s/`): |
| `overlays/aws/kustomization.yaml` | Base + MLflow + Ingress; images from ECR, this environment's versions |
| `overlays/aws/mlflow-storage.yaml` | ConfigMap `mlflow-config`: MLflow's S3 bucket in this environment |
| `overlays/aws/ingress.yaml` | `http://<public ip>/` -> the API, through k3s's Traefik (MLflow is not exposed) |
| `overlays/aws/mlflow-address.yaml` | Patch: the API talks to `http://mlflow:5000` |
| `overlays/eks/` | What is **different on Amazon EKS** (`infra/terraform/aws-eks/`): |
| `overlays/eks/kustomization.yaml` | Base + MLflow + a default disk type; images from ECR |
| `overlays/eks/storageclass.yaml` | `ebs-gp3`: claims get a real, encrypted EBS volume (EBS CSI driver) |
| `overlays/eks/service-loadbalancer.yaml` | Patch: Service type LoadBalancer = an AWS Network Load Balancer; closed until `open-api.ps1` |
| `overlays/eks/mlflow-storage.yaml`, `mlflow-address.yaml` | As in `overlays/aws`, with the EKS bucket |
| `mlflow/` | MLflow server inside the cluster, shared by `aws` and `eks`: SQLite on a volume, model files in S3, service account `mlflow` |
| `traffic.py` | Sends requests and reports every second what answered: proof of (no) downtime |

### Base and overlays (Kustomize)

The same app runs in several places (laptop now, AWS k3s next, EKS later). Copying all the YAML
per place would drift apart, so the files are split:

```
base/              the shared truth: Deployment, Service, PDB, probes, security, model name
overlays/local/    = base + "NodePort 30080" + "MLflow at mlflow:5000" + pull secret + image version
overlays/aws/      = base + "Ingress"        + mlflow/ + "bucket taxi-k3s-..." + image versions (ECR)
overlays/eks/      = base + "LoadBalancer"   + mlflow/ + "bucket taxi-eks-..." + "EBS disks" + image versions
```

A patch holds only the fields that change; Kustomize merges it into the base object with the
same kind and name. See the result with `kubectl kustomize infra/k8s/overlays/local`.
Each environment has **its own image version**, so a new version can go to one environment,
be checked, and only then to the next: the usual "staging first, then production".

The rules for these files (limits, probes, non-root, image pinned to a commit, ...) are tested in
`tests/test_k8s_manifests.py`; CI also validates them against a real kind cluster.

## Requirements

- Docker Desktop with **cgroup v2**: `docker info --format '{{.CgroupVersion}}'` must print `2`.
  On Windows this needs WSL 2.5 or newer (`wsl --update`).
- kind 0.33 and kubectl 1.37: `winget install Kubernetes.kind Kubernetes.kubectl`
  (Docker Desktop's own kubectl is older; `.\tasks.ps1 kubectl` uses winget's).
- About 2.5 GB of free memory for the cluster and 2 API copies. Stop Airflow while using it
  (`docker compose stop airflow`); with less memory, copies take minutes to start (see below).

## Start, deploy, use

```powershell
docker compose up -d mlflow                       # MLflow + RustFS (the model registry)
.\tasks.ps1 cluster                                # create the 3-node cluster (~1.5 min)
.\tasks.ps1 image                                  # build the API image for this commit, load it into the nodes
# put the printed commit id in overlays/local/kustomization.yaml (images: newTag), then:
.\tasks.ps1 deploy                                 # apply everything, wait until the copies are ready
.\tasks.ps1 kubectl -n taxi get pods -o wide       # 2 copies, one per worker
Invoke-RestMethod http://127.0.0.1:30080/health    # {"status": "ok", "model_version": "4", "instance": "taxi-api-..."}
.\tasks.ps1 cluster-delete                         # remove it all and free the memory
```

On Linux/macOS: `make cluster`, `make image`, `make deploy`, `kubectl ...`, `make cluster-delete`.

Use `127.0.0.1`, not `localhost`: on Windows `localhost` first tries IPv6 and waits ~1 s per request.

## Scenarios to try

Run `.\tasks.ps1 traffic --seconds 300` in a second terminal during each one: it shows every
second how many requests worked and which copy (and version) answered.

| # | Scenario | Do | What happens | Measured here |
|---|---|---|---|---|
| 1 | A copy crashes | `kubectl -n taxi delete pod <name>` | A replacement starts at once; it gets traffic only once ready | 293 ok, 0 failed |
| 2 | New version | change `newTag` in `overlays/local/`, `.\tasks.ps1 deploy` | Rolling update: +1 new, wait until ready, -1 old, repeat; both versions answer for a while | 650 ok, 1 timeout (laptop overloaded, no copy had been stopped yet) |
| 3 | Broken version | `kubectl -n taxi set env deployment/taxi-api MODEL_ALIAS=staging` | New copy can't load a model, `CrashLoopBackOff`; the rollout stops, the old copies keep serving | 545 ok, 0 errors caused by the bad copy |
|   | Roll back | `kubectl -n taxi rollout undo deployment/taxi-api`, then `.\tasks.ps1 deploy` | Back to the previous version; `deploy` puts the cluster back in line with Git | |
| 4 | More traffic | `kubectl -n taxi scale deployment/taxi-api --replicas=3` | A 3rd copy; requests spread over all 3. `deploy` sets Git's 2 again | 27 requests: 11 / 9 / 7 |
| 5 | A node dies | `docker stop taxi-worker` (later `docker start taxi-worker`) | ~50 s until the node is NotReady: requests to its copy time out. 30 s later the copy is recreated on the other worker | 1295 ok, 24 failed in the ~50 s window |
| 6 | Maintenance | `kubectl drain taxi-worker2 --ignore-daemonsets --delete-emptydir-data`, then `kubectl uncordon taxi-worker2` | Copies are moved one at a time; the PDB refuses the 2nd eviction until the 1st replacement is ready | 510 ok, 0 failed |

Useful commands while trying them:

```powershell
.\tasks.ps1 kubectl -n taxi get pods -o wide -w              # watch Pods change (Ctrl+C to stop)
.\tasks.ps1 kubectl -n taxi get events --sort-by=.lastTimestamp
.\tasks.ps1 kubectl -n taxi rollout history deployment/taxi-api
.\tasks.ps1 kubectl -n taxi describe pod <name>              # probes, restarts, why it isn't ready
.\tasks.ps1 kubectl -n taxi logs <name> [--previous]         # the API's output (--previous: before the last restart)
.\tasks.ps1 kubectl diff -k infra/k8s/overlays/local         # does the cluster still match Git?
```

## What we learned running it

- **Node failure is not free.** A dead node can't report anything, so Kubernetes needs ~50 s to
  notice; requests sent to its copy fail meanwhile. Production adds client retries and load
  balancer health checks, and spreads copies over data centres (zones).
- **Probes must fit the real startup time.** Under memory pressure, loading the model took over
  2 minutes; a 2-minute startup probe killed copies in the middle of loading. Now 5 minutes.
- **Liveness must be lenient.** A strict liveness probe (3 s timeout, 3 failures) restarted
  copies that were only slow because the laptop was overloaded. Each restart reloads the model,
  which adds load: a *restart storm*. Now: 5 s timeout, 1 minute of failures before a restart.
- **Kubernetes can't create memory.** Every problem here came from the laptop running out of
  RAM; the cluster recovered by itself each time memory was freed. Production: right-sized nodes
  and autoscaling.
- **Test the real dependency call.** A Pod got 200 from MLflow's `/health` but 403 on real
  registry calls until `host.docker.internal` was added to MLflow's `--allowed-hosts`.
- **Git is the truth.** `kubectl scale`, `set env` and `rollout undo` change the cluster but not
  the files; `kubectl diff -k infra/k8s/overlays/local` shows the difference and `deploy` restores Git's state.

## Local vs production

These manifests are production-style. What changes on a real cluster (e.g. AWS EKS):

| Here | Production |
|---|---|
| kind: 3 containers on one laptop | Managed control plane; nodes are VMs in 2-3 availability zones, added automatically when full |
| `kind load` copies the image in | Nodes pull the image CI built from a registry (ghcr.io, ECR), named by digest; images scanned and signed |
| NodePort on 127.0.0.1:30080 | A LoadBalancer Service or Ingress/Gateway: a cloud load balancer, DNS name, HTTPS |
| MLflow via `host.docker.internal` | MLflow as a proper service with PostgreSQL and S3; permissions through IAM roles |
| `kubectl apply` by hand | GitOps (Argo CD, Flux) or a CI deploy job; staging before production (Kustomize overlays) |
| Fixed 2 replicas | HorizontalPodAutoscaler adds copies when busy |
| `kubectl logs`, `traffic.py` | Central logs, Prometheus metrics, Grafana dashboards, alerts (Phase 6) |
| Everyone is admin | RBAC, NetworkPolicies, Pod Security policies |
