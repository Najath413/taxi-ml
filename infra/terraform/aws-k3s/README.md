# AWS environment: k3s on one EC2 machine (Terraform)

A second, "prod-like" Kubernetes cluster in AWS, next to the laptop's kind cluster. Terraform
creates everything from the `.tf` files in this folder and deletes it all again with one command.
(Phase 5b, step towards EKS.)

```
your laptop ── kubectl (6443), browser (80) ── only from YOUR IP ──┐
                                                                    ▼
AWS ap-south-1 ─ VPC 10.40.0.0/16 ─ public subnet ─ EC2 t3.medium, Ubuntu 24.04
                                                     └ k3s v1.37 (control plane + worker)
                                                         IAM role ─► S3 bucket (MLflow files)
                                                                  ─► SSM (shell, no SSH)
```

| File | What it creates |
|---|---|
| `versions.tf` | Terraform + provider versions; AWS region/profile; tags on everything |
| `variables.tf` | Inputs (region, machine size, k3s version, allowed IP) |
| `network.tf` | VPC, internet gateway, public subnet, route table, security group (6443 + 80 from your IP only) |
| `iam.tf` | Role for the machine: SSM + read/write on the MLflow bucket only. No access keys anywhere |
| `s3.tf` | Private S3 bucket for MLflow's model files |
| `ec2.tf` + `user_data.sh.tftpl` | The machine; installs k3s at first boot |
| `outputs.tf` | Public IP, machine id, bucket name |
| `kubeconfig.ps1` | Adds the cluster to kubectl as context `aws-taxi` (through SSM) |
| `.terraform.lock.hcl` | Exact provider versions (like a requirements file); committed |

## Use

```powershell
aws sso login --profile taxi                      # your AWS login (expires after some hours)
cd infra\terraform\aws-k3s
terraform init                                    # once: download the providers
terraform plan '-out=k3s.tfplan'                  # what WOULD change? (creates nothing)
terraform apply k3s.tfplan                        # create it (~1 min), then k3s installs (~2 min)
.\kubeconfig.ps1                                  # context aws-taxi -> kubectl get nodes
kubectl config use-context kind-taxi              # switch back to the laptop cluster (when it exists)
terraform destroy                                 # DELETE everything: cost back to $0
```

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
