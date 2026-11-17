"""Jev, the judge: one call grades the claim agent's reason on a claim against the
handler's, with the lab's rubric and three questions."""

import os
from functools import cache
from typing import Any, cast

from openrouter import OpenRouter, components
from openrouter.utils import BackoffStrategy, RetryConfig

JEV = "typesafe/jev-1.13"

# Jev numbers the grades by their position in the list, so F is 0 and A is 3
RUBRIC = {
    "F": (
        "different grounds from the handler's reason, or it contradicts the "
        "handler's reason"
    ),
    "C": (
        "partly the same as the handler's reason: one of the handler's grounds or "
        "the section is missing, or it adds a ground the handler did not give"
    ),
    "B": (
        "the same grounds and the same section of the policy wording as the "
        "handler's reason"
    ),
    "A": (
        "the same grounds and section as the handler's reason, and clearly better "
        "expressed: clearer for the customer, with the section and the figures, "
        "shorter, and no jargon"
    ),
}
GRADES = list(RUBRIC)

QUESTIONS: dict[str, Any] = {
    "grade": {
        "type": "score",
        "instructions": (
            "An expert claims handler decided a travel insurance claim and gave "
            "`handler.reason`, resting on `handler.reference`. Grade how well "
            "`agent.reason`, resting on `agent.section`, explains the same decision."
        ),
        "criteria": [f"{letter}: {text}" for letter, text in RUBRIC.items()],
    },
    "same_grounds": {
        "type": "noul",
        "instructions": (
            "`agent.reason` gives the same main grounds for the decision as "
            "`handler.reason`"
        ),
    },
    "same_section": {
        "type": "noul",
        "instructions": (
            "`agent.section` is the same section of the policy wording as "
            "`handler.reference`"
        ),
    },
}

NO_RETRIES = RetryConfig("none", BackoffStrategy(0, 0, 1, 0), False)


class NoLetter(Exception):
    """Jev answered without the likelihood of each level, so the grade has no
    letter."""


@cache
def client() -> OpenRouter:
    """The OpenRouter client, made once with OPENROUTER_API_KEY."""
    return OpenRouter(api_key=os.environ["OPENROUTER_API_KEY"])


@cache
def origin() -> str:
    """Where Jev answers: the origin in OPENROUTER_URL, read once, or OpenRouter's."""
    return os.getenv("OPENROUTER_URL", "https://openrouter.ai")


def ask(state: dict[str, Any]) -> components.DecisionsResponse:
    """Jev's one call: the three questions about the state, asked once, for up to
    ten seconds."""
    return client().alpha.decisions.create(
        model=JEV,
        state=state,
        questions=QUESTIONS,
        server_url=origin(),
        timeout_ms=10_000,
        retries=NO_RETRIES,
    )


def grade(state: dict[str, Any]) -> dict[str, Any]:
    """Grade the agent's reason against the handler's: Jev's score as the grade,
    the most likely level as its letter, the two checks as probabilities, and the
    call's cost. An answer with no likelihoods raises `NoLetter`."""
    response = ask(state)
    answers = response.answers
    score = cast(components.DecisionsScoreAnswer, answers["grade"])
    probabilities = score.probabilities
    if not probabilities:
        raise NoLetter
    most_likely = max(probabilities, key=probabilities.__getitem__)
    grounds = cast(components.DecisionsNoulAnswer, answers["same_grounds"])
    section = cast(components.DecisionsNoulAnswer, answers["same_section"])
    return {
        "grade": score.score,
        "letter": GRADES[int(most_likely)],
        "same_grounds": grounds.noul,
        "same_section": section.noul,
        "cost": response.usage.cost or 0.0,
    }
