"""The Copilot acts: it starts work and waits for it, says what needs a handler,
sends a claim back, signs one off after the handler confirms on a card, and checks
the success criteria, each as the handler with their sign-in."""

import json

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolMessage

from agent import harness
from agent.copilot import api as copilot_api
from agent.copilot import criteria, turn
from agent.copilot import harness as copilot_harness
from agent.copilot import tools as copilot_tools
from agent.copilot.tests.conftest import (
    answer_card,
    carry_on,
    follow_up,
    steps,
    take,
    turns,
)
from agent.tests.test_claim import call
from backend.tests.conftest import DANA, MARCUS, decide
from backend.tests.test_conversations import hold
from backend.tests.test_runs import fail, record_claims, running_dispatch, start
from backend.tests.test_workflow import pay

ANSWER = AIMessage("Done.")


@pytest.fixture(autouse=True)
def quiet_agent(client, unheard):
    """Keep the app's calls to the claim agent from reaching it, once the client
    has pointed the app at it, and record them."""
    return unheard


def asking(*calls):
    """A reply asking for several tools at once, each with its own id."""
    tool_calls = [
        {"name": name, "args": args, "id": f"call-{at}"}
        for at, (name, args) in enumerate(calls, start=1)
    ]
    return AIMessage(content="", tool_calls=tool_calls)


def result_json(client, started, at=0):
    """A tool's result in the latest turn, read back as JSON."""
    return json.loads(steps(client, started, "tool_result")[at]["content"])


@pytest.mark.parametrize(("n", "claim_agents"), [(10, 10), (None, 25)])
def test_start_dispatch_starts_a_dispatch_through_the_app(
    client, model, quiet_agent, n, claim_agents
):
    args = {} if n is None else {"n": n}
    model(call("start_dispatch", **args), ANSWER)
    started = take(client, "Work the queue.")
    [called] = steps(client, started, "tool_call")
    assert (called["tool"], called["kind"]) == ("start_dispatch", "action")
    run_id = result_json(client, started)["run_id"]
    assert quiet_agent == [{"operation": "work_run", "run_id": run_id}]
    run = client.get(f"/api/runs/{run_id}").json()
    assert (run["kind"], run["n"]) == ("dispatch", claim_agents)


@pytest.mark.parametrize("eval_set", ["evaluation", "held_out"])
@pytest.mark.parametrize("tiny", [True, False])
def test_start_evaluation_starts_one_of_each_set(
    client, model, quiet_agent, eval_set, tiny
):
    model(call("start_evaluation", eval_set=eval_set, tiny=tiny), ANSWER)
    started = take(client, "Evaluate the agent.")
    [called] = steps(client, started, "tool_call")
    assert called["kind"] == "action"
    run_id = result_json(client, started)["run_id"]
    assert quiet_agent == [{"operation": "work_run", "run_id": run_id}]
    run = client.get(f"/api/runs/{run_id}").json()
    assert (run["kind"], run["eval_set"], run["tiny"], run["n"]) == (
        "evaluation",
        eval_set,
        tiny,
        25,
    )


def test_a_dispatch_refused_while_another_runs_is_passed_on(client, model):
    running_dispatch(client)
    stub = model(call("start_dispatch", n=5), AIMessage("A dispatch is running."))
    started = take(client, "Work the queue.")
    [result] = steps(client, started, "tool_result")
    assert (result["status"], result["content"]) == ("refused", "A dispatch is running")
    assert stub.prompts[1][-1].text == "A dispatch is running"
    assert turns(client, started)[-1]["answer"] == "A dispatch is running."


def play_out_dispatch(client):
    """Work run-1 as the claim agent: an approval decided and paid, a payout held
    for sign-off, a referral, a claim failed twice, and a held payout Dana sends
    back, then finish the run."""
    claim_ids = ["CLM-1001", "CLM-1002", "CLM-1003", "CLM-1004", "CLM-1010"]
    record_claims(client, claim_ids)
    for claim_id in claim_ids:
        start(client, claim_id)
    decide(client, "CLM-1001", payout=420.0)
    pay(client, "CLM-1001", 420.0)
    decide(client, "CLM-1010", payout=1350.0)
    decide(client, "CLM-1002", decision="refer", payout=0.0)
    fail(client, "CLM-1003")
    start(client, "CLM-1003")
    fail(client, "CLM-1003")
    decide(client, "CLM-1004", payout=1200.0)
    note = {"note": "Check the hotel receipt."}
    assert client.post("/api/claims/CLM-1004/send-back", json=note).status_code == 200
    assert client.post("/api/runs/run-1/finish").status_code == 200


