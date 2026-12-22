output "rag_workload_role_arn" {
  description = "IAM role ARN assumed by authorized RAG API pods via EKS Pod Identity."
  value       = aws_iam_role.rag_workload.arn
}

output "rag_workload_policy_arn" {
  description = "IAM policy ARN enforcing least-privilege Bedrock + S3 access with ABAC."
  value       = aws_iam_policy.rag_workload.arn
}

output "rag_docs_bucket_name" {
  description = "S3 bucket name storing RAG knowledge-base documents."
  value       = aws_s3_bucket.rag_docs.bucket
}

output "rag_docs_bucket_arn" {
  description = "S3 bucket ARN storing RAG knowledge-base documents."
  value       = aws_s3_bucket.rag_docs.arn
}

output "pod_identity_association_id" {
  description = "ID of the EKS Pod Identity association."
  value       = aws_eks_pod_identity_association.rag_api.association_id
}
