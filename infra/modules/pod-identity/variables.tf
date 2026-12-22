variable "name_prefix" {
  description = "Prefix for IAM role, policy, and S3 RAG document bucket names."
  type        = string
}

variable "cluster_name" {
  description = "EKS cluster name where Pod Identity association will be created."
  type        = string
}

variable "namespace" {
  description = "Authorized Kubernetes namespace allowed to assume this role (e.g., ai-prod)."
  type        = string
  default     = "ai-prod"
}

variable "service_account_name" {
  description = "Kubernetes ServiceAccount bound to this IAM role via Pod Identity."
  type        = string
  default     = "rag-api-sa"
}

variable "allowed_namespaces" {
  description = "Namespaces permitted by IAM ABAC (aws:PrincipalTag/eks-namespace) to call Bedrock/S3."
  type        = list(string)
  default     = ["ai-prod"]
}

variable "allowed_model_arns" {
  description = "Exact Amazon Bedrock foundation model ARNs allowed (NEVER use '*')."
  type        = list(string)
}

variable "rag_bucket_name" {
  description = "Globally unique S3 bucket name for RAG knowledge-base documents."
  type        = string
}
