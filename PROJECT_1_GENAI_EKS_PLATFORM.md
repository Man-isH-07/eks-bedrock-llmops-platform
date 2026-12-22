# Project 1: Zero-Trust GenAI & RAG Platform on EKS (LLMOps)

## 1. Problem Statement
Engineering teams want to deploy internal GenAI and RAG applications using Amazon Bedrock, but giving developers direct AWS access introduces credential leaks, overly broad IAM permissions, and unmonitored LLM token spend. This platform solves that by providing a secure, self-service Kubernetes runtime with identity-scoped model access, private network routing, and per-request token cost observability.

## 2. Architecture & Tech Stack
* **Cloud & Networking:** AWS (VPC, Public/Private Subnets, Single NAT Gateway, PrivateLink VPC Endpoints, EKS, S3, Amazon Bedrock)
* **Infrastructure as Code:** Terraform (Modular structure with S3 + DynamoDB remote state)
* **Identity & Security:** EKS Pod Identity (`eks-pod-identity-agent`), IAM ABAC Session Tags, AWS Secrets Manager
* **Application & Data:** Python (FastAPI), LangChain / Bedrock SDK (`boto3`), Qdrant or PostgreSQL (`pgvector`)
* **GitOps & Delivery:** Helm, Argo CD
* **Observability:** OpenTelemetry, Prometheus, Grafana, Slack Webhooks

## 3. Phase-Wise Execution Plan

### Phase 1: Modular Network & EKS Foundation
* Build reusable Terraform modules for a multi-AZ VPC (using 1 NAT Gateway in dev to save cost) and an Amazon EKS cluster.
* Enable the `eks-pod-identity-agent` managed add-on during cluster provisioning.
* Configure remote Terraform state in S3 with DynamoDB state locking.

### Phase 2: Zero-Trust Workload Identity & Private Connectivity
* Create an IAM role trusting `https://amazonaws.com` scoped strictly to specific Bedrock model ARNs (`bedrock:InvokeModel`) and an S3 document bucket.
* Enforce Attribute-Based Access Control (ABAC) using session tags (`aws:PrincipalTag/eks-namespace`) so only authorized namespaces can invoke expensive models.
* Provision AWS PrivateLink Interface VPC Endpoints for `bedrock-runtime` so inference traffic stays inside the AWS backbone.

### Phase 3: RAG Application & GitOps Deployment
* Build a lightweight FastAPI service with `/ingest` (chunks PDFs into vector DB) and `/query` (retrieves context and calls Bedrock) endpoints.
* Package the FastAPI app and vector store into a clean Helm chart with resource requests/limits, liveness/readiness probes, and PodDisruptionBudgets.
* Deploy declaratively via Argo CD with automated sync and self-healing enabled.

### Phase 4: LLMOps Observability & Cost Guardrails
* Instrument FastAPI to expose custom Prometheus metrics: `llm_input_tokens_total`, `llm_output_tokens_total`, `llm_ttft_seconds`, and `llm_estimated_cost_usd`.
* Build a Grafana dashboard visualizing latency percentiles, token consumption by namespace, and daily spend.
* Configure Alertmanager to fire a Slack webhook alert when hourly token spend crosses a defined threshold.

## 4. Engineering Practices: Follow vs. Avoid

### Practices to Follow
* **Use EKS Pod Identity over IRSA:** Eliminates per-cluster OIDC provider boilerplate and allows clean cross-cluster IAM role reuse.
* **Enforce Least-Privilege IAM:** Restrict `bedrock:InvokeModel` to exact foundation model ARNs rather than `*`.
* **Run Non-Root Containers:** Set `runAsNonRoot: true` and `readOnlyRootFilesystem: true` in Kubernetes `SecurityContext`.
* **Tag All AWS Resources:** Apply `Project`, `Environment`, and `ManagedBy=Terraform` tags globally via provider `default_tags`.

### Practices to Avoid
* **Never** store AWS access keys, secret keys, or database passwords in Git, Dockerfiles, or plain Kubernetes ConfigMaps.
* **Never** use `AdministratorAccess` or `AmazonBedrockFullAccess` on workload IAM roles.
* **Never** leave the EKS cluster and NAT Gateway running idle overnight when not actively testing.

## 5. Definition of Done (Expected End Results)
This project is complete only when all criteria below are verified:
1. `terraform apply` provisions the entire VPC, EKS cluster, Pod Identity associations, and PrivateLink endpoints cleanly from scratch.
2. A pod in the `ai-prod` namespace successfully calls Bedrock without any static credentials mounted, while a pod in `default` namespace receives `AccessDenied`.
3. `aws bedrock-runtime` traffic resolves to private VPC IP addresses rather than public endpoints.
4. Grafana displays live token counts, Time-To-First-Token (TTFT), and dollar cost metrics after running a test load script.
5. `terraform destroy` tears down all cloud resources with zero orphaned load balancers or ENIs.

## 6. How to Present on GitHub & Portfolio
* **Top of README:** Embed a crisp architecture diagram (drawn in Excalidraw/Eraser.io) highlighting the EKS Pod Identity token flow and PrivateLink boundary.
* **Trade-Offs Section:** Include a dedicated *"Architectural Decisions"* table explaining *Why EKS Pod Identity over IRSA*, *Why PrivateLink*, and *How NAT costs were minimized*.
* **Proof Artifacts (`/docs` folder):** Commit high-res screenshots of:
  * Grafana LLMOps Token & Cost Dashboard.
  * `kubectl describe` / IAM policy simulation proving namespace isolation.
  * Argo CD green healthy application tree.
