output "bedrock_endpoint_id" {
  description = "ID of the bedrock-runtime Interface VPC Endpoint."
  value       = var.enable_bedrock_endpoint ? aws_vpc_endpoint.bedrock_runtime[0].id : null
}

output "bedrock_endpoint_sg_id" {
  description = "Security Group ID attached to the bedrock-runtime PrivateLink ENIs."
  value       = var.enable_bedrock_endpoint ? aws_security_group.bedrock_endpoint[0].id : null
}

output "s3_endpoint_id" {
  description = "ID of the free S3 Gateway VPC Endpoint."
  value       = var.enable_s3_endpoint ? aws_vpc_endpoint.s3[0].id : null
}
