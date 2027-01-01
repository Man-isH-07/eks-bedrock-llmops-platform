# Zero-Trust GenAI & RAG Platform on EKS (LLMOps)

A production-grade **Zero-Trust GenAI, Agentic RAG, and LLMOps Platform** built with **Terraform (AWS EKS + Pod Identity + PrivateLink)**, **FastAPI + LangGraph**, **LiteLLM AI Gateway**, **Qdrant**, **Argo CD GitOps**, and the **Grafana LGTM + Alloy** observability stack.

Designed with a **Hybrid FinOps Architecture**: full production AWS EKS Terraform IaC (statically validated with `terraform validate` & Checkov) paired with a **strict ₹0 local `kind` runtime** for day-to-day development, GitOps testing, and observability verification.

---

## Architecture

![Zero-Trust GenAI & RAG Platform Architecture](./images/architecture/eks-bedrock-llmops-architecture.png)

```mermaid
flowchart LR
  User["User / UI (Gemini-style Chat)"] -->|"POST /query or /agent/query"| RagAPI["rag-api (ai-prod ns)\nFastAPI + LangGraph + OTel"]

  subgraph K8s["Kubernetes Cluster (EKS / local kind)"]
    RagAPI -->|"NetworkPolicy :6333"| Qdrant["Qdrant Vector DB\n(vector-db ns)"]
    RagAPI -->|"NetworkPolicy :4000"| Gateway["LiteLLM AI Gateway\n(ai-gateway ns)"]
    RagAPI -->|"OTLP :4317 + Logs"| Alloy["Grafana Alloy\n(monitoring ns)"]
    Alloy --> Tempo["Tempo (Traces)"]
    Alloy --> Loki["Loki (Logs)"]
    Prom["Prometheus + Alertmanager"] -->|"/metrics"| RagAPI
    Grafana["Grafana LLMOps Dashboard"] --> Prom
    Grafana --> Tempo
    Grafana --> Loki
  end

  subgraph AWS["AWS Private Backbone (EKS Production)"]
    PodID["EKS Pod Identity\n(pods.eks.amazonaws.com + ABAC kubernetes-namespace)"] -.->|"Short-lived creds"| RagAPI
    PodID -.->|"Short-lived creds"| Gateway
    Gateway -->|"PrivateLink VPC Endpoint\n(10.0.x.x ENI)"| Bedrock["Amazon Bedrock\n(Claude 3.5 Sonnet / Nova)"]
    RagAPI -->|"Free S3 Gateway Endpoint"| S3["S3 RAG Docs Bucket"]
  end
```

### Zero-Trust Identity & PrivateLink Request Flow
```mermaid
sequenceDiagram
  autonumber
  participant Pod as Pod (ai-prod / rag-api-sa)
  participant DefPod as Pod (default ns)
  participant Agent as eks-pod-identity-agent
  participant STS as AWS STS (Pod Identity)
  participant IAM as IAM ABAC Policy Check
  participant VPCE as PrivateLink ENI (10.0.x.x)
  participant AWS as Bedrock / S3

  Pod->>Agent: Request AWS credentials
  Agent->>STS: sts:AssumeRole + sts:TagSession (kubernetes-namespace=ai-prod)
  STS-->>Pod: Short-lived temp creds + session tags
  Pod->>VPCE: HTTPS :443 bedrock-runtime (resolves to 10.0.x.x)
  VPCE->>IAM: Evaluate aws:PrincipalTag/kubernetes-namespace == ai-prod
  IAM-->>AWS: Allowed -> InvokeModel / S3 ListBucket
  DefPod->>AWS: Attempt S3/Bedrock call
  IAM-->>DefPod: Denied (NoCredentials / AccessDenied)
```

---

## Architectural Decisions & Trade-Offs

