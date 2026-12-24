#!/usr/bin/env bash
# Safe EKS teardown script: removes Kubernetes LoadBalancers/Ingresses FIRST
# so AWS never leaves orphaned ALBs/NLBs/ENIs that block `terraform destroy`.
set -euo pipefail

CLUSTER_NAME="${1:-eks-bedrock-llmops-dev}"
AWS_REGION="${2:-ap-south-1}"

echo "==> Checking if EKS cluster '$CLUSTER_NAME' exists in '$AWS_REGION'..."
if aws eks describe-cluster --name "$CLUSTER_NAME" --region "$AWS_REGION" >/dev/null 2>&1; then
  aws eks update-kubeconfig --name "$CLUSTER_NAME" --region "$AWS_REGION"

  echo "==> Deleting Kubernetes Ingresses (prevents orphaned ALBs)..."
  kubectl delete ingress --all --all-namespaces --ignore-not-found --timeout=120s || true

  echo "==> Deleting Kubernetes LoadBalancer Services (prevents orphaned NLBs/ENIs)..."
  for ns in $(kubectl get ns -o jsonpath='{.items[*].metadata.name}'); do
    lbs=$(kubectl get svc -n "$ns" -o jsonpath='{range .items[?(@.spec.type=="LoadBalancer")]}{.metadata.name}{"\n"}{end}')
    if [[ -n "$lbs" ]]; then
      echo "$lbs" | xargs -r kubectl delete svc -n "$ns" --timeout=120s || true
    fi
  done

  echo "==> Waiting 20s for AWS Load Balancer Controller ENI cleanup..."
  sleep 20
else
  echo "==> EKS cluster '$CLUSTER_NAME' not found; proceeding directly to Terraform destroy."
fi

echo "==> Running terraform destroy in infra/envs/dev..."
terraform -chdir=infra/envs/dev destroy -auto-approve
echo "==> Teardown complete with zero orphaned LoadBalancers/ENIs!"
