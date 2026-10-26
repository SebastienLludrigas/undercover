"""The UnderCover Agent."""

import json
import os

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import SecretStr

from agent import api
from agent.tools import TOOLS

load_dotenv(override=True)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "openai/gpt-6-luna"


def model() -> ChatOpenAI:
    """Return the model named in MODEL_NAME, or GPT-6 Luna by default."""
    name = os.getenv("MODEL_NAME")
    return ChatOpenAI(
        model=name or DEFAULT_MODEL,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if name else "low",
    )


def instructions() -> str:
    """Fetch the agent's instructions and the policy wording from the backend."""
    response = api.get("/api/instructions")
    response.raise_for_status()
    return response.json()["instructions"]


def steps(message: AnyMessage) -> list[dict[str, str]]:
    """Turn one message of the run into the steps the dashboard shows."""
    if isinstance(message, ToolMessage):
        result = {"name": message.name, "content": message.text}
        return [{"kind": "tool_result", "content": json.dumps(result)}]
    found = [{"kind": "message", "content": message.text}] if message.text else []
    if isinstance(message, AIMessage):
        calls = [{"name": c["name"], "args": c["args"]} for c in message.tool_calls]
        found += [{"kind": "tool_call", "content": json.dumps(c)} for c in calls]
    return found


def record(claim_id: str, message: AnyMessage) -> None:
    """Record a message of the run as steps on the claim."""
    for step in steps(message):
        api.post(f"/api/claims/{claim_id}/steps", step).raise_for_status()


def run(claim_id: str, thread_id: str, llm: BaseChatModel | None = None) -> str:
    """Work one claim, recording each step as it happens, and return the final reply."""
    api.post("/api/runs", {"run_id": thread_id, "cap": 1}).raise_for_status()
    api.post(
        f"/api/claims/{claim_id}/start", {"thread_id": thread_id, "run_id": thread_id}
    ).raise_for_status()
    agent = create_agent(
        llm or model(),
        tools=TOOLS,
        system_prompt=instructions(),
        checkpointer=InMemorySaver(),
    )
    reply = ""
    for update in agent.stream(
        {"messages": [{"role": "user", "content": f"Decide claim {claim_id}."}]},
        config={"configurable": {"thread_id": thread_id}},
        stream_mode="updates",
    ):
        for node in update.values():
            for message in node["messages"]:
                record(claim_id, message)
                if isinstance(message, AIMessage):
                    reply = message.text
    return reply
