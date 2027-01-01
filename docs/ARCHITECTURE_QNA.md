# Architecture & Engineering Q&A — Zero-Trust GenAI & RAG Platform on EKS

Technical deep-dive covering design choices, security boundaries, failure modes, and production trade-offs across the platform.

---

## 1. EKS Pod Identity & IAM ABAC

### Q1: Why choose EKS Pod Identity over IRSA?
**Design Rationale:**
- **IRSA (IAM Roles for Service Accounts)** requires creating an OIDC identity provider per EKS cluster, embedding cluster-specific OIDC URLs inside IAM trust policies, and annotating every Kubernetes `ServiceAccount`.
- **EKS Pod Identity** uses a single AWS service principal (`pods.eks.amazonaws.com`) with `sts:AssumeRole` and `sts:TagSession`. There is zero OIDC boilerplate, no `ServiceAccount` annotation needed, and the same IAM role can be reused cleanly across clusters.

**Follow-up:** *If an engineer accidentally binds `rag-workload-role` to a pod in the `default` namespace, can that pod call Bedrock?*
- **Answer:** No—because of **ABAC (Attribute-Based Access Control)**. `sts:TagSession` stamps session tags onto the temporary STS credentials, and our IAM permissions policy ([`infra/modules/pod-identity/main.tf`](./../infra/modules/pod-identity/main.tf)) enforces `aws:PrincipalTag/kubernetes-namespace == ["ai-prod"]`. Even if associated with `default`, IAM returns `AccessDenied`.
- **Production Note:** *During live EKS verification, S3 and Bedrock initially returned `AccessDenied` even from `ai-prod` because the policy referenced `aws:PrincipalTag/eks-namespace`. Testing live confirmed that `pods.eks.amazonaws.com` injects `kubernetes-namespace`, not `eks-namespace`.*

### Q2: How is a compromised pod in `default` prevented from inheriting the EC2 worker node's IAM role?
**Design Rationale:**
1. The EC2 node role ([`infra/modules/eks/iam.tf`](./../infra/modules/eks/iam.tf)) only has `AmazonEKSWorkerNodePolicy`, `AmazonEKS_CNI_Policy`, and `AmazonEC2ContainerRegistryReadOnly`—**zero** Bedrock or S3 permissions.
2. EKS Managed Node Groups enforce IMDSv2 with hop limit = 1, blocking pods from reaching the node's metadata credentials. When we tested `aws s3 ls` from `default` on EKS, it failed immediately with `Unable to locate credentials`.

---

## 2. VPC Networking, PrivateLink & FinOps

### Q3: How does AWS PrivateLink work for Bedrock without changing Python SDK code?
**Design Rationale:**
- We created an **Interface VPC Endpoint** (`com.amazonaws.ap-south-1.bedrock-runtime`) in [`infra/modules/privatelink/main.tf`](./../infra/modules/privatelink/main.tf) with `private_dns_enabled = true` (and `enable_dns_support` + `enable_dns_hostnames` on the VPC).
- AWS drops private ENIs (`10.0.16.x`, `10.0.32.x`) into our private subnets and overrides VPC DNS so `bedrock-runtime.ap-south-1.amazonaws.com` resolves directly to `10.0.x.x`—keeping inference traffic off the public internet and avoiding NAT data-processing fees.
- For S3, we attached a **free Gateway VPC Endpoint** directly to the private route tables (no ENI, no Security Group, ₹0 hourly cost).

**Follow-up:** *Why use a single NAT Gateway in `dev` instead of one per AZ, and what is the trade-off?*
- **Answer:** A NAT Gateway costs ~\$0.045/hr each, so `single_nat_gateway = true` cuts dev NAT costs by 50%. The trade-off is a single-AZ failure domain and tiny cross-AZ data transfer fees—which is why our VPC module still creates **one route table per private subnet**, so flipping `single_nat_gateway = false` in `prod` gives full per-AZ HA with zero refactoring.

---

## 3. Terraform Architecture & Safe Teardown

### Q4: Why is `infra/bootstrap/` separate from `infra/envs/dev/`, and why is `backend.tf` hardcoded?
**Design Rationale:**
- **Chicken-and-egg problem:** The S3 state bucket and DynamoDB lock table must exist *before* `envs/dev` can store remote state in them, so `bootstrap` runs once with local state (protected by `prevent_destroy = true`).
- **Hardcoded `backend.tf`:** Terraform runs `terraform init` *before* evaluating `variables.tf` or `tfvars`, so `var.*` and `local.*` are illegal inside `backend "s3" {}`.

**Follow-up:** *What happens if `terraform destroy` runs on EKS while Kubernetes `LoadBalancer` Services or `Ingress` objects still exist?*
- **Answer:** `terraform destroy` hangs or fails deleting the VPC/subnets because AWS Load Balancers and their ENIs are owned by Kubernetes, not Terraform. That's why [`scripts/destroy.sh`](./../scripts/destroy.sh) deletes all `Ingress` and `LoadBalancer` Services first, waits for AWS ENI cleanup, and only then runs `terraform destroy`.

---

## 4. Kubernetes Hardening, Helm & GitOps

