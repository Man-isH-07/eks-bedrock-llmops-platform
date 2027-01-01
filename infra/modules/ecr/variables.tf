variable "repository_name" {
  description = "Name of the Amazon ECR repository."
  type        = string
}

variable "force_delete" {
  description = "Allow terraform destroy to delete the repository even when images exist (true for dev)."
  type        = bool
  default     = true
}

variable "max_image_count" {
  description = "Number of tagged images to retain before lifecycle policy expires older ones."
  type        = number
  default     = 5
}
