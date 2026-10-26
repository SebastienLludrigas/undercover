"""What the UnderCover Agent's queue agent and claim agent share: the model, the
instructions and the retries of model calls."""

import os

from dotenv import load_dotenv
from langchain.agents.middleware import ModelRetryMiddleware
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from agent import api

load_dotenv(override=True)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"
MODEL_TIMEOUT = 120
MODEL_RETRIES = 3
RETRY_DELAY = 1.0


def model() -> ChatOpenAI:
    """Return the model named in MODEL_NAME, or DeepSeek V4.1 Flash by default.

    The client doesn't retry on its own: retries happen in the agent's middleware.
    """
    name = os.getenv("MODEL_NAME")
    return ChatOpenAI(
        model=name or DEFAULT_MODEL,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if name else "low",
        timeout=MODEL_TIMEOUT,
        max_retries=0,
    )


def retry() -> ModelRetryMiddleware:
    """Retry a failed model call with backoff; when the retries run out, the
    error becomes the model's reply."""
    return ModelRetryMiddleware(
        max_retries=MODEL_RETRIES, initial_delay=RETRY_DELAY, on_failure="continue"
    )


def instructions() -> dict[str, str]:
    """Fetch the agent's instructions from the backend: `queue` and `claim`."""
    return api.get("/api/instructions").raise_for_status().json()
