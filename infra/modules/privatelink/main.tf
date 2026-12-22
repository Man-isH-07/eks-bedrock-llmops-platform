# ---------------------------------------------------------------------------
# 1. Security Group for the Bedrock Interface Endpoint
#    Least privilege: allow HTTPS (443) ONLY from inside our VPC CIDR,
#    never from 0.0.0.0/0.
# ---------------------------------------------------------------------------
resource "aws_security_group" "bedrock_endpoint" {
  count = var.enable_bedrock_endpoint ? 1 : 0

  name        = "${var.name_prefix}-bedrock-vpce-sg"
  description = "Allow HTTPS from inside the VPC to the bedrock-runtime PrivateLink endpoint."
  vpc_id      = var.vpc_id

  ingress {
    description = "HTTPS from VPC private workloads"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = [var.vpc_cidr_block]
  }

  # No broad egress needed for an inbound Interface Endpoint
  tags = {
    Name = "${var.name_prefix}-bedrock-vpce-sg"
  }
}

# ---------------------------------------------------------------------------
# 2. Interface VPC Endpoint (AWS PrivateLink) for Amazon Bedrock Runtime
#    - Drops a private ENI (10.0.x.x IP) into each private subnet.
#    - private_dns_enabled = true makes bedrock-runtime.<region>.amazonaws.com
#      resolve to that private IP instead of a public AWS IP!
#    - Inference traffic (prompts + responses) NEVER touches the internet or NAT.
# ---------------------------------------------------------------------------
resource "aws_vpc_endpoint" "bedrock_runtime" {
  count = var.enable_bedrock_endpoint ? 1 : 0

  vpc_id              = var.vpc_id
  service_name        = "com.amazonaws.${var.aws_region}.bedrock-runtime"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = var.private_subnet_ids
  security_group_ids  = [aws_security_group.bedrock_endpoint[0].id]
  private_dns_enabled = true

  tags = {
    Name = "${var.name_prefix}-bedrock-runtime-vpce"
  }
}

# ---------------------------------------------------------------------------
# 3. Gateway VPC Endpoint for Amazon S3 (COMPLETELY FREE!)
#    - No ENI, no Security Group, no hourly cost.
#    - Adds a route entry directly into our private route tables so S3 traffic
#      goes straight over the AWS backbone and bypasses the NAT Gateway.
# ---------------------------------------------------------------------------
resource "aws_vpc_endpoint" "s3" {
  count = var.enable_s3_endpoint ? 1 : 0

  vpc_id            = var.vpc_id
  service_name      = "com.amazonaws.${var.aws_region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = var.private_route_table_ids

  tags = {
    Name = "${var.name_prefix}-s3-gw-vpce"
  }
}
