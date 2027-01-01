output "vpc_id" {
  description = "VPC ID of the dev environment."
  value       = module.vpc.vpc_id
}

output "eks_cluster_name" {
  description = "EKS cluster name (use with aws eks update-kubeconfig)."
  value       = module.eks.cluster_name
}

output "eks_cluster_endpoint" {
  description = "Kubernetes API server endpoint."
  value       = module.eks.cluster_endpoint
}

output "rag_workload_role_arn" {
  description = "IAM role ARN bound to ai-prod/rag-api-sa via EKS Pod Identity."
  value       = module.pod_identity.rag_workload_role_arn
}

output "rag_docs_bucket_name" {
  description = "S3 bucket name for RAG knowledge-base PDFs."
  value       = module.pod_identity.rag_docs_bucket_name
}

output "bedrock_vpce_id" {
  description = "PrivateLink Interface Endpoint ID for bedrock-runtime."
  value       = module.privatelink.bedrock_endpoint_id
}

output "s3_vpce_id" {
  description = "Free Gateway Endpoint ID for S3."
  value       = module.privatelink.s3_endpoint_id
}

output "ecr_repository_url" {
  description = "Private ECR repository URL for rag-api."
  value       = module.ecr.repository_url
}