| Decision | Why This Choice | Alternative Rejected & Why |
| :--- | :--- | :--- |
| **EKS Pod Identity over IRSA** | Uses `pods.eks.amazonaws.com` with `sts:AssumeRole` + `sts:TagSession` (`aws:PrincipalTag/kubernetes-namespace`) — zero per-cluster OIDC boilerplate and clean cross-cluster role reuse. | **IRSA:** Requires an OIDC provider per cluster, complex trust string conditions, and ServiceAccount annotations. |
| **AWS PrivateLink + S3 Gateway Endpoint** | Resolves `bedrock-runtime` to private `10.0.x.x` ENIs (`private_dns_enabled = true`) so prompts/responses stay off the public internet; S3 Gateway Endpoint is ₹0 and bypasses NAT. | **Public AWS Endpoints via NAT GW:** Exposes inference path to internet egress and incurs per-GB NAT data-processing fees. |
| **Single NAT Gateway in `dev`** | `single_nat_gateway = true` cuts dev NAT hourly cost by 50%, while keeping separate per-AZ route tables so switching to HA per-AZ NAT in `prod` is a 1-line variable change. | **Per-AZ NAT in `dev`:** Doubles idle NAT hourly cost during non-production testing. |
| **LiteLLM AI Gateway vs. ALB/API GW** | Understands LLM semantics: token/USD budgets, unified OpenAI-compatible API, model fallbacks (`Claude` → `Nova`), and virtual keys. | **ALB / AWS API Gateway:** Only understands HTTP requests/bytes — cannot rate-limit by tokens or fail over models. |
| **Hybrid `kind` + EKS IaC Workflow** | Runs the full K8s, Argo CD, Qdrant, LiteLLM, and LGTM+Alloy stack locally on `kind` for ₹0, reserving live `terraform apply` for short verified sandbox windows. | **24/7 Idle EKS + NAT:** Costs ~$105+/month even when idle. |
| **Separate Helm Charts & Namespaces** | `rag-api` (`ai-prod`), `qdrant` (`vector-db`), and `litellm` (`ai-gateway`) deploy independently with strict cross-namespace `NetworkPolicy` isolation. | **Monolithic Single Chart:** Ties stateless API deploys to stateful vector DB restarts and weakens blast-radius isolation. |

---

## Repository Structure

```text
├── infra/
│   ├── bootstrap/                 # S3 remote state bucket + DynamoDB lock table (Free Tier)
│   ├── modules/
│   │   ├── vpc/                   # Multi-AZ VPC, public/private subnets, IGW, NAT toggle, route tables
│   │   ├── eks/                   # EKS 1.32, AL2023 Spot nodes, Pod Identity & EBS CSI Driver add-ons
│   │   ├── pod-identity/          # Least-privilege Bedrock/S3 IAM + ABAC (aws:PrincipalTag/kubernetes-namespace)
│   │   ├── privatelink/           # Bedrock Interface Endpoint (443 from VPC) + free S3 Gateway Endpoint
│   │   └── ecr/                   # Private ECR repo (immutable tags, scan-on-push, lifecycle cleanup)
│   └── envs/dev/                  # Root environment wiring all modules to S3+DynamoDB backend
├── app/
│   ├── pyproject.toml             # Managed with uv (FastAPI, boto3, qdrant-client, LangGraph, Langfuse, OTel)
│   ├── Dockerfile                 # Multi-stage uv build, non-root UID 10001, readOnlyRootFilesystem-ready
│   ├── src/
│   │   ├── main.py                # /ingest, /ingest/files (.md/.txt/.pdf), /query (SSE), /agent/query, /metrics
│   │   ├── agent.py               # LangGraph StateGraph (retrieve -> router -> tools/rewrite -> generate)
│   │   ├── llm.py                 # Pluggable Mock, Amazon Bedrock (ConverseStream), and LiteLLM Gateway clients
│   │   ├── vectorstore.py         # Overlapping chunker + Qdrant upsert/cosine search
│   │   ├── metrics.py             # Prometheus Counters & TTFT Histogram + USD cost estimator
│   │   ├── telemetry.py           # OpenTelemetry OTLP gRPC exporter -> Grafana Alloy / Tempo
│   │   └── static/index.html      # Gemini-style Chat, Multi-File Upload & LLMOps UI
│   └── tests/test_api.py          # Offline pytest suite (mocked Qdrant/LLM)
├── charts/
│   ├── rag-api/                   # FastAPI chart (ai-prod ns, non-root, PDB, NetworkPolicy)
│   ├── qdrant/                    # Qdrant StatefulSet chart (vector-db ns, cross-ns NetworkPolicy)
│   └── litellm/                   # LiteLLM AI Gateway chart (ai-gateway ns, bundled cost map, Secret key)
├── observability/
│   ├── values/                    # Lightweight kind values for kube-prometheus-stack, Tempo, Loki, Alloy
│   ├── alerts/                    # ServiceMonitor + PrometheusRule (1h spend > $1, TTFT p95 > 3s)
│   └── dashboards/                # Auto-loaded Grafana LLMOps Dashboard ConfigMap
├── scripts/
│   ├── kind-config.yaml           # 3-node local kind cluster (1 control-plane + 2 workers)
│   ├── load_test.py               # Traffic generator for Prometheus, Tempo, and Loki
│   └── destroy.sh                 # Safe EKS teardown (deletes Ingresses/LBs before terraform destroy)
├── docs/
│   ├── LOCAL_KIND_GUIDE.md        # Step-by-step ₹0 local kind setup & verification guide
│   └── ARGOCD_AWS_SSO.md          # Enterprise AWS IAM Identity Center (SAML + MFA) guide for Argo CD
├── images/
│   ├── kind/                      # Local kind screenshots (Argo CD, Grafana, RAG UI)
│   └── eks/                       # 21 live AWS EKS verification screenshots
└── .github/workflows/ci.yml       # CI: ruff + pytest, helm lint, terraform fmt/validate + Checkov
```

