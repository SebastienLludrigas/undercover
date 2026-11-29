import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, update

from backend import rounds
from backend.db import engine
from backend.tables import configuration_versions, proposals, recipe_versions
from backend.tables import rounds as rounds_table
from backend.tests.conftest import MARCUS, signed_in_as
from backend.tests.conftest import decide as decide_claim
from backend.tests.test_evaluations import create_evaluation, evals, statements

ROUND = "round-1"

HANDLERS = {
    eval_set: {d["claim_id"]: d for d in evals(name)}
    for eval_set, name in [
        ("evaluation", "decisions.json"),
        ("held_out", "held_out_decisions.json"),
    ]
}
"""The handlers' decisions on each set, by claim."""


def open_round(client, round_id=ROUND):
    """Create an open round with its id, as a start does, and return what the
    improver reads of it."""
    with engine().begin() as db:
        rounds.create_round(db, round_id, "Dana Whitfield")
    return improver(client, "GET", "", round_id)


def improver(client, method, path, round_id=ROUND, **kwargs):
    """Call one of the round's operations for the agent."""
    return client.request(method, f"/api/improver/rounds/{round_id}{path}", **kwargs)


def wrong(handler):
    """An answer the handler didn't give."""
    if handler["decision"] == "approve":
        return "decline", 0.0
    return "approve", 100.0


ANSWERS = {
    "right": 25,
    "cost": 0.001,
    "seconds": 10.0,
    "round_id": ROUND,
    "tiny": False,
    "finish": True,
}
"""How run_evaluation works an evaluation unless told otherwise."""


def run_evaluation(client, run_id, eval_set, version=1, **options):
    """Open an evaluation of a version in a round, decide every copy, the first
    `right` of them as the handler did, each with one model call of `cost` and
    `seconds` of work, and finish it."""
    o = ANSWERS | options
    right, cost, seconds, round_id, tiny = (
        o["right"],
        o["cost"],
        o["seconds"],
        o["round_id"],
        o["tiny"],
    )
    body = {"run_id": run_id, "n": 25, "model": "openai/gpt-6-luna"}
    body |= {"reasoning_effort": "low", "eval_set": eval_set, "tiny": tiny}
    if round_id is None:
        opened = create_evaluation(client, body | {"version": version})
    else:
        body |= {"version": version, "round_id": round_id}
        opened = client.post("/api/runs/evaluations", json=body)
    if opened.status_code != 200:
        return opened
    for n, copy in enumerate(opened.json()["claims"]):
        claim_id = copy["claim_id"]
        handler = HANDLERS[eval_set][claim_id.rsplit("-E", 1)[0]]
        decision, payout = (
            (handler["decision"], handler["payout"]) if n < right else wrong(handler)
        )
        start = {"thread_id": f"t-{claim_id}", "run_id": run_id}
        client.post(f"/api/claims/{claim_id}/start", json=start)
        call = {"run_id": run_id, "model": "openai/gpt-6-luna", "cost": cost}
        call |= {"prompt_tokens": 1, "completion_tokens": 1}
        client.post(f"/api/claims/{claim_id}/model-calls", json=call)
        stretch = {"run_id": run_id, "started_at": "2026-11-16T09:00:00+00:00"}
        client.post(
            f"/api/claims/{claim_id}/work-times", json=stretch | {"seconds": seconds}
        )
        decide_claim(client, claim_id, decision, payout, section="3", reason="R.")
    if o["finish"]:
        client.post(f"/api/runs/{run_id}/finish")
    return opened


def first_evaluations(client, *, right=(20, 16, 16), **kwargs):
    """Version 1's three first evaluations in round 1."""
    for run_id, eval_set, count in zip(
        ["v1-e", "v1-h1", "v1-h2"],
        ["evaluation", "held_out", "held_out"],
        right,
        strict=True,
    ):
        run_evaluation(client, run_id, eval_set, right=count, **kwargs)


CHANGE = {
    "kind": "change",
    "content": {
        "instructions": "Decide the claim.\nCheck the dates.",
        "model": "openai/gpt-6-luna",
        "reasoning_effort": "low",
    },
    "reason": "Most misses were claims filed too late.",
}
RECIPE = {
    "kind": "recipe",
    "content": {"recipe": "1. Call read_results.\n2. Think harder."},
    "reason": "The first rule fixed one claim only.",
}


def propose(client, proposal=CHANGE):
    return improver(client, "POST", "/proposals", json=proposal).json()


