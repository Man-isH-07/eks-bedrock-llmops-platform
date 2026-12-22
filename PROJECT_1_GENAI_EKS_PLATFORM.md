# Project 1: Zero-Trust GenAI & RAG Platform on EKS (LLMOps)

## 1. Problem Statement
Engineering teams want to deploy internal GenAI and RAG applications using Amazon Bedrock, but giving developers direct AWS access introduces credential leaks, overly broad IAM permissions, and unmonitored LLM token spend. This platform solves that by providing a secure, self-service Kubernetes runtime with identity-scoped model access, private network routing, and per-request token cost observability.

## 2. Architecture & Tech Stack
* **Cloud & Networking (Production IaC):** AWS (VPC, Public/Private Subnets, Single NAT Gateway, PrivateLink VPC Endpoints, EKS, S3, Amazon Bedrock)
* **Zero-Cost Local Runtime:** `kind` (Kubernetes in Docker) + Free-Tier AWS (S3, DynamoDB, IAM) + Ollama / Mocked Bedrock (or pay-per-token Bedrock API)
* **Infrastructure as Code:** Terraform (Modular structure with S3 + DynamoDB remote state, validated via `terraform validate`, `tflint`, `checkov`)
* **Identity & Security:** EKS Pod Identity (`eks-pod-identity-agent`), IAM ABAC Session Tags, AWS Secrets Manager, Kubernetes `NetworkPolicy`
* **Application & Data:** Python (FastAPI), LangChain / Bedrock SDK (`boto3`) with pluggable local Ollama/Mock mode, Qdrant (in-cluster via Helm)
* **GitOps & Delivery:** Helm, Argo CD, GitHub Actions (CI)
* **Observability:** OpenTelemetry, Grafana Alloy (telemetry collector), Prometheus (metrics), Grafana Tempo (traces), Grafana Loki (logs), Grafana, Alertmanager, Slack Webhooks, Langfuse (LLM prompt/agent tracing & evals)
* **AI Gateway & Agentic Layer (Phase 5):** LiteLLM Proxy (LLM Gateway with virtual keys, rate limits & fallbacks), LangGraph (stateful agentic RAG, tool calling, session memory)

## 3. Execution Mode: Zero-Cost Local-First + Production EKS IaC
To avoid paying ~$73/mo for an idle EKS control plane and ~$32/mo for a NAT Gateway, this project uses a **two-layer hybrid workflow**:
* **Layer 1 — Strict ₹0 Local & Free-Tier Stack (Default):** Run the full Kubernetes stack (FastAPI RAG, Qdrant, Argo CD, Grafana Alloy, Prometheus, Tempo, Loki, Grafana, Alertmanager) locally on `kind`, backed by Free-Tier AWS (S3 + DynamoDB + IAM) and a pluggable local/mock LLM provider (or minimal pay-per-token Bedrock calls).
* **Layer 2 — Production EKS Terraform IaC:** Author all production AWS modules (`vpc`, `eks`, `pod-identity`, `privatelink`), validate them with `terraform validate`, `tflint`, and `checkov`, and only run `terraform apply` inside a temporary AWS sandbox / credit window (followed immediately by `terraform destroy`).

## 4. Phase-Wise Execution Plan

### Phase 1: Modular Network & EKS Foundation
* Build reusable Terraform modules for a multi-AZ VPC (using 1 NAT Gateway in dev to save cost) and an Amazon EKS cluster.
* Enable the `eks-pod-identity-agent` managed add-on during cluster provisioning.
* Configure remote Terraform state in S3 with DynamoDB state locking (via an initial `infra/bootstrap/` stack).
* Validate all Terraform code statically (`terraform fmt`, `terraform validate`, `tflint`, `checkov`).

### Phase 2: Zero-Trust Workload Identity & Private Connectivity
* Create an IAM role trusting `pods.eks.amazonaws.com` (`sts:AssumeRole` and `sts:TagSession`) scoped strictly to specific Bedrock model ARNs (`bedrock:InvokeModel`, `bedrock:InvokeModelWithResponseStream`) and an S3 document bucket.
* Enforce Attribute-Based Access Control (ABAC) using session tags (`aws:PrincipalTag/eks-namespace`) so only authorized namespaces can invoke expensive models.
* Provision AWS PrivateLink Interface VPC Endpoints for `bedrock-runtime` so inference traffic stays inside the AWS backbone.

### Phase 3: RAG Application & GitOps Deployment (Tested on `kind`)
* Build a lightweight FastAPI service with `/ingest` (chunks PDFs into Qdrant) and `/query` (retrieves context and streams responses from Bedrock via `converse_stream` / `invoke_model_with_response_stream`, with a local Ollama/mock adapter for ₹0 `kind` testing).
* Package FastAPI (`charts/rag-api` in `ai-prod` namespace) and Qdrant (`charts/qdrant` in `vector-db` namespace) as separate Helm charts with independent lifecycles, resource requests/limits, liveness/readiness probes, PodDisruptionBudgets, and cross-namespace Kubernetes `NetworkPolicy` isolation.
* Deploy both declaratively via separate Argo CD Applications on `kind` (and EKS) with automated sync and self-healing enabled, backed by GitHub Actions CI (`terraform validate`, `helm lint`, `pytest`).
* *(EKS / Production Enhancement)* Integrate **Argo CD SSO with AWS IAM Identity Center (SAML/OIDC + MFA via Dex)** and map AWS groups to `argocd-rbac-cm` roles so engineers log into Argo CD with corporate AWS MFA instead of static admin passwords.

