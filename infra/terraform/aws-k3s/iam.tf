# IAM: what the MACHINE may do in AWS, with no access keys anywhere.

#
# A role is a set of permissions that something can "wear". The machine wears this role through
# an instance profile; programs on it (the SSM agent, later MLflow) get short-lived credentials
# for it automatically from the instance metadata service. Nothing to store, nothing to leak.

data "aws_iam_policy_document" "ec2_can_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"] # only EC2 machines may wear this role
    }
  }
}

resource "aws_iam_role" "node" {
  name               = "${var.name}-node"
  assume_role_policy = data.aws_iam_policy_document.ec2_can_assume.json
}

# AWS's ready-made policy for Systems Manager: shell access and running commands, without SSH.
resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.node.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

# Our own policy, as small as possible ("least privilege"): read and write in OUR bucket only.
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
  role   = aws_iam_role.node.id
  policy = data.aws_iam_policy_document.mlflow_bucket.json
}

resource "aws_iam_instance_profile" "node" {
  name = "${var.name}-node"
  role = aws_iam_role.node.name
}