---

## Quickstart (₹0 Local `kind` Stack)

1. **Run Python tests & lint (`uv`):**
   ```bash
   cd app && uv sync && uv run ruff check . && uv run pytest -v
   ```
2. **Validate Terraform & Helm statically:**
   ```bash
   terraform fmt -check -recursive infra/
   terraform -chdir=infra/envs/dev init -backend=false && terraform -chdir=infra/envs/dev validate
   helm lint charts/rag-api -f charts/rag-api/values-kind.yaml
   helm lint charts/qdrant -f charts/qdrant/values-kind.yaml
   helm lint charts/litellm -f charts/litellm/values-kind.yaml
   ```
3. **Spin up `kind`, load image, and deploy via Argo CD + Observability:**
   See [COMMANDS.txt](./COMMANDS.txt) for the full copy-paste command reference (cluster setup, Argo CD, Prometheus/Grafana/Tempo/Loki/Alloy, port-forwards, and `scripts/destroy.sh`).

---

## Real-World Debugging Notes (Verified on Live AWS EKS)
* **EKS Pod Identity ABAC Tag Key (`kubernetes-namespace` vs. `eks-namespace`):** `pods.eks.amazonaws.com` injects `aws:PrincipalTag/kubernetes-namespace` during `sts:TagSession`. Testing live on EKS caught this immediately when S3/Bedrock returned `AccessDenied` under `eks-namespace`; updating the IAM condition to `kubernetes-namespace` resolved it.
* **EKS `AL2_x86_64` AMI Retirement:** Creating a managed node group without `ami_type` failed on EKS `1.31` (`Requested AMI ... is not supported`). Upgrading to **EKS `1.32`** with `ami_type = "AL2023_x86_64_STANDARD"` resolved node provisioning.
* **Encrypted EBS `gp3` for Stateful Qdrant:** EKS requires the `aws-ebs-csi-driver` add-on (wired via EKS Pod Identity for `kube-system/ebs-csi-controller-sa`) plus a `gp3` `StorageClass` before `StatefulSet` PVCs can bind.

---

## Visual Proof (`images/eks/` & `images/kind/`)

| VPC Resource Map (Public/Private Subnets + NAT + IGW) | Argo CD GitOps on Live EKS (All 3 Apps Healthy) |
| :---: | :---: |
| ![VPC Resource Map](./images/eks/05-vpc-resource-map.png) | ![Argo CD on EKS](./images/eks/18-argocd-eks-all-apps-healthy.png) |

| Live RAG + LangGraph UI on EKS ELB | Grafana LLMOps Dashboard (Tokens, TTFT, Cost & Loki) |
| :---: | :---: |
| ![RAG UI on EKS](./images/eks/20-rag-ui-eks-elb-live-chat.png) | ![Grafana LLMOps](./images/eks/21-grafana-llmops-dashboard.png) |

* [Local `kind` Setup & Verification Guide (₹0 Mode)](./docs/LOCAL_KIND_GUIDE.md)
* [Argo CD AWS IAM Identity Center SSO Guide](./docs/ARGOCD_AWS_SSO.md)
* [Architecture & Engineering Q&A](./docs/ARCHITECTURE_QNA.md)
* Full 21-screenshot AWS EKS verification gallery in [`images/eks/`](./images/eks/) and local `kind` captures in [`images/kind/`](./images/kind/).
