# ADD-ONS: system software that EKS installs, upgrades and supports inside the cluster.
# (k3s bundled its own equivalents: flannel, coredns, local-path storage, Traefik.)
#
#   vpc-cni                - pod networking: every pod gets a real IP address from the VPC subnet
#   kube-proxy             - makes Service addresses (e.g. taxi-api:80) work on every node
#   eks-pod-identity-agent - hands AWS credentials to pods whose service account has a role
#   coredns                - DNS inside the cluster: "mlflow" -> the MLflow Service's address
#   aws-ebs-csi-driver     - creates real EBS disks for PersistentVolumeClaims (MLflow's database)

# Each add-on in the version AWS marks as the default for our Kubernetes version.
data "aws_eks_addon_version" "default" {
  for_each           = toset(["vpc-cni", "kube-proxy", "eks-pod-identity-agent", "coredns", "aws-ebs-csi-driver"])
  addon_name         = each.key
  kubernetes_version = aws_eks_cluster.main.version
}

# DaemonSets (one copy per node): install them before the nodes exist, so a new node starts with
# networking and is Ready at once.
resource "aws_eks_addon" "before_nodes" {
  for_each      = toset(["vpc-cni", "kube-proxy", "eks-pod-identity-agent"])
  cluster_name  = aws_eks_cluster.main.name
  addon_name    = each.key
  addon_version = data.aws_eks_addon_version.default[each.key].version
}

# Deployments (normal pods): they need nodes to run on, so they come after the node group.
resource "aws_eks_addon" "coredns" {
  cluster_name  = aws_eks_cluster.main.name
  addon_name    = "coredns"
  addon_version = data.aws_eks_addon_version.default["coredns"].version
  depends_on    = [aws_eks_node_group.main]
}

resource "aws_eks_addon" "ebs_csi" {
  cluster_name  = aws_eks_cluster.main.name
  addon_name    = "aws-ebs-csi-driver"
  addon_version = data.aws_eks_addon_version.default["aws-ebs-csi-driver"].version

  # The driver's pods (service account ebs-csi-controller-sa) get the ebs-csi role from iam.tf.
  pod_identity_association {
    role_arn        = aws_iam_role.ebs_csi.arn
    service_account = "ebs-csi-controller-sa"
  }

  depends_on = [aws_eks_node_group.main, aws_eks_addon.before_nodes]
}

# EKS POD IDENTITY for MLflow: pods in namespace "taxi" running as service account "mlflow"
# (infra/k8s/mlflow/mlflow.yaml) receive the mlflow role = access to our S3 bucket, nothing else.
resource "aws_eks_pod_identity_association" "mlflow" {
  cluster_name    = aws_eks_cluster.main.name
  namespace       = "taxi"
  service_account = "mlflow"
  role_arn        = aws_iam_role.mlflow.arn
}
