# NETWORK: our own private network in AWS (a VPC), with one public subnet.
#
#   VPC 10.40.0.0/16 ─── Internet Gateway ─── internet
#    └─ public subnet 10.40.1.0/24 (one availability zone)
#        └─ the k3s machine (gets a public IP)
#
# Production uses 2-3 availability zones (separate data centres) and keeps machines in PRIVATE
# subnets behind a load balancer and a NAT gateway. A NAT gateway costs ~$1/day on its own, so
# this learning setup uses one public subnet, locked down by the security group below.

data "aws_availability_zones" "available" {
  state = "available"
}

resource "aws_vpc" "main" {
  cidr_block           = "10.40.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = "${var.name}-vpc" }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id
  tags   = { Name = "${var.name}-igw" }
}

resource "aws_subnet" "public" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.40.1.0/24"
  availability_zone       = data.aws_availability_zones.available.names[0]
  map_public_ip_on_launch = true
  tags                    = { Name = "${var.name}-public" }
}

# "Public" subnet = its route table sends internet traffic (0.0.0.0/0) to the Internet Gateway.
resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }
  tags = { Name = "${var.name}-public" }
}

resource "aws_route_table_association" "public" {
  subnet_id      = aws_subnet.public.id
  route_table_id = aws_route_table.public.id
}

# SECURITY GROUP: the machine's firewall. Everything inbound is blocked unless a rule allows it.
# Only YOUR IP may reach the Kubernetes API (6443) and the app (80). No SSH port at all: we get
# a shell through AWS Systems Manager (SSM) instead, which needs no open port and no SSH key.
data "http" "my_ip" {
  url = "https://checkip.amazonaws.com" # AWS's own "what is my IP" service
}

locals {
  allowed_cidr = var.allowed_cidr != "" ? var.allowed_cidr : "${chomp(data.http.my_ip.response_body)}/32"
}

resource "aws_security_group" "k3s" {
  name        = "${var.name}-node"
  description = "k3s node: Kubernetes API and app from one IP only"
  vpc_id      = aws_vpc.main.id
}

resource "aws_vpc_security_group_ingress_rule" "kube_api" {
  security_group_id = aws_security_group.k3s.id
  description       = "kubectl from the laptop"
  cidr_ipv4         = local.allowed_cidr
  ip_protocol       = "tcp"
  from_port         = 6443
  to_port           = 6443
}

resource "aws_vpc_security_group_ingress_rule" "app" {
  security_group_id = aws_security_group.k3s.id
  description       = "the prediction API"
  cidr_ipv4         = local.allowed_cidr
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
}

# Outbound: allowed everywhere (download k3s and images, reach S3 and SSM).
resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.k3s.id
  description       = "downloads (k3s, images), S3, ECR, SSM"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}
