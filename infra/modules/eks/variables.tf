variable "cluster_name" {
  description = "Name of the Amazon EKS cluster."
  type        = string
}

variable "kubernetes_version" {
  description = "Kubernetes control plane version for EKS."
  type        = string
  default     = "1.32"
}

variable "vpc_id" {
  description = "VPC ID where EKS cluster and worker nodes are deployed."
  type        = string
}

variable "private_subnet_ids" {
  description = "Private subnet IDs for EKS control plane ENIs and worker nodes."
  type        = list(string)
}

variable "endpoint_public_access" {
  description = "Expose Kubernetes API endpoint publicly (restrict CIDRs in production)."
  type        = bool
  default     = true
}

variable "endpoint_public_access_cidrs" {
  description = "Allowed source CIDRs for the public EKS API endpoint (set to your IP/32 in real runs)."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "node_instance_types" {
  description = "EC2 instance types for the managed node group."
  type        = list(string)
  default     = ["t3.medium"]
}

variable "capacity_type" {
  description = "SPOT saves ~70% during dev/sandbox runs; use ON_DEMAND for critical prod workloads."
  type        = string
  default     = "SPOT"
}

variable "desired_size" {
  description = "Initial desired number of worker nodes."
  type        = number
  default     = 2
}

variable "min_size" {
  description = "Minimum number of worker nodes."
  type        = number
  default     = 1
}

variable "max_size" {
  description = "Maximum number of worker nodes."
  type        = number
  default     = 3
}

variable "enabled_cluster_log_types" {
  description = "Control plane logs sent to CloudWatch Logs."
  type        = list(string)
  default     = ["api", "audit", "authenticator"]
}
