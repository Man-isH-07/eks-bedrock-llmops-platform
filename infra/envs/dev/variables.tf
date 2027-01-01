variable "aws_region" {
  description = "AWS region (locked to ap-south-1 by account SCP)."
  type        = string
  default     = "ap-south-1"
}

variable "allowed_account_ids" {
  description = "Optional hard guardrail list of AWS Account IDs Terraform is permitted to modify."
  type        = list(string)
  default     = []
}

variable "project_name" {
  description = "Short project identifier used in resource names and tags."
  type        = string
  default     = "eks-bedrock-llmops"
}

variable "environment" {
  description = "Environment name."
  type        = string
  default     = "dev"
}

variable "vpc_cidr" {
  description = "CIDR block for the dev VPC."
  type        = string
  default     = "10.0.0.0/16"
}

variable "azs" {
  description = "Two Availability Zones in ap-south-1."
  type        = list(string)
  default     = ["ap-south-1a", "ap-south-1b"]
}

variable "public_subnet_cidrs" {
  description = "Public subnet CIDRs (one per AZ)."
  type        = list(string)
  default     = ["10.0.1.0/24", "10.0.2.0/24"]
}

variable "private_subnet_cidrs" {
  description = "Private subnet CIDRs (larger /20 blocks give 4,096 IPs each for EKS pods!)."
  type        = list(string)
  default     = ["10.0.16.0/20", "10.0.32.0/20"]
}

variable "single_nat_gateway" {
  description = "Keep true in dev to share 1 NAT Gateway across both AZs (saves 50%)."
  type        = bool
  default     = true
}

variable "allowed_model_arns" {
  description = "Exact Amazon Bedrock foundation model ARNs allowed for ai-prod pods."
  type        = list(string)
  default = [
    "arn:aws:bedrock:ap-south-1::foundation-model/amazon.nova-micro-v1:0",
    "arn:aws:bedrock:ap-south-1::foundation-model/anthropic.claude-3-5-haiku-20241022-v1:0",
    "arn:aws:bedrock:ap-south-1::foundation-model/anthropic.claude-3-5-sonnet-20240620-v1:0",
    "arn:aws:bedrock:ap-south-1::foundation-model/amazon.titan-embed-text-v2:0",
  ]
}