### Phase 4: LLMOps Observability & Cost Guardrails
* Instrument FastAPI with OpenTelemetry (OTLP traces) and custom Prometheus metrics: `llm_input_tokens_total`, `llm_output_tokens_total`, `llm_ttft_seconds`, and `llm_estimated_cost_usd`.
* Deploy the LGTM + Alloy observability stack (Grafana Alloy collecting OTLP traces, metrics, and pod logs → Tempo, Prometheus, and Loki in lightweight single-binary mode for `kind`).
* Build a Grafana dashboard visualizing latency percentiles, trace waterfalls, logs, token consumption by namespace, and daily spend.
* Configure Alertmanager to fire a Slack webhook alert when hourly token spend crosses a defined threshold.

### Phase 5: Agentic AI, LLM Gateway & Langfuse (Extended AI Layer)
* **LLM Gateway (LiteLLM Proxy):** Route model calls through a centralized gateway for unified OpenAI-compatible APIs, per-team virtual keys, rate limiting, model fallback, and gateway-level spend tracking (supports Bedrock, Ollama, and mock backends).
* **Agentic RAG & Tool Calling (LangGraph):** Add `/agent/query` implementing a stateful graph (`Plan → Retrieve → Grade Relevance → Rewrite/Tool Call → Grounded Answer`) with short-term session memory (`session_id`) and read-only platform tools.
* **AI-Native Observability (Langfuse):** Capture full prompt/completion traces, tool-call spans, agent state transitions, and prompt/eval scores in Langfuse alongside Grafana/Tempo infrastructure telemetry. *(Note: deployed as an optional/modular profile on `kind` to stay within laptop RAM limits.)*

## 5. Engineering Practices: Follow vs. Avoid

### Practices to Follow
* **Use EKS Pod Identity over IRSA:** Eliminates per-cluster OIDC provider boilerplate and allows clean cross-cluster IAM role reuse.
* **Enforce Least-Privilege IAM:** Restrict `bedrock:InvokeModel` to exact foundation model ARNs rather than `*`.
* **Run Non-Root Containers:** Set `runAsNonRoot: true` and `readOnlyRootFilesystem: true` in Kubernetes `SecurityContext`.
* **Tag All AWS Resources:** Apply `Project`, `Environment`, and `ManagedBy=Terraform` tags globally via provider `default_tags`.

### Practices to Avoid
* **Never** store AWS access keys, secret keys, or database passwords in Git, Dockerfiles, or plain Kubernetes ConfigMaps.
* **Never** use `AdministratorAccess` or `AmazonBedrockFullAccess` on workload IAM roles.
* **Never** leave the EKS cluster and NAT Gateway running idle overnight when not actively testing.

## 6. Definition of Done (Expected End Results)
This project is complete when all criteria below are verified:
1. **IaC & Security Validation (₹0):** All Terraform modules (`vpc`, `eks`, `pod-identity`, `privatelink`) pass `terraform fmt -check`, `terraform validate`, `tflint`, and `checkov`, and Free-Tier AWS resources (S3, DynamoDB, IAM ABAC policies) apply cleanly.
2. **Local `kind` GitOps & LLMOps Verification (₹0):** Argo CD syncs the FastAPI + Qdrant Helm chart on `kind` with `NetworkPolicy` and non-root `SecurityContext`; Grafana displays live token counts, Time-To-First-Token (TTFT), and estimated dollar cost metrics after running a test load script, and Alertmanager triggers on threshold breach.
3. **Live EKS Sandbox Verification (Optional / Sandbox Window):** When run in an AWS sandbox or short credit window:
   * `terraform apply` provisions the VPC, EKS cluster, Pod Identity associations, and PrivateLink endpoints cleanly.
   * A pod in `ai-prod` calls Bedrock without static credentials while a pod in `default` receives `AccessDenied`.
   * `bedrock-runtime` resolves to private VPC IP addresses.
   * `scripts/destroy.sh` + `terraform destroy` tears down all cloud resources with zero orphaned load balancers or ENIs.
4. **Agentic AI & Gateway Verification (Phase 5):** Requests routed through LiteLLM Proxy hit `/agent/query` (LangGraph with tools + session memory), with agent step traces and prompt/tool spans visible in Langfuse and Tempo.

## 7. How to Present on GitHub & Portfolio
* **Top of README:** Embed a crisp architecture diagram (drawn in Excalidraw/Eraser.io) highlighting the EKS Pod Identity token flow, PrivateLink boundary, and the `kind` local-first dev profile.
* **Trade-Offs Section:** Include a dedicated *"Architectural Decisions"* table explaining *Why EKS Pod Identity over IRSA*, *Why PrivateLink*, *How NAT costs were minimized*, and *Why a Hybrid `kind` + EKS IaC workflow was chosen for FinOps*.
* **Proof Artifacts (`/docs` folder):** Commit high-res screenshots of:
  * Grafana LLMOps Token & Cost Dashboard (from `kind` or EKS).
  * IAM policy simulation / `kubectl` output proving namespace isolation.
  * Argo CD green healthy application tree.
