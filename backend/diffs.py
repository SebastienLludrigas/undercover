"""What changed between two texts, such as two versions of the claim agent's
instructions, worked out with difflib as the lab does."""

import difflib

KINDS = {"+": "added", "-": "removed", " ": "unchanged"}


def diff(old: str, new: str) -> list[list[dict[str, str]]]:
    """Return the changed lines in hunks, with two lines of context around them,
    each line marked added, removed or unchanged."""
    lines = difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=2)
    hunks: list[list[dict[str, str]]] = []
    for line in list(lines)[2:]:
        if line.startswith("@@"):
            hunks.append([])
        else:
            hunks[-1].append({"kind": KINDS[line[0]], "text": line[1:]})
    return hunks
