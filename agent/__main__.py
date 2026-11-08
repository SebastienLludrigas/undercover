"""Work claims from the command line.

`uv run -m agent` works every waiting claim, and `uv run -m agent --cap 5` works
at most five. `uv run -m agent CLM-1001` works one claim. Each first finishes a run
that was stopped and carries on the claims in progress, outside the cap.
"""

import argparse
import sys
import uuid

from dotenv import load_dotenv

from agent import api, queue
from agent.claim import work_claim


def open_run(cap: int) -> str:
    """Open a run capped at a number of claims, and return its id."""
    run_id = str(uuid.uuid4())
    api.start_run(run_id, cap)
    return run_id


def waiting() -> list[str]:
    """Return the ids of the waiting claims, in queue order."""
    return [c["claim_id"] for c in api.list_claims() if c["status"] == "waiting"]


def at_least_one(value: str) -> int:
    """Parse the cap, which is at least one claim."""
    cap = int(value)
    if cap < 1:
        raise argparse.ArgumentTypeError("the cap must be at least 1")
    return cap


def work_one(claim_id: str) -> None:
    """Work one claim in a run of its own, and print its line."""
    run_id = open_run(1)
    line = work_claim(claim_id, run_id)
    api.finish_run(run_id, line)
    print(line)


def main(args: list[str]) -> None:
    """Work the claim named in args, or the waiting claims up to the cap."""
    parser = argparse.ArgumentParser(prog="agent", description=__doc__)
    parser.add_argument("claim_id", nargs="?", help="work only this claim")
    parser.add_argument(
        "--cap", type=at_least_one, help="work at most this many claims"
    )
    options = parser.parse_args(args)
    for line in queue.catch_up():
        print(line, flush=True)
    if options.claim_id:
        work_one(options.claim_id)
        return
    count = len(waiting())
    if not count:
        print("No claims are waiting.")
        return
    for line in queue.work_queue(open_run(options.cap or count)):
        print(line, flush=True)


if __name__ == "__main__":
    load_dotenv(override=True)
    main(sys.argv[1:])
