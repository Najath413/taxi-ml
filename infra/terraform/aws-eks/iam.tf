# IAM: who may do what. EKS needs FOUR roles here (k3s had one for everything):
#
#   cluster role  - worn by the EKS control plane (AWS's part) to manage AWS things for us
#   node role     - worn by the worker machines: join the cluster, set up pod networking, pull images
#   mlflow role   - worn by the MLflow POD only: read/write our S3 bucket   } "EKS Pod Identity":
#   ebs-csi role  - worn by the EBS disk driver POD only: create/attach disks } permissions per pod
#
# On k3s the whole machine had S3 access, so EVERY pod on it had it too. Here only MLflow does.

# ---- 1. Cluster role ------------------------------------------------------------------------
data "aws_iam_policy_document" "eks_can_assume" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]
    principals {
      type        = "Service"
      identifiers = ["eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "cluster" {
  name               = "${var.name}-cluster"
  assume_role_policy = data.aws_iam_policy_document.eks_can_assume.json
}

resource "aws_iam_role_policy_attachment" "cluster" {
  role       = aws_iam_role.cluster.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEKSClusterPolicy"
}

# ---- 2. Node role ---------------------------------------------------------------------------
data "aws_iam_policy_document" "ec2_can_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "node" {
  name               = "${var.name}-node"
  assume_role_policy = data.aws_iam_policy_document.ec2_can_assume.json
}

# AWS's ready-made policies for worker nodes.
resource "aws_iam_role_policy_attachment" "node" {
  for_each = toset([
    "AmazonEKSWorkerNodePolicy",          # join the cluster
    "AmazonEKS_CNI_Policy",               # give every pod an IP address from the VPC (the "VPC CNI")
    "AmazonEC2ContainerRegistryPullOnly", # pull images from ECR (EKS nodes have the ECR login built in)
    "AmazonSSMManagedInstanceCore",       # a shell on a node through SSM, for debugging (no SSH)
  ])
  role       = aws_iam_role.node.name
  policy_arn = "arn:aws:iam::aws:policy/${each.key}"
}

# ---- 3 + 4. Pod roles (EKS Pod Identity) ----------------------------------------------------
# "pods.eks.amazonaws.com" = the Pod Identity agent on each node. It hands the role's short-lived
# credentials only to pods running with the Kubernetes service account named in addons.tf.
data "aws_iam_policy_document" "pod_can_assume" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]
    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "mlflow" {
  name               = "${var.name}-mlflow"
  assume_role_policy = data.aws_iam_policy_document.pod_can_assume.json
}

data "aws_iam_policy_document" "mlflow_bucket" {
  statement {
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.mlflow.arn]
  }
  statement {
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.mlflow.arn}/*"]
  }
}

resource "aws_iam_role_policy" "mlflow_bucket" {
  name   = "mlflow-bucket"
  role   = aws_iam_role.mlflow.id
  policy = data.aws_iam_policy_document.mlflow_bucket.json
}

resource "aws_iam_role" "ebs_csi" {
  name               = "${var.name}-ebs-csi"
  assume_role_policy = data.aws_iam_policy_document.pod_can_assume.json
}

resource "aws_iam_role_policy_attachment" "ebs_csi" {
  role       = aws_iam_role.ebs_csi.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonEBSCSIDriverPolicy"
}
