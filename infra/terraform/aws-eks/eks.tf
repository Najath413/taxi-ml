# THE EKS CLUSTER = the Kubernetes "brain" (API server, scheduler, etcd database), run by AWS
# on machines we never see, in 2+ availability zones. AWS patches and backs it up; we pay
# $0.10/hour for it. On k3s this brain ran on our own EC2 machine.
resource "aws_eks_cluster" "main" {
  name     = var.name
  version  = var.kubernetes_version
  role_arn = aws_iam_role.cluster.arn

  vpc_config {
    subnet_ids = aws_subnet.public[*].id

    # The API server (what kubectl talks to) gets two doors:
    endpoint_public_access  = true                 # from the internet ...
    public_access_cidrs     = [local.allowed_cidr] # ... but only from your IP
    endpoint_private_access = true                 # from inside the VPC: how the nodes reach it
  }

  # Who may use kubectl: "access entries", managed through the EKS API (not a ConfigMap).
  # The identity that creates the cluster (your `taxi` SSO login) becomes cluster admin.
  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = true
  }

  # Install NO networking add-ons automatically: addons.tf installs them, so every piece is
  # visible here and its version is chosen on purpose.
  bootstrap_self_managed_addons = false

  depends_on = [aws_iam_role_policy_attachment.cluster]
}

# THE WORKER NODES: a "managed node group" = EC2 machines that EKS creates, joins to the cluster
# and replaces for us (k3s: one machine we built ourselves with a boot script).
resource "aws_eks_node_group" "main" {
  cluster_name    = aws_eks_cluster.main.name
  node_group_name = "main"
  node_role_arn   = aws_iam_role.node.arn
  subnet_ids      = aws_subnet.public[*].id # spread over both zones

  ami_type       = "AL2023_x86_64_STANDARD" # Amazon Linux 2023 built for EKS, Kubernetes version = the cluster's
  instance_types = [var.node_instance_type]
  capacity_type  = "ON_DEMAND" # SPOT would be ~70% cheaper, but AWS may take the machine back at any time
  disk_size      = 20          # GB per node (images + logs)

  scaling_config {
    desired_size = var.node_count
    min_size     = 1
    max_size     = var.node_count + 1
  }

  update_config {
    max_unavailable = 1 # upgrade one node at a time: the API keeps one copy running
  }

  depends_on = [
    aws_iam_role_policy_attachment.node,
    aws_eks_addon.before_nodes, # networking must exist first, or the nodes never become Ready
  ]
}
