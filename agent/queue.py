"""Working the queue: the queue agent plans the run as a to-do list, hands each
claim to a new claim agent, and finishes with a summary for the handlers. Before
that, the work a stop left behind is caught up."""

from collections.abc import Iterator

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage

from agent import api, claim, harness
from agent.tools import RunContext

STOPPED = "The run stopped before it finished."


def catch_up(llm: BaseChatModel | None = None) -> Iterator[str]:
    """Finish the latest run if it was stopped, then carry on every claim in
    progress, yielding each claim's line."""
    latest = api.get_latest_run()
    if latest and not latest["finished_at"]:
        api.finish_run(latest["run_id"], STOPPED)
    for found in api.list_claims():
        if found["status"] == "in_progress":
            yield claim.carry_on(found["claim_id"], llm)


def work_queue(
    run_id: str,
    llm: BaseChatModel | None = None,
    claim_llm: BaseChatModel | None = None,
) -> Iterator[str]:
    """Run the queue agent over a run, yielding each claim's line as it comes back,
    then the summary, which is recorded on the run."""
    context = RunContext(
        run_id, lambda claim_id: claim.work_claim(claim_id, run_id, claim_llm)
    )
    cap = api.get_run(run_id)["cap"]
    summary = ""
    for message in harness.run_queue_agent(llm or harness.model(), context, cap):
        if isinstance(message, ToolMessage) and message.name == "work_claim":
            yield message.text
        elif isinstance(message, AIMessage):
            summary = message.text
    api.finish_run(run_id, summary)
    yield summary
