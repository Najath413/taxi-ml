# AWS environment: Amazon EKS (Terraform)

The same app as on the laptop (kind) and on k3s (`../aws-k3s`), now on **Amazon EKS**: a
Kubernetes cluster whose control plane AWS runs for us. Terraform creates everything from the
`.tf` files in this folder; `destroy.ps1` deletes it all again. (Phase 5b, step 2.)

```
your laptop ── kubectl ── only from YOUR IP ──► EKS control plane (run by AWS, 2+ zones, $0.10/h)
            └─ browser ── only from YOUR IP ──► Network Load Balancer :80
                                                        │
AWS ap-south-1 ─ VPC 10.50.0.0/16                       ▼
   ├─ public subnet zone a ─ node 1 (t3.medium) ─┐  2 API copies (one per node)
   └─ public subnet zone b ─ node 2 (t3.medium) ─┘  MLflow ─► EBS volume (its database)
                                                           └► S3 bucket (model files), own IAM role
   nodes' IAM role ─► ECR (pull images), join the cluster, pod networking
```

## k3s vs EKS: what changed

| | k3s (`../aws-k3s`) | EKS (here) |
|---|---|---|
| Control plane (the "brain") | on our EC2 machine | **run by AWS**, in several zones, patched and backed up by AWS |
| Worker machines | 1 machine we built with a boot script | **managed node group**: EKS creates, joins and replaces 2 machines |
| Zones | 1 | **2** (EKS requires it) |
| kubectl login | admin file copied over SSM | **AWS login** (15-min tokens) + EKS **access entries** |
| Networking, DNS | bundled in k3s | EKS **add-ons**: vpc-cni (pods get VPC IPs), kube-proxy, coredns |
| Disks | `local-path`: a folder on the machine | **EBS CSI driver**: a real EBS volume per claim (`ebs-gp3`) |
| S3 access for MLflow | the machine's role, so **every** pod had it | **EKS Pod Identity**: only pods with service account `mlflow` |
| Way in from the internet | Traefik on the machine's port 80 | Service type LoadBalancer = **AWS Network Load Balancer** |
| ECR login | plugin installed by our boot script | built into the EKS node image |
| Cost | ~$0.05/hour | **~$0.25/hour** (control plane $0.10 + 2 nodes $0.09 + NLB ~$0.03 + IPs) |

## Files

| File | What it creates |
|---|---|
| `versions.tf`, `variables.tf` | Terraform + providers; inputs (region, Kubernetes version, node size and count, allowed IP) |
| `network.tf` | VPC, internet gateway, 2 public subnets in 2 zones (tagged for load balancers), route table |
| `iam.tf` | 4 roles: cluster, nodes, MLflow pods (S3 bucket only), EBS driver pods |
| `eks.tf` | The cluster (API reachable from your IP only; access entries) and the managed node group |
| `addons.tf` | vpc-cni, kube-proxy, pod identity agent, coredns, EBS CSI driver; MLflow's pod identity |
| `storage.tf` | Private S3 bucket for MLflow; ECR repositories (same names as aws-k3s: one environment at a time) |
| `outputs.tf` | Cluster name and address, bucket, your allowed IP, the kubeconfig command |
| `kubeconfig.ps1` | Adds the cluster to kubectl as context `aws-eks` |
| `open-api.ps1` | Opens the load balancer to your IP only and waits until the API answers |
| `destroy.ps1` | Deletes the app first (so Kubernetes removes the load balancer and EBS volume), then `terraform destroy` |

## Use: a full session