NEEDS_A_HANDLER = {
    "held_for_sign_off": [
        {"claim_id": "CLM-1010", "customer_name": "Stuart Price", "payout": 1350.0}
    ],
    "referred": ["CLM-1002"],
    "left_for_handler": ["CLM-1003"],
    "sent_back_not_yet_worked": ["CLM-1004"],
}


def test_wait_for_work_waits_in_code_then_says_what_needs_a_handler(
    client, model, monkeypatch
):
    running_dispatch(client)
    stub = model(call("wait_for_work", run_id="run-1"), ANSWER)
    model_calls_while_waiting = []

    def meanwhile(seconds):
        model_calls_while_waiting.append(len(stub.prompts))
        if len(model_calls_while_waiting) == 2:
            play_out_dispatch(client)

    monkeypatch.setattr(copilot_tools, "sleep", meanwhile)
    started = take(client, "Work the queue and tell me what needs me.")
    assert model_calls_while_waiting == [1, 1]
    found = result_json(client, started)
    assert found["run_id"] == "run-1"
    assert found["summary"]["approved"] == 2
    assert found["summary"]["referred"] == 1
    assert found["needs_a_handler"] == NEEDS_A_HANDLER
    assert turns(client, started)[-1]["status"] == "done"


def test_what_needs_a_handler_leaves_a_decided_approval_out(client, model):
    running_dispatch(client)
    play_out_dispatch(client)
    model(call("what_needs_a_handler"), ANSWER)
    started = take(client, "What needs me?")
    [called] = steps(client, started, "tool_call")
    assert called["kind"] == "claims"
    assert result_json(client, started) == NEEDS_A_HANDLER


def test_a_dispatch_still_going_when_the_wait_ends_says_where_to_follow_it(
    client, model, monkeypatch
):
    monkeypatch.setattr(copilot_tools, "WAIT_SECONDS", 0)
    running_dispatch(client)
    model(call("wait_for_work", run_id="run-1"), ANSWER)
    started = take(client, "How's the dispatch going?")
    [result] = steps(client, started, "tool_result")
    assert result["content"] == (
        "The dispatch is still going. Follow it on the claims queue page."
    )
    assert turns(client, started)[-1]["status"] == "done"


def test_a_stopped_run_gives_its_reason(client, model):
    running_dispatch(client)
    reason = {"reason": "The claim agent stopped answering"}
    client.post("/api/runs/run-1/stop", json=reason)
    model(call("wait_for_work", run_id="run-1"), ANSWER)
    started = take(client, "How did the dispatch go?")
    [result] = steps(client, started, "tool_result")
    assert result["content"] == (
        "The dispatch stopped: The claim agent stopped answering"
    )


SEND_BACK = {"claim_id": "CLM-1010", "note": "Check the hotel receipt."}


def test_dana_sends_a_held_claim_back_with_her_note(client, model):
    hold(client)
    model(call("send_back_claim", **SEND_BACK), ANSWER)
    started = take(client, "Send CLM-1010 back: check the hotel receipt.")
    [called] = steps(client, started, "tool_call")
    assert called["kind"] == "action"
    claim = client.get("/api/claims/CLM-1010").json()
    assert claim["status"] == "sent_back"
    [sent_back] = claim["sent_back_decisions"]
    assert (sent_back["sent_back_by"], sent_back["note"]) == (
        "Dana Whitfield",
        "Check the hotel receipt.",
    )


def test_marcus_sending_a_claim_back_gets_the_apps_403(client, model):
    hold(client)
    stub = model(call("send_back_claim", **SEND_BACK), ANSWER)
    started = take(client, "Send CLM-1010 back.", MARCUS)
    [result] = steps(client, started, "tool_result")
    words = "Marcus Oyelaran can't sign off payouts over the limit"
    assert (result["status"], result["content"]) == ("refused", words)
    assert stub.prompts[1][-1].text == words
    assert client.get("/api/claims/CLM-1010").json()["status"] == "waiting_for_sign_off"


def test_a_claim_id_from_the_model_never_reaches_another_route(client, model):
    hold(client)
    crafted = {"claim_id": "CLM-1010/sign-off#", "note": "Please look again."}
    model(call("send_back_claim", **crafted), ANSWER)
    started = take(client, "Send it back with a note.")
    [result] = steps(client, started, "tool_result")
    assert result["status"] == "refused"
    claim = client.get("/api/claims/CLM-1010").json()
    assert (claim["status"], claim["payment"]) == ("waiting_for_sign_off", None)


