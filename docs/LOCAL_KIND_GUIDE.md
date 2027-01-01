# Local `kind` Setup & Verification Guide (₹0 Mode)

This guide walks through running the **entire** Zero-Trust GenAI & RAG Platform locally on `kind` (Kubernetes in Docker) with zero AWS hourly cost.

---

## 1. Prerequisites
Ensure the following tools are installed:
- `docker`, `kind`, `kubectl`, `helm`, `uv`, `python3`

---

## 2. Create the 3-Node `kind` Cluster & Namespaces
```bash
# 1. Create 1 control-plane + 2 worker nodes
kind create cluster --config scripts/kind-config.yaml
kubectl get nodes

# 2. Create isolated namespaces
kubectl create namespace ai-prod
kubectl create namespace vector-db
kubectl create namespace ai-gateway
kubectl create namespace monitoring
```

---

## 3. Build & Load `rag-api` Docker Image
```bash
# 1. Run unit tests & lint first
cd app && uv sync && uv run ruff check . && uv run pytest -v && cd ..

# 2. Build the multi-stage non-root image and load into kind
docker build -t eks-bedrock-rag-api:0.1.0 ./app
kind load docker-image eks-bedrock-rag-api:0.1.0 --name eks-bedrock-llmops
```

---

## 4. Create the LiteLLM Gateway Secrets
LiteLLM enforces a boot-time master key check. Create matching Secrets in `ai-gateway` and `ai-prod` (never commit keys to Git):

```bash
KEY="sk-$(openssl rand -hex 16)"

kubectl create secret generic litellm-secrets \
  -n ai-gateway \
  --from-literal=master-key="$KEY"

kubectl create secret generic rag-api-secrets \
  -n ai-prod \
  --from-literal=gateway-api-key="$KEY"
```

---

## 5. Install Argo CD & Deploy Apps via GitOps
```bash
# Install Argo CD
kubectl create namespace argocd --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -n argocd -f https://raw.githubusercontent.com/argoproj/argo-cd/stable/manifests/install.yaml
kubectl -n argocd rollout status deployment/argocd-server --timeout=5m

# Get initial admin password and open UI
kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath="{.data.password}" | base64 -d; echo
kubectl port-forward svc/argocd-server -n argocd 8088:443
```

Open **https://localhost:8088** (username: `admin`) and create 3 Argo CD Applications (with **Auto-Sync**, **Prune**, and **Self-Heal** enabled):
1. **`qdrant`** → Path: `charts/qdrant` | Namespace: `vector-db` | Values: `values-kind.yaml`
2. **`litellm`** → Path: `charts/litellm` | Namespace: `ai-gateway` | Values: `values-kind.yaml`
3. **`rag-api`** → Path: `charts/rag-api` | Namespace: `ai-prod` | Values: `values-kind.yaml`

Verify all pods are `Running`:
```bash
kubectl get pods -n vector-db
kubectl get pods -n ai-gateway
kubectl get pods -n ai-prod
```

---

## 6. Install Observability Stack (LGTM + Grafana Alloy)
```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo add grafana https://grafana.github.io/helm-charts
helm repo update

# 1. Prometheus + Grafana + Alertmanager
helm upgrade --install monitoring prometheus-community/kube-prometheus-stack \
  --namespace monitoring \
  -f observability/values/kube-prometheus-stack.yaml \
  --timeout 10m --wait

# 2. Tempo (traces), Loki (logs), and Alloy (OTLP + log collector)
helm upgrade --install tempo grafana/tempo \
  --namespace monitoring -f observability/values/tempo.yaml --timeout 5m --wait

helm upgrade --install loki grafana/loki \
  --namespace monitoring -f observability/values/loki.yaml --timeout 5m --wait

helm upgrade --install alloy grafana/alloy \
  --namespace monitoring -f observability/values/alloy.yaml --timeout 5m --wait

# 3. Apply ServiceMonitor, PrometheusRule alerts, and Grafana Dashboard
kubectl apply -f observability/alerts/rag-api-monitoring.yaml
kubectl apply -f observability/dashboards/llmops-dashboard-cm.yaml

kubectl get pods -n monitoring
```

---

## 7. Run & Verify End-to-End
1. **Open the RAG Chat & Upload UI:**
   ```bash
   kubectl port-forward -n ai-prod svc/rag-api 8001:8000
   ```
   Visit **http://localhost:8001**:
   - Drag & drop `.md`, `.txt`, or `.pdf` files and click **Upload & Index Files**.
   - Test **RAG Stream** (`/query` SSE) and **Agent (LangGraph)** (`/agent/query` — look for the `Graph: retrieve → ... → generate` badge).

2. **Generate Load for Metrics & Traces:**
   ```bash
   python3 scripts/load_test.py --base-url http://localhost:8001 --rounds 5
   ```

3. **Open Grafana (`admin` / `admin`):**
   ```bash
   kubectl port-forward -n monitoring svc/monitoring-grafana 3000:80
   ```
   Visit **http://localhost:3000**:
   - **Dashboards → GenAI & RAG Platform — LLMOps Observability**: verify token rates, TTFT percentiles, hourly USD spend, and live Loki logs.
   - **Explore → Tempo → Search (`service.name = rag-api`)**: inspect `rag.retrieve` and `llm.stream` / `agent.langgraph.run` trace waterfalls.

---

## 8. Local Cleanup
```bash
pkill -f "kubectl port-forward" || true
kind delete cluster --name eks-bedrock-llmops
docker system prune -a --volumes -f
```
