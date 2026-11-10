"""Work one claim from the command line.

`uv run -m agent CLM-1001` works the claim in no run: it starts it when it is
waiting, or carries it on when it is in progress. Dispatches start from the
dashboard.
"""

import argparse
import sys

from dotenv import load_dotenv

from agent import claim


def main(args: list[str]) -> None:
    """Work the claim named in args, and print its line."""
    parser = argparse.ArgumentParser(prog="agent", description=__doc__)
    parser.add_argument("claim_id", help="the claim to work")
    options = parser.parse_args(args)
    print(claim.work(options.claim_id, None))


if __name__ == "__main__":
    load_dotenv(override=True)
    main(sys.argv[1:])