def paused(conversation_id):
    """The interrupts the conversation's thread is paused on."""
    graph = copilot_harness.copilot_graph_with_saver()
    return graph.get_state(turn.config(conversation_id)).interrupts


SIGN_OFF = AIMessage(
    "I'll sign off CLM-1010 for $9,999.00.",
    tool_calls=[
        {"name": "sign_off_claim", "args": {"claim_id": "CLM-1010"}, "id": "call-1"}
    ],
)


def waiting_on_a_card(client, model):
    """Dana's turn, paused on a card for CLM-1010's payout of $1,350.00."""
    hold(client)
    stub = model(SIGN_OFF)
    started = take(client, "Sign off CLM-1010.")
    return started, stub


def test_a_sign_off_pauses_on_a_card_from_our_records(client, model):
    started, _ = waiting_on_a_card(client, model)
    [found] = turns(client, started)
    assert found["status"] == "waiting"
    card = found["confirmation"]
    assert (card["claim_id"], card["customer_name"], card["payout"]) == (
        "CLM-1010",
        "Stuart Price",
        1350.0,
    )
    assert card["reason"] == "The delay was covered."
    assert found["steps"] == []
    [interrupt] = paused(started["conversation_id"])
    assert interrupt.value == {"claim_id": "CLM-1010"}
    claim = client.get("/api/claims/CLM-1010").json()
    assert (claim["status"], claim["payment"]) == ("waiting_for_sign_off", None)


def test_sign_off_and_pay_on_a_fresh_graph_signs_off_once(client, model, requests):
    started, first = waiting_on_a_card(client, model)
    copilot_harness.copilot_graph.cache_clear()
    then = model(ANSWER)
    seen = len(requests)
    carry_on(started, answer_card(client, started, "sign_off"))
    claim = client.get("/api/claims/CLM-1010").json()
    assert claim["status"] == "decided"
    assert claim["decision"]["signed_off_by"] == "Dana Whitfield"
    assert claim["payment"]["amount"] == 1350.0
    called, result = turns(client, started)[-1]["steps"]
    assert (called["content"]["tool"], called["content"]["kind"]) == (
        "sign_off_claim",
        "action",
    )
    assert (result["content"]["status"], result["content"]["seconds"] >= 0) == (
        "done",
        True,
    )
    assert (len(first.prompts), len(then.prompts)) == (1, 1)
    sent = [(r.method, r.url.path) for r in requests[seen:]]
    assert sent.count(("POST", "/api/claims/CLM-1010/sign-off")) == 1
    assert ("GET", "/api/claims/CLM-1010") not in sent
    [found] = turns(client, started)
    assert (found["status"], found["answer"], found["model_calls"]) == (
        "done",
        ANSWER.text,
        2,
    )


def test_sign_off_run_again_after_the_app_paid_counts_it_done(client, model):
    started, _ = waiting_on_a_card(client, model)
    taken = answer_card(client, started, "sign_off")
    assert client.post("/api/claims/CLM-1010/sign-off").status_code == 200
    model(ANSWER)
    carry_on(started, taken)
    [_, result] = steps(client, started)
    assert result["status"] == "done"
    claim = client.get("/api/claims/CLM-1010").json()
    assert claim["payment"]["amount"] == 1350.0
    assert turns(client, started)[-1]["status"] == "done"


def test_cancel_signs_nothing_off_and_answers_in_code(client, model, requests):
    started, _ = waiting_on_a_card(client, model)
    then = model()
    seen = len(requests)
    carry_on(started, answer_card(client, started, "cancel"))
    assert then.prompts == []
    assert all("sign-off" not in r.url.path for r in requests[seen:])
    [found] = turns(client, started)
    assert (found["status"], found["answer"]) == (
        "done",
        "I haven't signed off CLM-1010. What would you like to do instead?",
    )
    assert client.get("/api/claims/CLM-1010").json()["payment"] is None


def test_a_cancel_the_app_made_because_the_claim_changed_says_so(client, model):
    started, _ = waiting_on_a_card(client, model)
    note = {"note": "Check the hotel receipt."}
    assert client.post("/api/claims/CLM-1010/send-back", json=note).status_code == 200
    then = model()
    taken = answer_card(client, started, "sign_off")
    assert (taken["answer"], taken["changed"]) == ("cancel", True)
    carry_on(started, taken)
    assert then.prompts == []
    assert turns(client, started)[-1]["answer"] == (
        "The claim changed since the card was shown, so I canceled this sign-off "
        "without making a payment. Please ask again."
    )


