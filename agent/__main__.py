"""Work claims from the command line.

`uv run -m agent CLM-1001` works one claim and prints the agent's reply.
`uv run -m agent` works every waiting claim in queue order.
"""

import sys
import uuid
from collections import Counter

import httpx
from langgraph.errors import GraphRecursionError
from openai import OpenAIError

from agent import api
from agent.main import run


def waiting() -> list[str]:
    """Return the ids of the waiting claims, in queue order."""
    response = api.get("/api/claims")
    response.raise_for_status()
    return [c["claim_id"] for c in response.json() if c["status"] == "waiting"]


def outcome(claim_id: str) -> tuple[str, str]:
    """Return a claim's decision and a line about it, such as `approve  $420.00`."""
    response = api.get(f"/api/claims/{claim_id}")
    response.raise_for_status()
    claim = response.json()
    decision = claim["decision"]
    if decision is None:
        return "no decision", "no decision"
    line = f"{decision['decision']}  ${decision['payout']:,.2f}"
    if claim["status"] == "waiting_for_sign_off":
        line += "  waiting for sign-off"
    return decision["decision"], line


def work_queue() -> None:
    """Work each waiting claim, print one line per claim, then the counts."""
    counts: Counter[str] = Counter()
    for claim_id in waiting():
        try:
            run(claim_id, str(uuid.uuid4()))
            kind, line = outcome(claim_id)
        except (httpx.HTTPError, OpenAIError, GraphRecursionError) as error:
            kind, line = "error", f"error  {str(error).splitlines()[0]}"
        print(f"{claim_id}  {line}", flush=True)
        counts[kind] += 1
    print(", ".join(f"{count} {kind}" for kind, count in sorted(counts.items())))


def main(args: list[str]) -> None:
    """Work the claim named in args, or the whole queue when there is none."""
    if args:
        print(run(args[0], str(uuid.uuid4())))
    else:
        work_queue()


if __name__ == "__main__":
    main(sys.argv[1:])
