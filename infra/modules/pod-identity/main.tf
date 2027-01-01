# ---------------------------------------------------------------------------
# 1. S3 Bucket for RAG Documents (PDFs / knowledge base)
#    Encrypted, versioned, and completely private (zero public access).
# ---------------------------------------------------------------------------
resource "aws_s3_bucket" "rag_docs" {
  bucket = var.rag_bucket_name
}

resource "aws_s3_bucket_versioning" "rag_docs" {
  bucket = aws_s3_bucket.rag_docs.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "rag_docs" {
  bucket = aws_s3_bucket.rag_docs.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "rag_docs" {
  bucket = aws_s3_bucket.rag_docs.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# ---------------------------------------------------------------------------
# 2. Trust Policy for EKS Pod Identity
#    - Service principal: pods.eks.amazonaws.com (NOT an OIDC provider ARN!)
#    - sts:AssumeRole: lets EKS mint temporary creds for the pod
#    - sts:TagSession: CRITICAL — injects aws:PrincipalTag/kubernetes-namespace,
#      kubernetes-service-account, and eks-cluster-name into the pod's session!
# ---------------------------------------------------------------------------
data "aws_iam_policy_document" "pod_identity_trust" {
  statement {
    effect = "Allow"
    actions = [
      "sts:AssumeRole",
      "sts:TagSession",
    ]

    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "rag_workload" {
  name               = "${var.name_prefix}-rag-workload-role"
  assume_role_policy = data.aws_iam_policy_document.pod_identity_trust.json
}

# ---------------------------------------------------------------------------
# 3. Least-Privilege + ABAC Permissions Policy
#    Even if someone mistakenly associates this role with `default` namespace,
#    the aws:PrincipalTag/kubernetes-namespace condition blocks Bedrock & S3 access!
# ---------------------------------------------------------------------------
data "aws_iam_policy_document" "rag_workload_permissions" {
  # Exact Bedrock models only — includes response streaming for real TTFT metrics
  statement {
    sid    = "AllowScopedBedrockInference"
    effect = "Allow"
    actions = [
      "bedrock:InvokeModel",
      "bedrock:InvokeModelWithResponseStream",
    ]
    resources = var.allowed_model_arns

    condition {
      test     = "StringEquals"
      variable = "aws:PrincipalTag/kubernetes-namespace"
      values   = var.allowed_namespaces
    }
  }

  # Read/write RAG knowledge-base objects inside ONLY this bucket
  statement {
    sid    = "AllowScopedS3DocumentObjects"
    effect = "Allow"
    actions = [
      "s3:GetObject",
      "s3:PutObject",
    ]
    resources = ["${aws_s3_bucket.rag_docs.arn}/*"]

    condition {
      test     = "StringEquals"
      variable = "aws:PrincipalTag/kubernetes-namespace"
      values   = var.allowed_namespaces
    }
  }

  statement {
    sid       = "AllowScopedS3BucketList"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.rag_docs.arn]

    condition {
      test     = "StringEquals"
      variable = "aws:PrincipalTag/kubernetes-namespace"
      values   = var.allowed_namespaces
    }
  }
}

resource "aws_iam_policy" "rag_workload" {
  name        = "${var.name_prefix}-rag-workload-policy"
  description = "Least-privilege ABAC policy for RAG API pods (scoped Bedrock models + S3 docs)."
  policy      = data.aws_iam_policy_document.rag_workload_permissions.json
}

resource "aws_iam_role_policy_attachment" "rag_workload" {
  role       = aws_iam_role.rag_workload.name
  policy_arn = aws_iam_policy.rag_workload.arn
}

# ---------------------------------------------------------------------------
# 4. EKS Pod Identity Association
#    Binds (cluster + namespace + ServiceAccount) -> IAM role.
#    No Kubernetes annotation needed on the ServiceAccount (unlike IRSA)!
# ---------------------------------------------------------------------------
resource "aws_eks_pod_identity_association" "rag_api" {
  cluster_name    = var.cluster_name
  namespace       = var.namespace
  service_account = var.service_account_name
  role_arn        = aws_iam_role.rag_workload.arn
}