def test_a_sign_off_the_app_refuses_after_the_answer_is_a_refused_card(client, model):
    started, _ = waiting_on_a_card(client, model)
    taken = answer_card(client, started, "sign_off")
    note = {"note": "Check the hotel receipt."}
    assert client.post("/api/claims/CLM-1010/send-back", json=note).status_code == 200
    then = model(ANSWER)
    carry_on(started, taken)
    [_, result] = steps(client, started)
    words = "Claim CLM-1010 is sent_back, not waiting_for_sign_off"
    assert (result["status"], result["content"]) == ("refused", words)
    given = then.prompts[0][-1]
    assert isinstance(given, ToolMessage)
    assert (given.text, given.status) == (words, "error")
    assert turns(client, started)[-1]["status"] == "done"


def signing_off(claim_id, call_id):
    """A reply asking to sign one claim off, with its own call id."""
    args = {"claim_id": claim_id}
    tool_calls = [{"name": "sign_off_claim", "args": args, "id": call_id}]
    return AIMessage("", tool_calls=tool_calls)


def test_one_sign_off_a_turn(client, model):
    started, _ = waiting_on_a_card(client, model)
    hold(client, "CLM-1011", 1200.0)
    model(signing_off("CLM-1011", "c-2"), ANSWER)
    carry_on(started, answer_card(client, started, "sign_off"))
    found = turns(client, started)[-1]
    assert found["status"] == "done"
    results = [s["content"] for s in found["steps"] if s["kind"] == "tool_result"]
    assert [r["status"] for r in results] == ["done", "refused"]
    assert results[1]["content"] == (
        "One sign-off a turn. Please ask me again for the next one."
    )
    claim = client.get("/api/claims/CLM-1011").json()
    assert (claim["status"], claim["payment"]) == ("waiting_for_sign_off", None)
    model(signing_off("CLM-1011", "c-3"))
    follow_up(client, started, "Now sign off CLM-1011.")
    assert turns(client, started)[-1]["status"] == "waiting"


def an_evaluation_copy(client):
    """A copy of a tiny evaluation's claim, the first of its claims."""
    body = {"n": 1, "eval_set": "evaluation", "tiny": True}
    run_id = client.post("/api/evaluations", json=body).json()["run_id"]
    return client.get(f"/api/runs/{run_id}").json()["claims"][0]["claim_id"]


@pytest.mark.parametrize(
    "case",
    [
        (
            MARCUS,
            {"claim_id": "CLM-1010"},
            "Marcus Oyelaran can't sign off payouts over the limit",
        ),
        (
            DANA,
            {"claim_id": "CLM-1001"},
            "Claim CLM-1001 is waiting, not waiting_for_sign_off",
        ),
        (DANA, "a copy", "is a copy for an evaluation, which nobody signs off"),
        (DANA, {}, "Name the claim to sign off by its id, such as CLM-1008"),
        (DANA, {"claim_id": "CLM-9999"}, "Claim CLM-9999 not found"),
    ],
)
def test_a_sign_off_that_cant_go_ahead_gets_no_pause(client, model, requests, case):
    """Each case is who asks, the sign-off's arguments and the refusal's words."""
    email, args, words = case
    if args == "a copy":
        args = {"claim_id": an_evaluation_copy(client)}
    hold(client)
    stub = model(call("sign_off_claim", **args), ANSWER)
    started = take(client, "Sign it off.", email)
    called, result = steps(client, started)
    assert (called["tool"], called["kind"]) == ("sign_off_claim", "action")
    assert result["status"] == "refused"
    assert words in result["content"]
    assert words in stub.prompts[1][-1].text
    assert turns(client, started)[-1]["status"] == "done"
    assert paused(started["conversation_id"]) == ()
    assert all("sign-off" not in r.url.path for r in requests)


def test_a_sign_off_among_other_calls_is_refused_back_to_the_model(client, model):
    hold(client)
    model(
        asking(
            ("get_claim", {"claim_id": "CLM-1010"}),
            ("sign_off_claim", {"claim_id": "CLM-1010"}),
        ),
        ANSWER,
    )
    started = take(client, "Check and sign off CLM-1010.")
    results = steps(client, started, "tool_result")
    assert [r["status"] for r in results] == ["done", "refused"]
    assert results[1]["content"] == "Ask for a sign-off on its own"
    assert turns(client, started)[-1]["status"] == "done"
    assert paused(started["conversation_id"]) == ()
    assert client.get("/api/claims/CLM-1010").json()["payment"] is None


