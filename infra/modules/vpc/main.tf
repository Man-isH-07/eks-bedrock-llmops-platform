locals {
  # How many NAT Gateways to create:
  # - 0 if disabled
  # - 1 if single_nat_gateway = true (dev FinOps: cuts NAT hourly cost by 50%)
  # - 1 per AZ if single_nat_gateway = false (prod HA: no cross-AZ failure domain)
  nat_gateway_count = var.enable_nat_gateway ? (var.single_nat_gateway ? 1 : length(var.private_subnet_cidrs)) : 0
}

# 1. VPC — Your isolated private network inside AWS
resource "aws_vpc" "this" {
  cidr_block = var.vpc_cidr

  # Both DNS flags are REQUIRED for EKS node registration and PrivateLink
  # (PrivateLink overrides public DNS names like bedrock-runtime to private IPs).
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = {
    Name = "${var.name_prefix}-vpc"
  }
}

# 2. Internet Gateway (IGW) — The front door between your VPC and the public internet
resource "aws_internet_gateway" "this" {
  vpc_id = aws_vpc.this.id

  tags = {
    Name = "${var.name_prefix}-igw"
  }
}

# 3. Public Subnets — Reachable from the internet via IGW (for Load Balancers & NAT GW)
resource "aws_subnet" "public" {
  count = length(var.public_subnet_cidrs)

  vpc_id            = aws_vpc.this.id
  cidr_block        = var.public_subnet_cidrs[count.index]
  availability_zone = var.azs[count.index]

  # Security best practice (Checkov CKV_AWS_130): don't auto-assign public IPs
  map_public_ip_on_launch = false

  tags = {
    Name                                        = "${var.name_prefix}-public-${var.azs[count.index]}"
    Tier                                        = "public"
    "kubernetes.io/cluster/${var.cluster_name}" = "shared"
    "kubernetes.io/role/elb"                    = "1" # Tells EKS where to place internet-facing LBs
  }
}

# 4. Private Subnets — No direct internet route (for EKS nodes, Qdrant, PrivateLink ENIs)
resource "aws_subnet" "private" {
  count = length(var.private_subnet_cidrs)

  vpc_id                  = aws_vpc.this.id
  cidr_block              = var.private_subnet_cidrs[count.index]
  availability_zone       = var.azs[count.index]
  map_public_ip_on_launch = false

  tags = {
    Name                                        = "${var.name_prefix}-private-${var.azs[count.index]}"
    Tier                                        = "private"
    "kubernetes.io/cluster/${var.cluster_name}" = "shared"
    "kubernetes.io/role/internal-elb"           = "1" # Tells EKS where to place internal LBs
  }
}

# 5. Elastic IP + NAT Gateway — One-way outbound door for private subnets
#    Private pods can initiate outbound calls (e.g., pull Docker images),
#    but nothing on the internet can initiate connections back in.
resource "aws_eip" "nat" {
  count  = local.nat_gateway_count
  domain = "vpc"

  tags = {
    Name = "${var.name_prefix}-nat-eip-${count.index + 1}"
  }

  depends_on = [aws_internet_gateway.this]
}

resource "aws_nat_gateway" "this" {
  count = local.nat_gateway_count

  allocation_id = aws_eip.nat[count.index].id
  # IMPORTANT: NAT Gateway itself must sit inside a PUBLIC subnet!
  subnet_id = aws_subnet.public[count.index].id

  tags = {
    Name = "${var.name_prefix}-nat-${var.azs[count.index]}"
  }

  depends_on = [aws_internet_gateway.this]
}

# 6. Public Route Table — Sends 0.0.0.0/0 (all internet traffic) to the IGW
resource "aws_route_table" "public" {
  vpc_id = aws_vpc.this.id

  tags = {
    Name = "${var.name_prefix}-public-rt"
  }
}

resource "aws_route" "public_internet" {
  route_table_id         = aws_route_table.public.id
  destination_cidr_block = "0.0.0.0/0"
  gateway_id             = aws_internet_gateway.this.id
}

resource "aws_route_table_association" "public" {
  count = length(aws_subnet.public)

  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

# 7. Private Route Table(s) — One per private subnet so AZs can use their own NAT GW in prod
#    (or share NAT GW [0] when single_nat_gateway = true in dev).
resource "aws_route_table" "private" {
  count  = length(aws_subnet.private)
  vpc_id = aws_vpc.this.id

  tags = {
    Name = "${var.name_prefix}-private-rt-${var.azs[count.index]}"
  }
}

resource "aws_route" "private_nat" {
  count = var.enable_nat_gateway ? length(aws_subnet.private) : 0

  route_table_id         = aws_route_table.private[count.index].id
  destination_cidr_block = "0.0.0.0/0"
  nat_gateway_id         = var.single_nat_gateway ? aws_nat_gateway.this[0].id : aws_nat_gateway.this[count.index].id
}

resource "aws_route_table_association" "private" {
  count = length(aws_subnet.private)

  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private[count.index].id
}