```powershell
aws sso login --profile taxi                       # 1. your AWS login
docker compose up -d mlflow                        # 2. the laptop's MLflow (the model is copied from it)
cd infra\terraform\aws-eks
terraform init                                     #    once
terraform plan '-out=eks.tfplan'                   # 3. what WOULD change? (creates nothing)
terraform apply eks.tfplan                         # 4. create it (~15 min: the control plane takes ~10)
.\kubeconfig.ps1                                   # 5. kubectl context aws-eks
..\push-images.ps1 -Overlay eks                    # 6. images -> ECR (~1.5 min)
cd ..\..\..
kubectl --context aws-eks apply -f infra/k8s/base/namespace.yaml
kubectl --context aws-eks apply -k infra/k8s/overlays/eks -l app=mlflow      # 7. MLflow first (+ its EBS disk)
kubectl --context aws-eks -n taxi port-forward svc/mlflow 5001:5000          #    (second terminal, keep open)
python -m src.promote --to http://127.0.0.1:5001   # 8. copy the @production model laptop -> EKS
kubectl --context aws-eks apply -k infra/k8s/overlays/eks                    # 9. the API + load balancer
.\infra\terraform\aws-eks\open-api.ps1             # 10. open it to your IP, prints the address
.\infra\terraform\aws-eks\destroy.ps1              # 11. DELETE everything at the end: cost back to $0
```

### What was measured (first run)

| Step | Result |
|---|---|
| `terraform apply` | 30 resources in ~9 min (the control plane ~5.5 min, the 2 nodes ~2 min) |
| Nodes | 2 Ready, one per zone (10.50.1.x and 10.50.2.x), Kubernetes v1.37.3 |
| Push images | API + MLflow to ECR in 130 s |
| MLflow | Ready 51 s after apply; its claim became a 1 GiB encrypted gp3 EBS volume |
| `src.promote` | v1 @production in 31 s; 14 files written to S3 by the MLflow pod's own role |
| API rollout | 2 copies Ready in 27 s, one on each node |
| Load balancer | NLB answered 15 s after `open-api.ps1`; rule in the nodes' security group: your IP, NodePort only |
| `/predict` over the internet | 13.46 min (= laptop, = k3s); 97 ok, 0 failed in 30 s, spread 50/47 over the copies |
| Credentials | MLflow pod: Pod Identity credentials; API pods: none |

### Problems found on the way (and fixed)

| Symptom | Cause | Fix |
|---|---|---|
| `terraform apply` stopped: `lookup eks.ap-south-1.amazonaws.com: no such host` | the laptop's internet/DNS dropped for a moment; AWS went on creating the cluster, Terraform marked it "tainted" (= recreate) | `terraform untaint aws_eks_cluster.main`, wait for ACTIVE, `plan` + `apply` again: only the 7 missing parts were added |
| MLflow pod `Pending`: "no storage class is set" | `apply -l app=mlflow` skipped the StorageClass (it had no `app: mlflow` label) | label it `app: mlflow` |
| MLflow: `unable to open database file` | a new EBS disk belongs to root; MLflow runs as user 10001 | `fsGroup: 10001` in the pod (Kubernetes gives the disk to that group) |
| After a node was replaced and the API restarted, both API copies were on ONE node | the spread rule also counted the old copies (about to be deleted) | `matchLabelKeys: [pod-template-hash]` in base/deployment.yaml: count only the same version |
| `open-api.ps1`: `invalid JSON patch` | Windows PowerShell 5.1 drops `"` inside arguments to programs | pass the patch as a file (`--patch-file`) |

**Never only `terraform destroy`:** the load balancer and the EBS volume were created by
Kubernetes, so Terraform does not know them. `destroy.ps1` deletes them through Kubernetes first.

**Your IP changes:** run `terraform apply` again (the cluster's API follows your IP), then
`open-api.ps1` (the load balancer follows it).

## Simpler than production (on purpose)

| Here | Production |
|---|---|
| Nodes in public subnets (no inbound rule from the internet) | Private subnets + NAT gateways |
| Built-in load balancer support, plain HTTP | AWS Load Balancer Controller, Ingress, HTTPS with a domain (ACM + Route 53) |
| MLflow: SQLite on one EBS volume, reached by port-forward | RDS PostgreSQL, several copies, login in front |
| Terraform state in a local file, applied from the laptop | State in S3 with locking, applied by CI after review |
| Fixed 2 nodes | Autoscaling nodes (Karpenter or Cluster Autoscaler) |