def test_an_answer_on_a_thread_with_no_pause_fails_the_turn(client, model, requests):
    started, _ = waiting_on_a_card(client, model)
    harness.memory.cache_clear()
    seen = len(requests)
    carry_on(started, answer_card(client, started, "sign_off"))
    [found] = turns(client, started)
    assert (found["status"], found["error"]) == ("failed", "No confirmation is waiting")
    assert all("sign-off" not in r.url.path for r in requests[seen:])


def play_out_evaluation(client, run_id):
    """Work every copy in an evaluation as the claim agent, approving each for
    $100, and finish it."""
    copies = client.get(f"/api/runs/{run_id}").json()["claims"]
    for copy in copies:
        start(client, copy["claim_id"], run_id)
        decide(client, copy["claim_id"], payout=100.0)
    assert client.post(f"/api/runs/{run_id}/finish").status_code == 200


def latest_evaluation(client):
    return client.get("/api/evaluations").json()[0]


def checking(model, monkeypatch, meanwhile=None):
    """A stub that asks to check the success criteria, and the wait's stand-in."""
    if meanwhile:
        monkeypatch.setattr(copilot_tools, "sleep", meanwhile)
    return model(call("check_success_criteria"))


def objective(client):
    return client.get("/api/settings").json()["values"]["objectives"]["accuracy"]


def payouts(client):
    return client.get("/api/payments/over-limit").json()


def test_check_success_criteria_answers_with_the_codes_table(
    client, model, monkeypatch
):
    def meanwhile(seconds):
        play_out_evaluation(client, latest_evaluation(client)["run_id"])

    stub = checking(model, monkeypatch, meanwhile)
    started = take(client, "Are we meeting the success criteria we agreed?")
    evaluation = latest_evaluation(client)
    assert (evaluation["eval_set"], evaluation["tiny"], evaluation["n"]) == (
        "held_out",
        False,
        25,
    )
    measures = evaluation["scores"]
    expected = criteria.report(measures, "", objective(client), payouts(client))
    [found] = turns(client, started)
    assert (found["status"], found["answer"]) == ("done", expected)
    assert len(stub.prompts) == 1
    [called] = steps(client, started, "tool_call")
    assert (called["tool"], called["kind"]) == ("check_success_criteria", "action")
    model(call("get_settings"), ANSWER)
    follow_up(client, started, "What's our accuracy objective?")
    assert turns(client, started)[-1]["answer"] == ANSWER.text


def stopped(client):
    def meanwhile(seconds):
        run_id = latest_evaluation(client)["run_id"]
        reason = {"reason": "The claim agent stopped answering"}
        client.post(f"/api/runs/{run_id}/stop", json=reason)

    return meanwhile


def test_with_the_evaluation_stopped_there_are_no_figures_for_the_first_two(
    client, model, monkeypatch
):
    checking(model, monkeypatch, stopped(client))
    started = take(client, "Are we meeting the success criteria?")
    why = "The evaluation stopped: The claim agent stopped answering"
    expected = criteria.report(None, why, objective(client), payouts(client))
    assert turns(client, started)[-1]["answer"] == expected


def test_with_the_evaluation_refused_at_its_start_there_are_no_figures(
    client, model, monkeypatch
):
    running_dispatch(client)
    checking(model, monkeypatch)
    started = take(client, "Are we meeting the success criteria?")
    why = "Our app refused to start the evaluation: A dispatch is running"
    expected = criteria.report(None, why, objective(client), payouts(client))
    assert turns(client, started)[-1]["answer"] == expected


def test_with_the_evaluation_still_going_there_are_no_figures(
    client, model, monkeypatch
):
    monkeypatch.setattr(copilot_tools, "WAIT_SECONDS", 0)
    checking(model, monkeypatch)
    started = take(client, "Are we meeting the success criteria?")
    why = "The evaluation is still going. Follow it on the Scoreboard."
    expected = criteria.report(None, why, objective(client), payouts(client))
    assert turns(client, started)[-1]["answer"] == expected


def test_with_the_evaluation_failed_there_are_no_figures(client, model, monkeypatch):
    def unavailable(sign_in, run_id):
        response = httpx.Response(
            503,
            json={"detail": "The database is unavailable"},
            request=httpx.Request("GET", f"http://backend/api/runs/{run_id}"),
        )
        raise httpx.HTTPStatusError("503", request=response.request, response=response)

    monkeypatch.setattr(copilot_api, "get_run", unavailable)
    checking(model, monkeypatch)
    started = take(client, "Are we meeting the success criteria?")
    why = "The evaluation failed: The database is unavailable"
    expected = criteria.report(None, why, objective(client), payouts(client))
    assert turns(client, started)[-1]["answer"] == expected