def decide(client, proposal_id, decision="approve", reason=""):
    """Review a proposal as Dana Whitfield, the agent taking the round back."""
    path = f"/api/rounds/{ROUND}/proposals/{proposal_id}/decision"
    return client.post(path, json={"decision": decision, "reason": reason})


def get_round(client):
    return improver(client, "GET", "").json()


def count(table):
    with engine().connect() as db:
        return db.scalar(select(func.count()).select_from(table))


def version_status(version):
    query = select(configuration_versions.c.status).where(
        configuration_versions.c.version == version
    )
    with engine().connect() as db:
        return db.scalar(query)


def current(client):
    return client.get("/api/versions/current").json()["version"]


def tried_and_judged(client, right=(22, 20, 20)):
    """Round 1 with version 1's first evaluations, then version 2 approved,
    evaluated and judged: kept with the default answers."""
    open_round(client)
    first_evaluations(client)
    decide(client, propose(client)["proposal_id"])
    for run_id, eval_set, count in zip(
        ["v2-e", "v2-h1", "v2-h2"],
        ["evaluation", "held_out", "held_out"],
        right,
        strict=True,
    ):
        run_evaluation(client, run_id, eval_set, version=2, right=count)
    return improver(client, "POST", "/verdict").json()


def test_a_round_opens_on_the_newest_recipe_and_says_what_version_1_still_needs(
    client,
):
    opened = open_round(client).json()
    assert opened["first_evaluations"] == ["evaluation", "held_out", "held_out"]
    found = get_round(client)
    assert {k: found[k] for k in ["round_no", "status", "stage", "recipe_version"]} == {
        "round_no": 1,
        "status": "open",
        "stage": "first_evaluations",
        "recipe_version": 1,
    }
    assert found["progress"] == {"started": 0, "of": 3}
    recipe = client.get("/api/improver/recipes/current").json()
    assert recipe["version"] == 1
    assert "Call read_results" in recipe["recipe"]
    assert found["recipe"] == recipe["recipe"]


def test_the_first_evaluations_show_how_many_have_started(client):
    open_round(client)
    run_evaluation(client, "v1-e", "evaluation")
    run_evaluation(client, "v1-h1", "held_out", finish=False)
    assert get_round(client)["progress"] == {"started": 2, "of": 3}


def test_a_second_round_cant_open_while_one_is_open(client):
    open_round(client)
    with pytest.raises(HTTPException) as refused:
        open_round(client, "round-2")
    assert (refused.value.status_code, refused.value.detail) == (409, "Round 1 is open")


def test_a_round_keeps_the_settings_it_started_with(client):
    open_round(client)
    settings = client.get("/api/settings").json()
    values = settings["values"]
    changed = {**values, "noise": {**values["noise"], "accuracy": 0.2}}
    client.put("/api/settings", json=changed)
    found = get_round(client)["settings"]
    assert found["noise"]["accuracy"] == 0.1
    assert found["models_allowed"] == settings["models_allowed"]
    assert found["round_spending_limit"] == 0.5


def test_a_version_counts_only_the_finished_whole_set_evaluations_rounds_ran(client):
    open_round(client)
    run_evaluation(client, "v1-h1", "held_out", right=15)
    run_evaluation(client, "v1-h2", "held_out", right=20)
    run_evaluation(client, "tiny", "held_out", right=0, tiny=True)
    run_evaluation(client, "board", "held_out", right=0, round_id=None)
    run_evaluation(client, "cut", "held_out", right=0, finish=False)
    found = client.get("/api/configuration").json()[-1]
    assert found["scores"]["held_out"]["accuracy"] == pytest.approx(0.7)
    assert found["scores"]["evaluation"] is None


def test_a_proposal_changes_nothing_until_a_handler_approves_it(client):
    open_round(client)
    versions = count(configuration_versions)
    proposal = propose(client)
    assert proposal["status"] == "waiting"
    assert get_round(client)["stage"] == "waiting_for_change"
    assert count(configuration_versions) == versions
    assert current(client) == 1
    decide(client, proposal["proposal_id"])
    made = client.get("/api/configuration").json()[0]
    assert {
        k: made[k] for k in ["version", "status", "proposed_by", "approved_by"]
    } == {
        "version": 2,
        "status": "trying",
        "proposed_by": "The improver",
        "approved_by": "Dana Whitfield",
    }
    assert made["approved_at"]
    assert made["instructions"] == CHANGE["content"]["instructions"]
    assert made["change"]["from_version"] == 1
    assert current(client) == 1
    found = get_round(client)
    assert (found["stage"], found["version"], found["reason"]) == (
        "improving",
        2,
        CHANGE["reason"],
    )


