"""Stateful LangGraph Agentic RAG with tool calling, session memory, and Langfuse tracing."""

from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from src.config import Settings
from src.llm import LLMClient
from src.metrics import estimate_cost_usd, record_llm_usage
from src.telemetry import get_tracer
from src.vectorstore import VectorStore


@tool
def estimate_bedrock_cost(
    input_tokens: int,
    output_tokens: int,
    model: str = "anthropic.claude-3-5-sonnet-20240620-v1:0",
) -> str:
    """Estimate USD cost for a Bedrock or gateway LLM call given token counts."""
    cost = estimate_cost_usd(model, input_tokens, output_tokens)
    return f"Estimated cost for {model} ({input_tokens} in / {output_tokens} out): ${cost:.6f} USD"


@tool
def list_platform_guardrails() -> str:
    """Return active Zero-Trust and FinOps guardrails enforced by this EKS platform."""
    return (
        "Active Platform Guardrails: "
        "(1) EKS Pod Identity + ABAC (aws:PrincipalTag/eks-namespace=ai-prod); "
        "(2) Bedrock traffic routed via AWS PrivateLink VPC Endpoints; "
        "(3) Non-root readOnlyRootFilesystem containers + cross-namespace NetworkPolicies; "
        "(4) Alertmanager Slack alert when 1h LLM spend > $1.00 or TTFT p95 > 3.0s."
    )


class AgentState(TypedDict, total=False):
    question: str
    search_query: str
    session_id: str
    history: list[str]
    contexts: list[str]
    sources: list[dict[str, Any]]
    top_score: float
    retried: bool
    tool_used: str
    tool_output: str
    answer: str
    model: str
    input_tokens: int
    output_tokens: int
    ttft_seconds: float
    estimated_cost_usd: float
    steps: list[str]


@dataclass(frozen=True)
class AgentRunResult:
    answer: str
    sources: list[dict[str, Any]]
    steps: list[str]
    tool_used: str | None
    session_id: str
    model: str
    input_tokens: int
    output_tokens: int
    ttft_seconds: float
    estimated_cost_usd: float