### Q5: How does `NetworkPolicy` isolate Qdrant and LiteLLM across namespaces?
**Design Rationale:**
- `rag-api` runs in `ai-prod`, `qdrant` in `vector-db`, and `litellm` in `ai-gateway`.
- Both `qdrant` and `litellm` deny all ingress except traffic matching **both** `namespaceSelector: ai-prod` **and** `podSelector: app.kubernetes.io/component=rag-api` on their exact ports (`6333` / `4000`).

**Follow-up:** *In Kubernetes `NetworkPolicy` YAML, what happens if a `-` dash is placed in front of `podSelector` under `from:`?*
- **Answer:** Putting a `-` in front of both `namespaceSelector` and `podSelector` turns `AND` into **`OR`**—allowing *every* pod in `ai-prod` AND *every* pod matching the label in *any* namespace. Keeping them under a single `-` enforces strict **AND**.

**Follow-up:** *Why did `loki` and `rag-api` need special volume mounts when `readOnlyRootFilesystem: true` is enabled?*
- **Answer:** With a read-only root filesystem, containers cannot write temp files or `.pyc` caches. In `rag-api`, we compile bytecode at Docker build time (`UV_COMPILE_BYTECODE=1`, `PYTHONDONTWRITEBYTECODE=1`) and mount an `emptyDir` at `/tmp`. In `loki`, `SingleBinary` crashed on `mkdir /var/loki: read-only file system` until we enabled a writable PVC.

---

## 5. AI Gateway (LiteLLM) vs. ALB / AWS API Gateway

### Q6: Why add LiteLLM as an AI Gateway alongside an AWS Load Balancer?
**Design Rationale:**
- ALB/API Gateway only understands HTTP (`requests/sec`, bytes, status codes)—it doesn't understand **tokens, prompts, or models**.
- **LiteLLM Proxy** sits inside the cluster (`ai-gateway` namespace) to provide:
  1. **Unified OpenAI-compatible API** across Bedrock, Ollama, and mock models without changing app code.
  2. **Automatic model fallbacks & retries** (e.g., `Nova Micro` → `Claude Haiku` on `429 ThrottlingException`).
  3. **Token/USD rate limiting and virtual keys** per team.

**Follow-up:** *What happens if `svc/rag-api` is patched from `ClusterIP` to `LoadBalancer` manually while Argo CD Auto-Sync + Self-Heal is enabled?*
- **Answer:** Argo CD detects drift from Git (`values.yaml` has `ClusterIP`) and **Self-Heal** reverts it back to `ClusterIP`, deleting the ELB. In GitOps, `type: LoadBalancer` or an `Ingress` should be declared in Git.

---

## 6. FastAPI, LangGraph & Streaming Internals

### Q7: Why separate `/healthz` and `/readyz`, and why are `/query` and `/ingest` `def` instead of `async def`?
**Design Rationale:**
- **`/healthz` (Liveness)** never checks Qdrant—if Qdrant restarts briefly, Kubernetes should stop routing traffic (`/readyz` returns `503`), **not** kill-loop healthy `rag-api` pods.
- **`def` vs `async def`:** `boto3` and `qdrant_client` are synchronous blocking libraries. In FastAPI, `def` routes automatically run in an AnyIO worker threadpool so they don't block the async event loop.

**Follow-up:** *What issue occurs when wrapping a streaming SSE generator with OpenTelemetry `start_as_current_span`, and how is it fixed?*
- **Answer:** Using `with tracer.start_as_current_span("llm.stream"):` inside a sync `yield` generator caused `ValueError: Token was created in a different Context` in Loki logs because AnyIO iterated the generator across worker threads. Switching to `span = tracer.start_span(...)` with `try ... finally: span.end()` ([`app/src/main.py`](./../app/src/main.py)) fixed it cleanly.

### Q8: How does the LangGraph agent differ from standard RAG?
**Design Rationale:**
- Standard `/query` always executes `retrieve → generate` even when context is weak or a calculation is needed.
- `LangGraphRAGAgent` ([`app/src/agent.py`](./../app/src/agent.py)) runs a `StateGraph` with `MemorySaver` (`thread_id = session_id`):
  1. `retrieve` searches Qdrant.
  2. `_route_after_retrieve` checks whether to call a `@tool` (`estimate_bedrock_cost`, `list_platform_guardrails`), `rewrite_query` + retry once (when score `< 0.15`), or go directly to `generate`.

---

## 7. LLMOps Observability (Alloy, Prometheus, Tempo, Loki)

### Q9: Why use Grafana Alloy instead of Promtail + a separate OTel Collector, and how is TTFT measured?
**Design Rationale:**
- **Grafana Alloy** supersedes legacy Promtail and unifies OTLP trace collection (`:4317` → Tempo) and Kubernetes pod log discovery (→ Loki) in one lightweight agent.
- **TTFT (`llm_ttft_seconds`):** Recorded as a Prometheus **`Histogram`** (not a Gauge) using `time.perf_counter()` locked on the **first non-empty streamed token**, allowing Grafana to compute `p50` / `p95` / `p99` percentiles via `histogram_quantile(...)`.
- **Cardinality guard:** Labels are strictly bounded (`namespace`, `model`, `provider`)—never `user_id` or `prompt_text`, which would blow up Prometheus memory.
