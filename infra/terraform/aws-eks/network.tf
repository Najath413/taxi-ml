# NETWORK: a VPC with TWO public subnets, in two availability zones (separate data centres).
#
#   VPC 10.50.0.0/16 ─── Internet Gateway ─── internet
#    ├─ public subnet 10.50.1.0/24 (zone a) ── worker node 1
#    └─ public subnet 10.50.2.0/24 (zone b) ── worker node 2
#
# Why two? EKS refuses to create a cluster with subnets in fewer than 2 zones: its control plane
# (run by AWS, not on our machines) must survive the loss of one data centre.
#
# Production keeps the nodes in PRIVATE subnets and reaches the internet through NAT gateways
# (~$1/day each). Here the nodes are in public subnets but have NO inbound rule from the
# internet: only the load balancer may reach them, on the ports Kubernetes opens for it.

data "aws_availability_zones" "available" {
  state = "available"
}

locals {
  zones = slice(data.aws_availability_zones.available.names, 0, 2)
}

resource "aws_vpc" "main" {
  cidr_block           = "10.50.0.0/16" # different from aws-k3s (10.40), so both could exist at once
  enable_dns_support   = true
  enable_dns_hostnames = true # EKS nodes need DNS names
  tags                 = { Name = "${var.name}-vpc" }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id
  tags   = { Name = "${var.name}-igw" }
}

resource "aws_subnet" "public" {
  count                   = length(local.zones) # two subnets: count.index = 0, 1
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.50.${count.index + 1}.0/24"
  availability_zone       = local.zones[count.index]
  map_public_ip_on_launch = true # nodes need a public IP to reach ECR and EKS without a NAT gateway

  tags = {
    Name = "${var.name}-public-${local.zones[count.index]}"
    # Labels that Kubernetes reads: "put internet-facing load balancers in this subnet".
    "kubernetes.io/role/elb"            = "1"
    "kubernetes.io/cluster/${var.name}" = "shared"
  }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }
  tags = { Name = "${var.name}-public" }
}

resource "aws_route_table_association" "public" {
  count          = length(aws_subnet.public)
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

# Who may reach the cluster: by default only this laptop's current public IP.
data "http" "my_ip" {
  url = "https://checkip.amazonaws.com"
}

locals {
  allowed_cidr = var.allowed_cidr != "" ? var.allowed_cidr : "${chomp(data.http.my_ip.response_body)}/32"
}

# No security group here: EKS creates one for the cluster and its nodes (the "cluster security
# group"). It lets the nodes and the control plane talk to each other and blocks everything
# from outside. When we ask for a load balancer, Kubernetes adds the rules it needs itself.
