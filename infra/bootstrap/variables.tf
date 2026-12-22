variable "aws_region" {
  description = "AWS region where the Terraform remote state S3 bucket and DynamoDB lock table live."
  type        = string
  default     = "ap-south-1"
}

variable "project_name" {
  description = "Short project identifier used in resource names and tags."
  type        = string
  default     = "eks-bedrock-llmops"
}

variable "environment" {
  description = "Environment tag for the bootstrap stack (shared across environments)."
  type        = string
  default     = "shared"
}