class LangGraphRAGAgent:
    """Compiles and runs a stateful LangGraph RAG workflow per session_id."""

    def __init__(
        self,
        *,
        settings: Settings,
        vector_store: VectorStore,
        llm_client: LLMClient,
    ) -> None:
        self._settings = settings
        self._vector_store = vector_store
        self._llm_client = llm_client
        self._memory = MemorySaver()
        self._langfuse = self._init_langfuse(settings)
        self._graph = self._build_graph()

    @staticmethod
    def _init_langfuse(settings: Settings):
        if not (settings.langfuse_public_key and settings.langfuse_secret_key):
            return None
        try:
            from langfuse import Langfuse

            return Langfuse(
                public_key=settings.langfuse_public_key,
                secret_key=settings.langfuse_secret_key,
                host=settings.langfuse_host or "https://cloud.langfuse.com",
            )
        except Exception:
            return None

    def _build_graph(self):
        graph = StateGraph(AgentState)
        graph.add_node("retrieve", self._node_retrieve)
        graph.add_node("rewrite_query", self._node_rewrite_query)
        graph.add_node("use_tool", self._node_use_tool)
        graph.add_node("generate", self._node_generate)

        graph.add_edge(START, "retrieve")
        graph.add_conditional_edges(
            "retrieve",
            self._route_after_retrieve,
            {
                "use_tool": "use_tool",
                "rewrite_query": "rewrite_query",
                "generate": "generate",
            },
        )
        graph.add_edge("rewrite_query", "retrieve")
        graph.add_edge("use_tool", "generate")
        graph.add_edge("generate", END)

        return graph.compile(checkpointer=self._memory)

    def _node_retrieve(self, state: AgentState) -> dict[str, Any]:
        query = state.get("search_query") or state["question"]
        hits = self._vector_store.search(query, top_k=3)
        steps = list(state.get("steps") or [])
        steps.append("retrieve")
        return {
            "contexts": [h.text for h in hits],
            "sources": [
                {
                    "filename": h.filename,
                    "chunk_index": h.chunk_index,
                    "score": round(h.score, 4),
                }
                for h in hits
            ],
            "top_score": max((h.score for h in hits), default=0.0),
            "steps": steps,
        }

    @staticmethod
    def _route_after_retrieve(
        state: AgentState,
    ) -> Literal["use_tool", "rewrite_query", "generate"]:
        q_lower = state["question"].lower()
        if any(k in q_lower for k in ("cost", "price", "guardrail", "policy", "budget", "rule")):
            return "use_tool"
        if state.get("top_score", 0.0) < 0.15 and not state.get("retried", False):
            return "rewrite_query"
        return "generate"

    @staticmethod
    def _node_rewrite_query(state: AgentState) -> dict[str, Any]:
        steps = list(state.get("steps") or [])
        steps.append("rewrite_query")
        rewritten = f"{state['question']} EKS Pod Identity PrivateLink Qdrant Bedrock"
        return {"search_query": rewritten, "retried": True, "steps": steps}

    @staticmethod
    def _node_use_tool(state: AgentState) -> dict[str, Any]:
        steps = list(state.get("steps") or [])
        steps.append("use_tool")
        q_lower = state["question"].lower()

        if any(k in q_lower for k in ("cost", "price", "budget")):
            tool_name = "estimate_bedrock_cost"
            output = estimate_bedrock_cost.invoke({"input_tokens": 1000, "output_tokens": 300})
        else:
            tool_name = "list_platform_guardrails"
            output = list_platform_guardrails.invoke({})

        return {"tool_used": tool_name, "tool_output": output, "steps": steps}

    def _node_generate(self, state: AgentState) -> dict[str, Any]:
        steps = list(state.get("steps") or [])
        steps.append("generate")

        contexts = list(state.get("contexts") or [])
        if state.get("tool_output"):
            contexts.insert(0, f"[Tool: {state.get('tool_used')}] {state['tool_output']}")

        history = list(state.get("history") or [])
        recent_history = "\n".join(history[-4:])
        prompt_question = (
            f"Conversation history:\n{recent_history}\n\nCurrent question: {state['question']}"
            if recent_history
            else state["question"]
        )

        parts: list[str] = []
        in_tok = 0
        out_tok = 0
        ttft = 0.0
        model_id = ""

        for evt in self._llm_client.stream_answer(prompt_question, contexts):
            if evt.text_delta:
                parts.append(evt.text_delta)
            if evt.is_final:
                in_tok = evt.input_tokens
                out_tok = evt.output_tokens
                ttft = evt.ttft_seconds
                model_id = evt.model_id

        answer = "".join(parts)
        if state.get("tool_output") and state.get("tool_output") not in answer:
            answer = f"{answer}\n\n{state['tool_output']}"

        cost_usd = record_llm_usage(
            namespace=self._settings.pod_namespace,
            model=model_id,
            provider=self._settings.llm_provider,
            input_tokens=in_tok,
            output_tokens=out_tok,
            ttft_seconds=ttft,
        )

        updated_history = history + [
            f"User: {state['question']}",
            f"Assistant: {answer[:200]}",
        ]

        return {
            "answer": answer,
            "model": model_id,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "ttft_seconds": round(ttft, 4),
            "estimated_cost_usd": cost_usd,
            "history": updated_history[-8:],
            "steps": steps,
        }

    def run(self, *, question: str, session_id: str) -> AgentRunResult:
        """Execute one LangGraph turn under a persistent session_id thread."""
        tracer = get_tracer()
        with tracer.start_as_current_span("agent.langgraph.run") as span:
            final_state = self._graph.invoke(
                {
                    "question": question,
                    "search_query": question,
                    "session_id": session_id,
                    "retried": False,
                    "tool_used": "",
                    "tool_output": "",
                    "steps": [],
                },
                config={"configurable": {"thread_id": session_id}},
            )
            steps = final_state.get("steps", [])
            span.set_attribute("agent.session_id", session_id)
            span.set_attribute("agent.steps", ",".join(steps))
            if final_state.get("tool_used"):
                span.set_attribute("agent.tool_used", final_state["tool_used"])

        if self._langfuse is not None:
            try:
                trace = self._langfuse.trace(
                    name="langgraph-rag-agent",
                    session_id=session_id,
                    input={"question": question},
                    output={"answer": final_state["answer"], "steps": steps},
                    metadata={
                        "tool_used": final_state.get("tool_used") or None,
                        "cost_usd": final_state["estimated_cost_usd"],
                    },
                )
                trace.generation(
                    name="llm-response",
                    model=final_state["model"],
                    input=question,
                    output=final_state["answer"],
                    usage={
                        "input": final_state["input_tokens"],
                        "output": final_state["output_tokens"],
                    },
                )
                self._langfuse.flush()
            except Exception:
                pass

        return AgentRunResult(
            answer=final_state["answer"],
            sources=final_state.get("sources", []),
            steps=steps,
            tool_used=final_state.get("tool_used") or None,
            session_id=session_id,
            model=final_state["model"],
            input_tokens=final_state["input_tokens"],
            output_tokens=final_state["output_tokens"],
            ttft_seconds=final_state["ttft_seconds"],
            estimated_cost_usd=final_state["estimated_cost_usd"],
        )
