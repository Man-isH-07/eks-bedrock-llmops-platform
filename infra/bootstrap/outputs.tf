output "state_bucket_name" {
  description = "S3 bucket name for Terraform remote state backend."
  value       = aws_s3_bucket.tf_state.bucket
}

output "state_bucket_arn" {
  description = "ARN of the Terraform remote state S3 bucket."
  value       = aws_s3_bucket.tf_state.arn
}

output "lock_table_name" {
  description = "DynamoDB table name for Terraform state locking."
  value       = aws_dynamodb_table.tf_lock.name
}

output "aws_region" {
  description = "AWS region hosting the remote state backend."
  value       = var.aws_region
}