def test_an_approved_recipe_becomes_the_newest(client):
    open_round(client)
    decide(client, propose(client, RECIPE)["proposal_id"])
    recipe = client.get("/api/improver/recipes/current").json()
    assert (recipe["version"], recipe["recipe"]) == (2, RECIPE["content"]["recipe"])
    assert recipe["approved_by"] == "Dana Whitfield"


def test_a_rejection_records_the_reason_and_makes_nothing(client):
    open_round(client)
    proposal = propose(client, RECIPE)
    decide(client, proposal["proposal_id"], "reject", "Too vague.")
    [decided] = get_round(client)["proposals"]
    assert (decided["status"], decided["rejection"], decided["decided_by"]) == (
        "rejected",
        "Too vague.",
        "Dana Whitfield",
    )
    assert count(recipe_versions) == 1
    assert get_round(client)["stage"] == "improving"
    propose(client, RECIPE)
    again = decide(client, proposal["proposal_id"])
    assert again.json() == {"detail": f"Proposal {proposal['proposal_id']} is rejected"}


def test_a_better_version_is_kept_and_becomes_current(client):
    verdict = tried_and_judged(client)
    assert (verdict["verdict"], verdict["why"]) == ("kept", "accuracy improved")
    assert verdict["held_out_before"]["accuracy"] == pytest.approx(0.64)
    assert verdict["held_out_after"]["accuracy"] == pytest.approx(0.8)
    assert current(client) == 2
    assert version_status(2) == "kept"
    found = get_round(client)
    assert (found["verdict"], found["stage"]) == ("kept", "improving")


def test_a_version_no_better_is_rolled_back(client):
    verdict = tried_and_judged(client, right=(20, 16, 16))
    assert verdict["verdict"] == "rolled_back"
    assert current(client) == 1
    assert version_status(2) == "rolled_back"


def test_a_round_stopped_before_its_verdict_rolls_its_version_back(client):
    open_round(client)
    decide(client, propose(client)["proposal_id"])
    stopped = client.post(f"/api/rounds/{ROUND}/stop")
    assert stopped.status_code == 200
    assert (stopped.json()["status"], stopped.json()["stopped_by"]) == (
        "stopped",
        "Dana Whitfield",
    )
    assert version_status(2) == "rolled_back"
    assert current(client) == 1


def test_a_round_finished_before_its_evaluations_rolls_its_version_back(client):
    open_round(client)
    decide(client, propose(client)["proposal_id"])
    improver(client, "POST", "/finish")
    assert version_status(2) == "rolled_back"
    assert current(client) == 1


def test_a_round_that_tries_a_version_is_refused_another_change(client):
    open_round(client)
    decide(client, propose(client)["proposal_id"])
    refused = improver(client, "POST", "/proposals", json=CHANGE)
    assert refused.status_code == 409
    assert refused.json() == {
        "detail": "Round 1 already tries version 2, and a round tries only one"
    }


def test_a_round_stopped_after_a_kept_verdict_keeps_it(client):
    tried_and_judged(client)
    client.post(f"/api/rounds/{ROUND}/stop")
    assert current(client) == 2
    assert version_status(2) == "kept"


def test_a_stopped_round_records_nothing(client, agent_calls):
    open_round(client)
    client.post(f"/api/rounds/{ROUND}/stop")
    assert {"operation": "stop_round", "round_id": ROUND} in agent_calls
    refused = improver(client, "POST", "/proposals", json=CHANGE)
    assert refused.status_code == 409
    assert refused.json() == {"detail": "Round 1 is stopped"}
    assert improver(client, "POST", "/finish").status_code == 409


def test_a_round_finishes(client):
    open_round(client)
    found = improver(client, "POST", "/finish").json()
    assert (found["status"], found["stage"]) == ("finished", "finished")
    assert found["finished_at"]
    assert open_round(client, "round-2").status_code == 200


TIMED_OUT = {"reason": "timed out"}


def test_a_round_its_work_left_working_is_stopped_with_its_run_and_why(client):
    open_round(client)
    run_evaluation(client, "eval-1", "evaluation", finish=False)
    found = improver(client, "POST", "/stop", json=TIMED_OUT).json()
    assert (found["status"], found["stop_reason"], found["stopped_by"]) == (
        "stopped",
        "timed out",
        None,
    )
    evaluation = client.get("/api/evaluations/eval-1").json()
    assert (evaluation["status"], evaluation["stop_reason"]) == ("stopped", "timed out")


