# The MACHINE: one EC2 virtual machine running Ubuntu 24.04 and k3s (a small, complete
# Kubernetes in one program). It is the control plane AND the worker: a single-node cluster.

# The newest official Ubuntu 24.04 image, looked up in AWS's public parameter list (Canonical
# publishes it there), instead of copying an image id that differs per region and goes stale.
data "aws_ssm_parameter" "ubuntu" {
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
}

resource "aws_instance" "k3s" {
  ami                    = data.aws_ssm_parameter.ubuntu.insecure_value
  instance_type          = var.instance_type
  subnet_id              = aws_subnet.public.id
  vpc_security_group_ids = [aws_security_group.k3s.id]
  iam_instance_profile   = aws_iam_instance_profile.node.name

  # A script that runs once on first boot (cloud-init): installs k3s. See user_data.sh.tftpl.
  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    k3s_version          = var.k3s_version
    ecr_provider_version = var.ecr_provider_version
  })
  user_data_replace_on_change = true # changed script -> new machine (it only runs on first boot)

  # Instance metadata service (169.254.169.254): where programs on the machine get the role's
  # credentials. "required" = IMDSv2 only (needs a token, blocks a common attack).
  # hop limit 2: Pods are one network "hop" further away than the machine itself; with 1 they
  # could not reach it, and MLflow in a Pod could not get the role's S3 credentials.
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = 20 # GB: Ubuntu + k3s + images
    encrypted   = true
  }

  # A new Ubuntu image is published every few weeks. Without this, the next `terraform apply`
  # would REPLACE the machine (and the cluster on it) just because the lookup changed.
  lifecycle {
    ignore_changes = [ami]
  }

  tags = { Name = "${var.name}-node" }
}
