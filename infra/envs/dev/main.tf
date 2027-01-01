data "aws_caller_identity" "current" {}

locals {
  name_prefix  = "${var.project_name}-${var.environment}"
  cluster_name = local.name_prefix
}

# 1. Networking Layer (VPC, IGW, Public/Private Subnets, Single NAT GW, Route Tables)
module "vpc" {
  source = "../../modules/vpc"

  name_prefix          = local.name_prefix
  vpc_cidr             = var.vpc_cidr
  azs                  = var.azs
  public_subnet_cidrs  = var.public_subnet_cidrs
  private_subnet_cidrs = var.private_subnet_cidrs
  cluster_name         = local.cluster_name
  enable_nat_gateway   = true
  single_nat_gateway   = var.single_nat_gateway
}

# 2. Compute / Kubernetes Layer (EKS Control Plane, Spot Node Group, Pod Identity Add-on)
module "eks" {
  source = "../../modules/eks"

  cluster_name       = local.cluster_name
  vpc_id             = module.vpc.vpc_id
  private_subnet_ids = module.vpc.private_subnet_ids
  capacity_type      = "SPOT"
  desired_size       = 2
  min_size           = 1
  max_size           = 3
}

# 3. Zero-Trust Workload Identity (Pod Identity + ABAC Session Tags + S3 RAG Bucket)
module "pod_identity" {
  source = "../../modules/pod-identity"

  name_prefix          = local.name_prefix
  cluster_name         = module.eks.cluster_name
  namespace            = "ai-prod"
  service_account_name = "rag-api-sa"
  allowed_namespaces   = ["ai-prod"]
  allowed_model_arns   = var.allowed_model_arns
  rag_bucket_name      = "${local.name_prefix}-rag-docs-${data.aws_caller_identity.current.account_id}-${var.aws_region}"
}

# 4. Private Connectivity (Bedrock Interface Endpoint + Free S3 Gateway Endpoint)
module "privatelink" {
  source = "../../modules/privatelink"

  name_prefix             = local.name_prefix
  aws_region              = var.aws_region
  vpc_id                  = module.vpc.vpc_id
  vpc_cidr_block          = module.vpc.vpc_cidr_block
  private_subnet_ids      = module.vpc.private_subnet_ids
  private_route_table_ids = module.vpc.private_route_table_ids
  enable_bedrock_endpoint = true
  enable_s3_endpoint      = true
}

# 5. Container Registry (ECR with scan-on-push, immutable tags, and lifecycle cleanup)
module "ecr" {
  source = "../../modules/ecr"

  repository_name = "${local.name_prefix}-rag-api"
  force_delete    = true
}