def test_a_round_waiting_for_a_handler_is_left_open_after_its_work(client):
    open_round(client)
    propose(client)
    stopped = improver(client, "POST", "/stop", json=TIMED_OUT).json()
    assert stopped["status"] == "open"


def test_a_finished_round_stays_finished_after_its_work(client):
    open_round(client)
    improver(client, "POST", "/finish")
    stopped = improver(client, "POST", "/stop", json=TIMED_OUT).json()
    assert stopped["status"] == "finished"


def test_a_round_heartbeat_is_heard_while_the_round_is_open(client):
    open_round(client)
    with engine().begin() as db:
        db.execute(update(rounds_table).values(heard_at="2026-11-08T10:00:00+00:00"))
    heard = improver(client, "POST", "/heartbeat")
    assert heard.status_code == 200
    assert heard.json()["heard_at"] > "2026-11-08T10:00:00+00:00"
    improver(client, "POST", "/finish")
    refused = improver(client, "POST", "/heartbeat")
    assert (refused.status_code, refused.json()) == (
        409,
        {"detail": "Round 1 is finished"},
    )
    unknown = improver(client, "POST", "/heartbeat", round_id="round-9")
    assert unknown.status_code == 404


def test_the_rounds_take_as_many_queries_however_many_rounds(client):
    open_round(client)
    improver(client, "POST", "/finish")
    one = statements(client, "/api/rounds")
    for round_id in ["round-2", "round-3"]:
        open_round(client, round_id)
        improver(client, "POST", "/finish", round_id=round_id)
    assert statements(client, "/api/rounds") == one


def test_start_round_asks_the_agent_to_work_the_round(client, agent_calls):
    started = client.post("/api/rounds")
    round_id = started.json()["round_id"]
    assert (started.status_code, started.json()) == (202, {"round_id": round_id})
    assert agent_calls == [{"operation": "work_round", "round_id": round_id}]


def test_decide_proposal_asks_the_agent_to_carry_the_round_on(client, agent_calls):
    open_round(client)
    proposal_id = propose(client)["proposal_id"]
    decided = decide(client, proposal_id, "reject", "Not that.")
    assert (decided.status_code, decided.json()) == (202, {"round_id": ROUND})
    assert agent_calls == [
        {"operation": "carry_round_on", "round_id": ROUND, "proposal_id": proposal_id}
    ]
    [rejected] = get_round(client)["proposals"]
    assert (rejected["status"], rejected["rejection"]) == ("rejected", "Not that.")


@pytest.mark.parametrize("who", ["no one", "Marcus Oyelaran"])
def test_only_an_approver_starts_stops_or_decides_on_a_round(client, agent_calls, who):
    open_round(client)
    proposal = propose(client)
    headers = {"Authorization": ""} if who == "no one" else signed_in_as(MARCUS)
    status = 401 if who == "no one" else 403
    decision = {"decision": "approve", "reason": ""}
    path = f"/api/rounds/{ROUND}/proposals/{proposal['proposal_id']}/decision"
    assert client.post("/api/rounds", headers=headers).status_code == status
    assert (
        client.post(f"/api/rounds/{ROUND}/stop", headers=headers).status_code == status
    )
    assert client.post(path, json=decision, headers=headers).status_code == status
    assert agent_calls == []
    assert get_round(client)["status"] == "open"
    with engine().connect() as db:
        assert db.scalar(select(proposals.c.status)) == "waiting"


def test_rounds_are_listed_newest_first_with_their_proposals_and_cost(client):
    open_round(client)
    first_evaluations(client)
    propose(client)
    [found] = client.get("/api/rounds").json()
    assert (found["round_id"], found["stage"]) == (ROUND, "waiting_for_change")
    assert found["cost"] == pytest.approx(75 * 0.001 + 75 * 0.0001)
    [proposal] = found["proposals"]
    change = proposal["change"]
    assert change["from_version"] == 1
    assert change["model"] == ["openai/gpt-6-luna", "openai/gpt-6-luna"]
    added = [line for hunk in change["instructions"] for line in hunk]
    assert {"kind": "added", "text": "Check the dates."} in added


def test_the_recipes_are_listed_with_what_each_changed(client):
    open_round(client)
    decide(client, propose(client, RECIPE)["proposal_id"])
    recipes = client.get("/api/recipes").json()
    assert [r["version"] for r in recipes] == [2, 1]
    assert recipes[1]["change"] is None
    assert recipes[0]["change"]["from_version"] == 1
    added = [line for hunk in recipes[0]["change"]["recipe"] for line in hunk]
    assert {"kind": "added", "text": "2. Think harder."} in added
