variable "name_prefix" {
  description = "Prefix for VPC endpoint names and security group tags."
  type        = string
}

variable "aws_region" {
  description = "AWS region (used in service names like com.amazonaws.<region>.bedrock-runtime)."
  type        = string
}

variable "vpc_id" {
  description = "VPC ID where endpoints will be attached."
  type        = string
}

variable "vpc_cidr_block" {
  description = "VPC CIDR block allowed to reach the Bedrock PrivateLink endpoint on port 443."
  type        = string
}

variable "private_subnet_ids" {
  description = "Private subnet IDs where Interface Endpoint ENIs (private IPs) are placed."
  type        = list(string)
}

variable "private_route_table_ids" {
  description = "Private route table IDs where the free S3 Gateway Endpoint adds its route."
  type        = list(string)
}

variable "enable_bedrock_endpoint" {
  description = "Create paid Interface VPC Endpoint for bedrock-runtime (~$0.01/hr per AZ)."
  type        = bool
  default     = true
}

variable "enable_s3_endpoint" {
  description = "Create FREE Gateway VPC Endpoint for S3 (zero hourly cost, bypasses NAT)."
  type        = bool
  default     = true
}
