variable "name_prefix" {
  description = "Prefix applied to VPC resource Name tags (e.g., eks-bedrock-llmops-dev)."
  type        = string
}

variable "vpc_cidr" {
  description = "CIDR block for the VPC (e.g., 10.0.0.0/16 gives 65,536 private IPs)."
  type        = string
  default     = "10.0.0.0/16"
}

variable "azs" {
  description = "Availability Zones to spread subnets across for high availability."
  type        = list(string)
}

variable "public_subnet_cidrs" {
  description = "CIDR blocks for public subnets (one per AZ, for ALB/IGW/NAT Gateway)."
  type        = list(string)
}

variable "private_subnet_cidrs" {
  description = "CIDR blocks for private subnets (one per AZ, for EKS worker nodes & PrivateLink ENIs)."
  type        = list(string)
}

variable "cluster_name" {
  description = "EKS cluster name used in subnet discovery tags for AWS Load Balancer Controller."
  type        = string
}

variable "enable_nat_gateway" {
  description = "Whether to provision NAT Gateway(s) so private subnets can pull images/updates outbound."
  type        = bool
  default     = true
}

variable "single_nat_gateway" {
  description = "Use 1 shared NAT Gateway across all AZs (dev cost-saver) instead of 1 per AZ (prod HA)."
  type        = bool
  default     = true
}
