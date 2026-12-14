# AWS environment: k3s on one EC2 machine (Terraform)

A second, "prod-like" Kubernetes cluster in AWS, next to the laptop's kind cluster. Terraform
creates everything from the `.tf` files in this folder and deletes it all again with one command.
(Phase 5b, step towards EKS.)

```
your laptop ── kubectl (6443), browser (80) ── only from YOUR IP ──┐
                                                                    ▼
AWS ap-south-1 ─ VPC 10.40.0.0/16 ─ public subnet ─ EC2 t3.medium, Ubuntu 24.04
                                                     └ k3s v1.37 (control plane + worker)
                                                         ├ Traefik ingress :80 ─► 2 API copies
                                                         └ MLflow (SQLite on disk)
                                                     IAM role ─► S3 bucket (MLflow model files)
                                                              ─► ECR (pull API + MLflow images)
                                                              ─► SSM (shell, no SSH)
```

| File | What it creates |
|---|---|
| `versions.tf` | Terraform + provider versions; AWS region/profile; tags on everything |
| `variables.tf` | Inputs (region, machine size, k3s version, allowed IP) |
| `network.tf` | VPC, internet gateway, public subnet, route table, security group (6443 + 80 from your IP only) |
| `iam.tf` | Role for the machine: SSM + read/write on the MLflow bucket only. No access keys anywhere |
| `s3.tf` | Private S3 bucket for MLflow's model files (name = prefix + account id, same after re-create) |
| `ecr.tf` | Image registries `taxi-ml/api`, `taxi-ml/mlflow`: immutable tags, scanned on push |
| `ec2.tf` + `user_data.sh.tftpl` | The machine; at first boot installs `ecr-credential-provider` (checksum-verified) and k3s |
| `outputs.tf` | Public IP, machine id, bucket name |
| `kubeconfig.ps1` | Adds the cluster to kubectl as context `aws-taxi` (through SSM) |
| `../push-images.ps1` | Pushes the image versions that `overlays/aws` asks for to ECR (shared with `aws-eks`) |
| `.terraform.lock.hcl` | Exact provider versions (like a requirements file); committed |

## Use: a full session

```powershell
aws sso login --profile taxi                       # 1. your AWS login (expires after some hours)
docker compose up -d mlflow                        # 2. the laptop's MLflow (the model is copied from it)
cd infra\terraform\aws-k3s
terraform init                                     #    once: download the providers
terraform plan '-out=k3s.tfplan'                   # 3. what WOULD change? (creates nothing)
terraform apply k3s.tfplan                         # 4. create it (~1 min) + k3s install (~2 min)
.\kubeconfig.ps1                                   # 5. kubectl context aws-taxi
..\push-images.ps1 -Overlay aws                    # 6. images -> ECR (~1.5 min)
cd ..\..\..
kubectl --context aws-taxi apply -f infra/k8s/base/namespace.yaml
kubectl --context aws-taxi apply -k infra/k8s/overlays/aws -l app=mlflow     # 7. MLflow first
kubectl --context aws-taxi -n taxi port-forward svc/mlflow 5001:5000         #    (second terminal, keep open)
python -m src.promote --to http://127.0.0.1:5001   # 8. copy the @production model laptop -> AWS
kubectl --context aws-taxi apply -k infra/k8s/overlays/aws                   # 9. the API (2 copies)
Invoke-RestMethod http://<public_ip>/health        # 10. from the laptop, over the internet
cd infra\terraform\aws-k3s; terraform destroy     # 11. DELETE everything at the end: cost back to $0
```

Why MLflow first: the API copies load the model at startup and stop if there is none (fail fast).
Deploying them before step 8 only makes them restart until the model is there.

### What was measured (first run)

| Step | Result |
|---|---|
| `terraform apply` | 16 resources in 56 s (ECR + new machine later: 66 s) |
| k3s ready | ~2 min after apply |
| Push images | API 186 MB + MLflow 322 MB (compressed) in 84 s |
| Pull from ECR by the node | MLflow image in 16 s, with the machine's IAM role only |
| `src.promote` | 14 files copied unchanged in 23 s; second run copies nothing |
| API rollout | 2 copies Ready in 23 s (2-5 min on the laptop, which was short on memory) |
| `/predict` over the internet | 13.46 min, the same as on the laptop; 93 ok, 0 failed in 30 s |

**Cost:** about $0.05/hour while it exists (t3.medium ~$0.045, public IP $0.005, 20 GB disk).
About $1.25 per day, ~$37 per month if forgotten. **Destroy it when you stop for the day.**

**Your IP changes** (new Wi-Fi, router restart): kubectl then times out. Run `terraform plan` /
`apply` again: the security group follows your current IP.

## Simpler than production (on purpose, to keep it cheap)

| Here | Production |
|---|---|
| 1 machine = control plane + worker | Managed control plane (EKS) + worker nodes in 2-3 availability zones |
| Public subnet, firewall to one IP | Private subnets, NAT gateway, load balancer in front, VPN/SSO for kubectl |
| k3s's built-in Traefik ingress on the node | AWS Load Balancer Controller: a real ALB with HTTPS |
| Terraform state in a local file | State in S3 with locking, changes through CI (plan on PR, apply after merge) |
| One admin kubeconfig | Each person signs in with their own AWS identity (EKS access entries) |
| Images pushed from the laptop | CI pushes to ECR after a merge, with OIDC (no stored AWS keys in GitHub) |
| Node role used by every Pod (IMDS) | Each Pod gets its own role (IRSA / EKS Pod Identity): MLflow could reach S3, the API not |
| MLflow on SQLite, 1 copy | MLflow on PostgreSQL (RDS), several copies, with a login in front |
