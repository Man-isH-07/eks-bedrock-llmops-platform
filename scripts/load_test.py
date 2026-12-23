"""Generate realistic /ingest and /query traffic to populate Prometheus, Tempo, and Loki."""

import argparse
import json
import urllib.request

DOCS = [
    {
        "filename": "eks-pod-identity.md",
        "content": (
            "EKS Pod Identity uses pods.eks.amazonaws.com with sts:AssumeRole and sts:TagSession. "
            "IAM ABAC enforces aws:PrincipalTag/eks-namespace = ai-prod so pods in default "
            "receive AccessDenied."
        ),
    },
    {
        "filename": "aws-privatelink.md",
        "content": (
            "AWS PrivateLink Interface VPC Endpoints resolve bedrock-runtime.<region>.amazonaws.com "
            "to private 10.0.x.x ENIs inside the VPC, keeping inference traffic off the public internet."
        ),
    },
    {
        "filename": "finops-teardown.md",
        "content": (
            "Always remove Kubernetes LoadBalancers and Ingresses before running terraform destroy "
            "to prevent orphaned ENIs or ALBs."
        ),
    },
]

QUESTIONS = [
    "How does EKS Pod Identity enforce namespace isolation?",
    "Why do we use PrivateLink for Bedrock?",
    "What must we delete before running terraform destroy?",
]


def post_json(url: str, payload: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()

    for doc in DOCS:
        res = post_json(f"{args.base_url}/ingest", doc)
        print(f"Ingested {res['filename']}: {res['chunks_indexed']} chunk(s)")

    total_cost = 0.0
    for r in range(1, args.rounds + 1):
        for q in QUESTIONS:
            res = post_json(
                f"{args.base_url}/query",
                {"question": q, "top_k": 2, "stream": False},
            )
            total_cost += res["estimated_cost_usd"]
            print(
                f"[round {r}] model={res['model']} ttft={res['ttft_seconds']}s "
                f"tokens={res['input_tokens']}+{res['output_tokens']} "
                f"cost=${res['estimated_cost_usd']:.5f}"
            )
    print(f"\nDone! Total estimated session cost: ${total_cost:.5f}")


if __name__ == "__main__":
    main()
