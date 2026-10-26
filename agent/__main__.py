"""Work claims from the command line.

`uv run -m agent CLM-1001` works one claim in a run of its own.
`uv run -m agent` works every waiting claim in queue order, in one run.
"""

import sys
import uuid

from agent import api
from agent.claim import work_claim


def open_run(cap: int) -> str:
    """Open a run capped at a number of claims, and return its id."""
    run_id = str(uuid.uuid4())
    api.post("/api/runs", {"run_id": run_id, "cap": cap}).raise_for_status()
    return run_id


def waiting() -> list[str]:
    """Return the ids of the waiting claims, in queue order."""
    claims = api.get("/api/claims").raise_for_status().json()
    return [c["claim_id"] for c in claims if c["status"] == "waiting"]


def work_queue() -> None:
    """Work each waiting claim in one run, and print one line per claim."""
    claim_ids = waiting()
    run_id = open_run(len(claim_ids))
    for claim_id in claim_ids:
        print(work_claim(claim_id, run_id), flush=True)


def main(args: list[str]) -> None:
    """Work the claim named in args, or the whole queue when there is none."""
    if args:
        print(work_claim(args[0], open_run(1)))
    else:
        work_queue()


if __name__ == "__main__":
    main(sys.argv[1:])
