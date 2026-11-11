# Plan: a swarm of claim agents and a scoreboard

SIDENOTE: For consistency with the course, please read `labs/week2day4.ipynb` and build the dispatcher in the same style as the lab. Where the lab and this brief differ, follow the brief. Include this sidenote in your plan too.

This plan builds `docs/SWARM.md` on top of durable state, in six phases. Each phase leaves `npm run check` green and is committed before the next one starts.

When it's done, a handler starts a dispatch from the queue page with N claim agents at once. A dispatcher with no model, a LangGraph graph like the lab's, lists the claims in progress and waiting, oldest submitted first, and fans them out to the claim agent, which works each claim on its own thread as today. Rate limits and timeouts wait and carry on, a failed claim gets one more try in the same dispatch, and nothing stops the dispatch. Every model call's tokens and cost, and every stretch of work on a claim, are recorded with their run. A handler also starts evaluations on copies of the labelled claims, and the Scoreboard page scores them with the measures from the labs. The queue agent and its to-do list are gone, and the agent runs on GPT-6 Luna by default.

## Design

### Who does what

| Layer | What it owns |
| --- | --- |
| Backend | The rules, as today, and our records: the runs and their claims, the cost of each model call and the time of each stretch of work, the answer key and the scores. It says which claims a run works, builds a dispatch's summary and scores an evaluation |
| Dispatcher (`agent/dispatcher.py`) | The order of a run's work, with no model: list the claims, fan out with N at a time, wait out rate limits and timeouts, try a failed claim once more, leave what's left for the next dispatch |
| Agent's service (`agent/service.py`) | Starting a dispatch or an evaluation, one at a time, and picking a claim back up after a sign-off |
| Claim agent | One claim, as today. Its graph, tools and instructions don't change, apart from recording cost and the default model |

### Where this differs from the lab

The dispatcher keeps the lab's shape: a `TypedDict` state whose results list has the `operator.add` reducer, a `list_claims` node, a `fan_out` edge that returns one `Send("work_claim", claim_id)` per claim, a `work_claim` worker with a `RetryPolicy`, `max_concurrency` set to N in the config, and a `finish_run` node that LangGraph runs once after every worker, as in the lab's challenge. Where the brief or the product differs:

- Each claim keeps its own thread and saves its own progress, as the lab's last note explains. The dispatcher has no checkpointer: a claim can wait days for a sign-off, and the next dispatch finishes what a stopped one left.
- `list_claims` asks the backend for the claims to work, rather than taking every claim in a file.
- The worker doesn't run the agent itself. It calls `claim.work(claim_id, run_id)`, which starts a waiting claim or carries on one in progress, records its steps and reports in a line, as today.
- The worker's `RetryPolicy` retries only LangChain's `ModelRateLimitError` and `ModelTimeoutError`, and the retry carries the claim on from its last saved step rather than working it again from the start. The lab's `RetryPolicy(max_attempts=3)` retries every error. When the retries run out, the worker leaves the claim in progress (see "Where LangGraph falls short of the brief").
- A claim that fails with any other error goes back to the queue, and the worker works it once more straight away. The lab has no such step.
- The model client keeps no retries of its own (`max_retries=0`), where the lab has 5: the claim graph's `agent` node retries provider errors 3 times, as today.
- Each model call's cost is recorded in the backend as it happens, from the same `token_usage["cost"]` the lab sums, and the backend scores an evaluation from its records, with the lab's measures, rather than pandas in a notebook.
- Langfuse keeps one session per claim, tagged with the run's id, rather than one trace for the whole run named with `run_name`.

### Where our build differs from the brief's notes

The brief was written against Ed's build. Following its intent here:

- **The one function the dispatcher calls** is `claim.work` in `agent/claim.py`, not a function in the harness. In our build, working a claim (starting it, recording its steps, failing it and its line) is `claim.py`'s job (`docs/CODE_STANDARDS.md`, rule 9), and `claim.py` already imports the harness to run the graph, so the harness can't call back into it. It is still the only place the dispatcher touches the claim agent.
- **The to-do list** is `update_todos` and a `todos` column on `runs` here, not `write_todos` and a table. The reshaped `runs` table has no such column, so `npm run seed` drops it with the old table. Its end-to-end test is "the queue page follows a run" in `e2e/agent.spec.ts`.
- **`e2e/run.spec.ts`** is that same test in `e2e/agent.spec.ts`.
- **Rules 10 and 13 of `docs/CODE_STANDARDS.md`** are our rule 9 (the agent's parts) and rule 8 (the backend reaches the service only through `backend/agent_service.py`).
- **The five-claim cap in `docs/PROCESS.md`** isn't in ours: it was in the durable plan's criteria. `docs/PROCESS.md` gains a rule for live runs instead.

### Where LangGraph falls short of the brief

The brief has the worker's `error_handler` leave a claim in progress once its retries run out. In LangGraph 1.2.12, the version in `uv.lock`, that works for a worker running alone but not beside others. A scratch graph with three workers fanned out by `Send`, one of them always failing, showed it: with one worker, the handler took the error and `invoke` returned; with three, `invoke` raised the handled error anyway. LangGraph's runner marks a handled error in `SKIP_RERAISE_SET` (`langgraph/pregel/_runner.py`), but the error still comes back out of a fan-out. A test with one claim would pass, and a real dispatch would stop.

So `work_claim` keeps the `RetryPolicy` for the waits and the tries, and settles the last try itself:

- It catches what `claim.work` raises. A rate limit or a timeout before the last try (`runtime.execution_info.node_attempt < RETRY.max_attempts`) is raised again, and the `RetryPolicy` waits and runs `work_claim` again, which carries the claim on.
- On the last try, and for any other error, it adds the line `CLM-1004  left for the next dispatch: ModelRateLimitError: ...` and logs it. The claim stays as it is, in progress for a rate limit or a timeout, and the dispatch goes on.
- The same scratch graph showed this works with three workers: the failing one tried three times, the other two done, and the node after them run once.
- A test records LangGraph's behavior with `error_handler` and two workers, so we notice when a release fixes it and can move to `error_handler` as the brief intends.

### A run, from the dashboard to the claims

```mermaid
sequenceDiagram
    participant D as Dashboard
    participant B as Backend
    participant S as Agent's service
    participant G as Dispatcher
    D->>B: start_dispatch {n}
    B->>S: POST /dispatches {n} (backend/agent_service.py)
    S-->>B: 202 {run_id}, or 409 while a run is going
    B-->>D: 202, 409, or 503 when the service isn't running
    S->>B: open_dispatch (in the background)
    S->>G: dispatch(run_id, n)
    G->>B: list_claims_to_work, then record_run_claims
    G->>G: work_claim x N at once, claim.work(claim_id, run_id)
    G->>B: finish_run, which builds the summary
```

The backend writes nothing before it asks the service, so a refused start leaves no trace. The service answers at once and does the rest in a FastAPI background task, as `resume_claim` does today. An evaluation goes the same way with `start_evaluation {n, eval_set, tiny}` and `open_evaluation`, which makes its copies.

### The dispatcher

```mermaid
graph TD
    START --> list_claims
    list_claims -.->|one Send per claim| work_claim
    list_claims -.->|no claims| finish_run
    work_claim --> finish_run
    finish_run --> END
```

- **State** (`Dispatch`): `claims`, the ids to work, and `lines`, each claim's line, with `operator.add`, as the lab's `results`.
- **Context** (`DispatchContext`, through `context_schema`): `run_id`; `resuming`, the set of claims the agent's service is resuming after a sign-off; and `work`, the one function to the claim agent, `claim.work` with the model bound by the service, so the tests give it a stub model.
- **`list_claims`**: the backend's `list_claims_to_work(run_id)`, less any claim in `resuming`. For a dispatch, that's the queue's claims in progress and waiting, which it records with the dispatch through `record_run_claims`; for an evaluation, its waiting copies, which the backend recorded when it made them. Oldest submitted first.
- **`fan_out`**: one `Send("work_claim", claim_id)` per claim, or `finish_run` when there are none.
- **`work_claim(claim_id, runtime)`**: calls `work(claim_id, run_id)` and adds its line. If the claim is back to `waiting` afterwards, it failed on its first attempt and went back to the queue, so the worker calls `work` once more, which starts a new attempt. A claim that fails again is left for a handler by the backend, as today. Its `retry_policy` is `RETRY = RetryPolicy(retry_on=TRANSIENT, initial_interval=10, max_attempts=3)`, waits of about 10 and 20 seconds, and it settles its last try itself, as "Where LangGraph falls short of the brief" says. `TRANSIENT` is `(ModelRateLimitError, ModelTimeoutError)`, named once in the harness. `langchain_openai` raises them as `OpenAIRateLimitError` and `OpenAITimeoutError`, which are also `OpenAIError`, so the `agent` node's own 3 retries come first.
- **`finish_run`**: calls the backend's `finish_run`, once every worker is done.
- **`dispatch(run_id, n, resuming, work)`**: runs the graph, compiled once per process, with `{"max_concurrency": n}` and the context. It returns the lines, which the service logs.

### One claim: `claim.work`

`work(claim_id, run_id)` is the one way in to the claim agent, for the dispatcher's worker, the service's `resume_claim` and `uv run -m agent CLM-1001`, the last two with no run:

- A waiting claim: `start_claim` on a new thread, in the run, as `work_claim` does today.
- A claim in progress: carried on on its thread as the same attempt, as `carry_on` does today, with its cost and time recorded with the run.
- Anything else: the backend refuses to start it, and the line says why.

`report`, which runs the graph for both, changes in three ways:

- It lets `ModelRateLimitError` and `ModelTimeoutError` through without failing the claim, so the worker's retry carries it on. Every other error fails a claim without a decision, as today.
- It times the stretch of work and records it with `record_work_time`, in a `finally`, so a stretch that ends in an error counts too.
- A copy that stops at its sign-off is finished for its evaluation: `report` clears its thread with `harness.clear_progress(thread_id)` (the saver's `delete_thread`).

### Cost and time

- **Model calls.** After each reply, the claim graph's `agent` node records it with `record_model_call`: the claim, the run (from `ClaimContext`, which gains `run_id`), the model, `prompt_tokens`, `completion_tokens` and `cost`, from OpenRouter's usage in `reply.response_metadata["token_usage"]` and its `model_name`. The lab read the same `cost` there.
- **Time.** Each stretch of work on a claim, from its start or a carry-on to its decision, payment, pause for a sign-off or failure, is one record with its run, its start and its seconds. The wait for a sign-off falls between two stretches, so it never counts. A stretch cut off by a kill records no time; its model calls are already recorded.
- **With their run.** A record carries the run it happened in, or none: the service's carry-on after a sign-off and `uv run -m agent CLM-1001` have no run. A run's cost is the sum of its model calls, failed attempts and retries included. A claim's time in a run is the sum of its stretches in that run. A run's time is from its start to its finish.

### Saving progress: a saver for each claim run

- LangGraph's `PostgresSaver` holds a `threading.Lock` around every read and write (`self.lock` in `langgraph/checkpoint/postgres/__init__.py`), so one saver shared by 25 claim agents would make them take turns.
- `harness.pool()`, cached, is the process's `ConnectionPool` of at most 4, as today, and runs the saver's `setup()` once.
- `harness.checkpointer()` returns a new `PostgresSaver(pool())` for each claim run when `DATABASE_URL` is set, and the process's one `InMemorySaver` otherwise.
- The claim graph is compiled once per process, with no saver, and each claim run uses `claim_graph().copy(update={"checkpointer": checkpointer()})`.
- The claim agents of a process share the pool's 4 connections and wait for one rather than fail: the pool gets `timeout=120`, where psycopg_pool's default gives up after 30 seconds. The backend's SQLAlchemy engine gets `pool_timeout=120` too, with its pool of 4 and no overflow, since 25 claim agents send it requests at once.

| Process | Pool | At most |
| --- | --- | --- |
| The backend | SQLAlchemy | 4 |
| The agent's service, with every claim agent of a dispatch | the claim graph's | 4 |
| `uv run -m agent CLM-1001` | the claim graph's | 4 |

During a dispatch that's 8, and 9 with Supabase's `pg_net`.

### Runs: dispatches and evaluations

`runs` is reshaped: `run_no`, `run_id`, `kind` (`dispatch` or `evaluation`), `n`, `model`, `reasoning_effort` (`low`, or `none` for a model in `MODEL_NAME`), `eval_set` and `tiny` (for an evaluation, Phase 4), `status` (`running`, `finished` or `stopped`), `started_at`, `finished_at`, and `summary`, a finished dispatch's summary. `cap` and `todos` go.

- **A run's claims** are in a new table, `run_claims` (`run_id`, `claim_id`, `position`), in the order the run works them: the dispatcher records a dispatch's claims with `record_run_claims` when it lists them, and `open_evaluation` records the copies it makes. A claim can belong to several runs: a claim carried on by a new dispatch stays among the claims of the stopped one. In a run, each claim shows the start of its first stretch, its seconds and its model cost in that run.
- **The summary** of a dispatch is built by the backend when it finishes, from its claims as they stand then, with no model, and kept on the run, so it says what the dispatch left even after later sign-offs: `{approved, declined, referred, waiting_for_sign_off: [{claim_id, payout}], left_for_handler: [claim_id], unfinished: [claim_id]}`. Each claim counts once: an approval held for sign-off counts as approved, and a claim in progress or back in the queue is unfinished, for the next dispatch. The dashboard writes it in sentences.
- **One at a time.** The service holds a `threading.Lock` from the start request to the end of the run, however it ends, so a second start gets 409 "A dispatch or evaluation is already running". Only the service starts runs, so the lock is enough.
- **Stopped runs.** When the service starts, its lifespan calls `stop_runs`, which marks every run still `running` as `stopped`. A run whose dispatcher itself fails, as when the backend can't be reached, is marked stopped by the service's background task, which logs the error. `npm run dev` starts the service and the backend together, so the agent's client retries a refused connection (`httpx.HTTPTransport(retries=5)`, about 7 seconds of backoff) rather than fail while the backend comes up.
- **A claim being resumed.** The service keeps the ids of the claims it is carrying on after a sign-off in a set, from `resume_claim` until the carry-on ends, and passes the set to the dispatcher, whose `list_claims` skips them. A claim is held at its sign-off when a dispatch lists the claims, so it can't be listed and then resumed.

### Evaluations

- **The answer key.** Seeding stores the held-out claims in `held_out_claims`, with the columns of a claim's record, and the handlers' decisions of both sets in `handler_decisions`: `claim_id`, `eval_set`, `decision`, `payout` and `tiny`. Only seeding and the evaluations' operations read them; no claim operation does.
- **Copies.** `open_evaluation` creates the run and a copy of each claim of the set, all of it or its five `tiny` claims: a new row in `claims` with the id `<claim id>-E<run_no>`, such as `CLM-1104-E7`, `copy_of` the original id, `waiting`, no thread and no attempts, recorded with the run in `run_claims`. The evaluation set's copies take the queue's claims' records (never their status or decision), and the held-out set's come from `held_out_claims`.
- **Kept apart.** `list_claims`, the queue, leaves copies out. `list_claims_to_work` gives a dispatch only the queue's claims, and an evaluation only its copies. `sign_off_claim` refuses a copy with 409, and a copy's page has no sign-off form and names the claim it copies.
- **Held approvals.** A copy approved over the limit stops at `wait_for_sign_off` as `waiting_for_sign_off`. Its stretch ends, `claim.work` clears its thread, and its approval is scored.
- **Records.** The run records the set, `tiny`, N, the model and the reasoning effort. Each copy holds the agent's decision, payout and reason, and its cost and time are in its records with the run. The service never asks for the answer key.

### Scores

`backend/scores.py` holds the lab's measures as pure functions, and `backend/evaluations.py` reads the records and scores them.

- The agent's answer on a copy is its decision and payout, or a referral of $0 when it has none.
- `decision_accuracy`: the share whose decision matches the handler's.
- `accuracy`: the share whose decision matches and whose payout is within a dollar.
- `cost_of_mistakes`, as the lab's `mistake_cost`: the difference on a right approval of the wrong amount, $1,500 for a wrongful decline, the agent's payout for a wrongful approval, paid or not, and $50 for a needless referral.
- `straight_through`: the share not referred.
- `cost_per_claim`: the run's model cost over its claims. `seconds_per_claim`: the mean of each claim's time in the run. `seconds`: the whole run, for a finished run.

### API

Every operation keeps the rules in `docs/TECH_STACK.md`: an `operation_id`, a one-line docstring and no optional inputs. `run_id` in `start_claim`, `record_model_call` and `record_work_time` is required and may be null.

| Operation | Route | Called by | What it does |
| --- | --- | --- | --- |
| `record_model_call` | `POST /api/claims/{claim_id}/model-calls` | claim graph | New. `{run_id, model, prompt_tokens, completion_tokens, cost}` |
| `record_work_time` | `POST /api/claims/{claim_id}/work-times` | `claim.work` | New. `{run_id, started_at, seconds}` |
| `start_dispatch` | `POST /api/dispatches` | dashboard | New. `{n}`, 1 to 25. Asks the agent's service and returns its 202 `{run_id}`; its 409 as 409; 503 "The agent's service isn't running." |
| `get_latest_dispatch` | `GET /api/dispatches/latest` | dashboard | Replaces `get_latest_run`. The latest dispatch as `get_run` gives it, or null |
| `open_dispatch` | `POST /api/runs/dispatches` | service | New. `{run_id, n, model, reasoning_effort}`, `running` |
| `get_run` | `GET /api/runs/{run_id}` | service, dashboard | The run with its claims in order (id, status, decision, payout, and the start of its first stretch, its seconds and its model cost in this run), its model cost, its seconds once finished, and a dispatch's summary once finished |
| `list_claims_to_work` | `GET /api/runs/{run_id}/claims-to-work` | dispatcher | New. The ids, oldest submitted first: a dispatch's queue claims in progress and waiting, or an evaluation's waiting copies |
| `record_run_claims` | `PUT /api/runs/{run_id}/claims` | dispatcher | New. `{claim_ids}`. Records a running dispatch's claims in order |
| `finish_run` | `POST /api/runs/{run_id}/finish` | dispatcher | No body now. A running run becomes `finished`, and a dispatch gets its summary; any other run gets 409 |
| `stop_runs` | `POST /api/runs/stop` | service | New. Every running run becomes `stopped` |
| `start_claim` | `POST /api/claims/{claim_id}/start` | `claim.work` | No cap. `run_id` may be null |
| `start_evaluation` | `POST /api/evaluations` | dashboard | New. `{n, eval_set, tiny}`, `eval_set` `evaluation` or `held_out`. Asks the service, as `start_dispatch` |
| `open_evaluation` | `POST /api/runs/evaluations` | service | New. `{run_id, n, eval_set, tiny, model, reasoning_effort}`. Creates the run and its copies |
| `list_evaluations` | `GET /api/evaluations` | dashboard | New. Newest first, each with its scores |
| `get_evaluation` | `GET /api/evaluations/{run_id}` | dashboard | New. Its scores, and each copy with the handler's decision and payout beside the agent's, whether it's right, its mistake cost, cost and time |
| `list_claims` | `GET /api/claims` | dashboard, agent | Leaves copies out |
| `get_claim` | `GET /api/claims/{claim_id}` | dashboard, agent | Gains `copy_of` |
| `sign_off_claim` | `POST /api/claims/{claim_id}/sign-off` | dashboard | Refuses a copy with 409 |
| `get_instructions` | `GET /api/instructions` | dashboard, agent | `claim` only |

Gone: `start_run`, `get_latest_run` and `update_todos`.

The agent's service gains `start_dispatch` (`POST /dispatches`, `{n}`) and `start_evaluation` (`POST /evaluations`, `{n, eval_set, tiny}`), each answering 202 `{run_id}` at once or 409 while a run is going. `resume_claim` stays.

### The code

`agent/`:

- `api.py`: the new operations; `start_run`, `get_latest_run`, `update_todos` and `Todo` go. The client retries a refused connection.
- `tools.py`: the claim agent's tools only. `RunContext`, `list_claims`, `update_todos`, `work_claim` and `QUEUE_TOOLS` go.
- `harness.py`: `DEFAULT_MODEL = "openai/gpt-6-luna"` and `model_settings()`, the model's name and reasoning effort for the run's record; `TRANSIENT`; the `agent` node records each model call; `ClaimContext.run_id`; `pool()` with `timeout=120`, `checkpointer()` and the claim graph copied with a saver per run; `langfuse_tags` with the run's id in the claim graph's metadata, when there is a run; `clear_progress(thread_id)`. The queue agent, its middleware and `STEPS_PER_CLAIM` go.
- `claim.py`: `work(claim_id, run_id)`, and `report` as above.
- `dispatcher.py`: new, the fifth part. The dispatcher's graph, `RETRY` and `dispatch`. It imports nothing from `claim.py`: the claim agent comes through its context's `work`.
- `service.py`: `start_dispatch`, `start_evaluation`, the lock, the `resuming` set, the lifespan that stops old runs, and the background task that binds `claim.work` to the model, opens the run, dispatches it, and marks it stopped if the dispatcher fails.
- `__main__.py`: `uv run -m agent CLM-1001` works one claim with `claim.work` and no run. Without a claim id, argparse refuses.
- `queue.py`: goes.

`backend/`:

- `tables.py`: `runs` reshaped; `claims` gains `copy_of`; `run_claims`, `model_calls`, `work_times`, `held_out_claims` and `handler_decisions` are new.
- `db.py`: the engine waits up to 120 seconds for a connection (`pool_timeout=120`).
- `runs.py`: what dispatches and evaluations share, and dispatches: `start_dispatch`, `get_latest_dispatch`, `open_dispatch`, `get_run`, `list_claims_to_work`, `record_run_claims`, `finish_run` with the summary, and `stop_runs`.
- `evaluations.py`: new. `start_evaluation`, `open_evaluation` with its copies, `list_evaluations` and `get_evaluation`.
- `scores.py`: new, pure.
- `usage.py`: new. `record_model_call` and `record_work_time`, and the totals of a run's cost and a claim's time.
- `workflow.py`: `start_claim` without the cap, and `sign_off_claim` refusing a copy.
- `claims.py`: `list_claims` leaves copies out.
- `agent_service.py`: `start_dispatch` and `start_evaluation`, which relay the service's answer, its 409, or 503 when it can't be reached.
- `seed.py`: the held-out claims and the handlers' decisions. The brief opens `data/evals/` for this.
- `models.py`: the new bodies; `StartRun`, `Todo`, `Todos` and `FinishRun` go.
- `documents.py` and `instructions/`: `queue.md` goes, and `get_instructions` serves `claim`.

`dashboard/src/`:

- `api.ts`: the new types and paths, and one `post()` that `signOff`, `startDispatch` and `startEvaluation` share.
- `RunPanel.tsx`: the latest dispatch, with the start form (claim agents at once, 1 to 25, 3 to start with), its status, N, model cost and time, its claims with where each stands, and its summary once finished.
- `ScoreboardPage.tsx` (`/scoreboard`): the start form (the set, all of it or its five tiny claims, N) and the evaluations, newest first, with every measure.
- `EvaluationPage.tsx` (`/scoreboard/:runId`): the measures and the claims, the handler's decision and payout beside the agent's, misses marked, each claim linked to its page.
- `components.tsx`: the claim agents field the two start forms share, and a run status badge.
- `format.ts`: percentages, model cost to four decimal places, and seconds.
- `DecisionPanel.tsx` and `ClaimPage.tsx`: no sign-off form on a copy, which names the claim it copies.
- `InstructionsPage.tsx`: the claim agent's instructions. `App.tsx`: Queue, Scoreboard and Instructions in the header.

`e2e/`: the stand-in for the agent's service also records request bodies and answers 202 `{"run_id": "stand-in"}`. Every test that needs it stays in `agent.spec.ts`, since only one file can listen on port 8003. `scoreboard.spec.ts` is new.

### Tests

- Tests never call a model or reach the network, as today. The stub models reply as OpenRouter does, with `token_usage` (`cost` included) and `model_name` in the reply's metadata.
- A rate limit or a timeout is the stub raising `langchain_openai`'s `OpenAIRateLimitError` or `OpenAITimeoutError`. An autouse fixture in `agent/tests/conftest.py` replaces `dispatcher.RETRY` with `RETRY._replace(initial_interval=0, jitter=False)`, which keeps its three attempts and its `retry_on`, and rebuilds the dispatcher's graph, as it does for the `agent` node. One test checks the real policy.
- A test records LangGraph's behavior: a graph whose worker has an `error_handler` and fails beside another worker raises from `invoke` after the handler has run.
- "N at once" is a stub that counts the claims inside it at once, under a lock, and sleeps briefly on each call.
- The service's tests run it in process with its background tasks, against the backend in process, as `resume_claim`'s do. A second start is checked while a stub holds the first run on a `threading.Event`.

### How the criteria are checked

Phases 1 to 5 are checked with the tests, and with curl and the browser against `npm run dev` on Supabase, after `npm run seed` whenever the tables change. None of them runs the real model. The browser is the Playwright MCP server at `http://localhost:5173`, Supabase is checked with its MCP server, read-only, and Langfuse through its API. "With `.env` moved away" means `.env` renamed for the run and put back after. The live runs with the real model are all in Phase 6, after one `npm run seed`, and are only the runs the brief lists.

## Phase 1: The default model, and cost and time

Make GPT-6 Luna the default. Add `model_calls` and `work_times`, `record_model_call` and `record_work_time`. The `agent` node records each model call, and `report` each stretch of work, with the claim's run as today (`work_claim`'s run, and none for `carry_on`).

- [x] pytest: `model()` is `openai/gpt-6-luna` with reasoning effort `low` without `MODEL_NAME`, and the named model with no reasoning effort with it; `model_settings()` gives `("openai/gpt-6-luna", "low")` and `("<the name>", "none")`
- [x] `grep -rni deepseek agent backend dashboard/src` finds nothing
- [x] Backend pytest: `record_model_call` and `record_work_time` store a record with a run and one with `run_id` null; an unknown claim or run returns 404, and a body without `run_id` returns 422
- [x] The OpenAPI rules test passes with the two new operations
- [x] Stub model test: working `CLM-1001` in a run records one model call per reply, with its model, tokens, cost and the run, and one stretch of work with the run
- [x] Stub model test: a claim that finishes without a decision records its model calls and its stretch with its run, as a decided one does
- [x] Stub model test: `CLM-1003` worked to its pause records one stretch with its run. After a wait of one second, the sign-off's carry-on records a second stretch with no run. The claim's two stretches add up to less than the wait
- [x] After `npm run seed`, Supabase MCP `list_tables` shows `model_calls` and `work_times` in `undercover`
- [x] `npm run check` passes, and passes with `.env` moved away

## Phase 2: The dispatcher in place of the queue agent

Reshape `runs`, add `run_claims`, and add `open_dispatch`, `get_run`'s claims and cost, `list_claims_to_work`, `record_run_claims`, `finish_run` with the summary, `get_latest_dispatch`, and `start_claim` without the cap. Build `claim.work` and the dispatcher, a saver per claim run with the pools' 120-second waits, the Langfuse tags and the `resuming` set. Remove the queue agent, its middleware, `queue.md`, the to-do list and `uv run -m agent` without a claim id. The run panel shows the latest dispatch, read only, and the instructions page the claim agent's instructions.

- [x] A pytest test checks the dispatcher's nodes, `list_claims`, `work_claim` and `finish_run`, and its edges against the design, and that `work_claim` has the real `RETRY`: three attempts on `TRANSIENT`, waiting 10 seconds first
- [x] pytest: in the tests the dispatcher's `RETRY` has `initial_interval` 0 and `jitter` off, with its three attempts, and `uv run pytest agent -q --durations=5` lists no dispatcher or service test taking a second or more
- [x] A test records LangGraph's behavior: a graph whose worker has an `error_handler` and fails beside another worker raises from `invoke` after the handler has run
- [x] Backend pytest: `list_claims_to_work` gives a dispatch the queue's claims in progress and waiting, oldest submitted first, and none decided, waiting for a sign-off or left for a handler. `record_run_claims` keeps their order, and needs a running dispatch (404, 409) and known claims (404)
- [x] Stub model test: a dispatch of six claims at N=2 decides all six, with never more than two in the claim agent at once and two at some point
- [x] Stub model test: a dispatch carries on a claim left in progress, on its thread, with `attempts` unchanged and one decision. The claim is among the new dispatch's claims and still among the stopped one's
- [x] Stub model test: a claim in progress that is in `resuming` is skipped and stays as it was
- [x] Stub model test: the stub raises a rate limit on every try of the `agent` node, once, then replies. The worker's retry carries the claim on: same thread, `attempts` 0, one decision, no `error` step, both stretches with the dispatch, and the dispatch's other claims are decided
- [x] Stub model test: the stub always rate-limits one claim. The worker tries it three times, in under a second with the waits at zero, then the claim stays `in_progress` with no `error` step and its line is `CLM-…  left for the next dispatch: ModelRateLimitError: …`, while the other claims are decided and the dispatch finishes. The same holds for a timeout. The next dispatch carries the claim on as the same attempt
- [x] Stub model test: a claim that finishes without a decision on its first attempt is worked once more in the same dispatch, as attempt 2 on a new thread, and decided. One that fails both times is left for a handler and not tried a third time, and the dispatch still finishes
- [x] Stub model test: when `start_claim` is refused because the claim is no longer waiting, the dispatch reports it and works the rest
- [x] Backend pytest: with one claim of a dispatch paid, one declined, one referred, one waiting for sign-off for 2,240.00, one left for a handler, one in progress and one back in the queue, `finish_run` gives the summary `{approved: 2, declined: 1, referred: 1, waiting_for_sign_off: [{claim_id, payout: 2240.0}], left_for_handler: [...], unfinished: [the last two]}` and a finish time, and the summary stays the same after the held claim is signed off and paid. A second `finish_run` returns 409. A running dispatch has no summary yet
- [x] pytest: with `DATABASE_URL`, the pool has at most 4 connections and `timeout=120`, and two claim runs get two `PostgresSaver`s on that pool (the pool replaced by a stand-in, so nothing connects); without it, every claim run shares the one `InMemorySaver`. The backend's engine on Postgres has `pool_timeout=120`
- [x] Stub model test: each claim's run in a dispatch is a root run in its own session, tagged with the dispatch's id in `langfuse_tags`; a claim worked on its own has no tag
- [x] Stub model test: `uv run -m agent CLM-1001` works the claim with no run and prints its line; `uv run -m agent` without a claim id exits with argparse's usage message
- [x] `agent/queue.py` and `backend/instructions/queue.md` are gone, and `grep -rn "update_todos\|todos\|QUEUE_TOOLS\|RunContext\|run_queue_agent\|catch_up" agent backend dashboard/src e2e` finds nothing
- [x] `curl -s localhost:8000/api/instructions` returns `claim` only
- [x] The OpenAPI rules test passes, for the backend and the agent's service
- [x] vitest: the run panel shows the latest dispatch's claims with their status, decision and payout, and its summary in sentences once it finishes; "No dispatches yet." before the first
- [x] e2e: the queue page follows a dispatch the test plays out through the API: each claim appears as the test starts it, and the summary once the test finishes the dispatch
- [x] After `npm run seed`, with `npm run dev` running: `open_dispatch` through curl, then `list_claims_to_work` returns the 25 claims oldest submitted first, and `get_latest_dispatch` returns the dispatch with no claims yet
- [x] `npm run check` passes, and passes with `.env` moved away

## Phase 3: Starting a dispatch from the dashboard

The agent's service gets `start_dispatch`, the lock and the lifespan that stops old runs, and the backend `start_dispatch` and `stop_runs`. The run panel gets its start form, its model cost and time, and Running, Finished or Stopped.

- [x] pytest, service in process: `start_dispatch` with N=3 answers 202 with a run id at once. The dispatch is then recorded with N, the model and the reasoning effort, works every claim, and finishes with its cost and seconds
- [x] pytest: a second `start_dispatch` while the first runs gets 409, and the first still finishes; a start after it is accepted
- [x] pytest: the service's startup marks a running dispatch `stopped` and leaves a finished one as it was. A dispatch whose dispatcher fails is marked `stopped`, and the next start is accepted
- [x] Backend pytest: `start_dispatch` sends N to the agent's service and returns its answer. The service's 409 comes back as 409 with its message. When the service can't be reached, it returns 503 "The agent's service isn't running." In every case the backend has written no run
- [x] pytest: N of 0 or 26 gets 422 from the backend and from the service
- [x] `grep -rn "UNDERCOVER_AGENT\|8002" backend --include=*.py` finds them only in `backend/agent_service.py`
- [x] vitest: the start form starts at 3, takes 1 to 25 and sends N; a refusal shows the backend's message; the panel shows the dispatch's status, N, model cost and time
- [x] e2e: a handler sets 5 claim agents and starts a dispatch, and the stand-in gets `POST /dispatches` with `{"n": 5}`
- [x] Browser, with `npm run dev:backend` and `npm run dev:dashboard` running and not the service: pressing Start shows "The agent's service isn't running."
- [x] Browser: screenshots of the run panel with a dispatch played out through curl, in light and dark mode, show rounded panels with no outlines, no one-edge borders and no gradients, and `browser_console_messages` shows no errors
- [x] `npm run check` passes, and passes with `.env` moved away

## Phase 4: Evaluations

Seed the answer key. `runs` gains `eval_set` and `tiny`, and `claims` `copy_of`. Add `open_evaluation` with its copies, keep the copies out of the queue and its dispatches, refuse their sign-off and clear a held copy's progress. The service and the backend get `start_evaluation`.

- [x] `uv run -m backend.seed` also seeds the 25 held-out claims and the 50 handlers' decisions, and says so
- [x] `grep -rn "held_out_claims\|handler_decisions" backend --include=*.py` finds them only in `tables.py`, `seed.py`, `evaluations.py` and the tests
- [x] Backend pytest: `open_evaluation` of the evaluation set makes 25 copies, each with a new id, `CLM-1001-E<run_no>`, written into its record, `waiting`, in the run and `copy_of` its claim. With `tiny`, it makes the five tiny ones. The held-out set's copies come from the held-out claims
- [x] Backend pytest: `get_claim` on a copy holds nothing from the handlers' decisions: no decision, and none of the handler's reason, calculation or payout for that claim anywhere in its JSON
- [x] Backend pytest: after an evaluation opens, `list_claims` is the 25 claims of the queue as before; `list_claims_to_work` gives a dispatch no copy and an evaluation only its waiting copies
- [x] Backend pytest: `sign_off_claim` on a copy held for sign-off returns 409 and changes nothing
- [x] Stub model test: an evaluation of the evaluation set's tiny claims at N=5, started through the service, works its five copies through the dispatcher. `list_claims` is the same before and after. A copy approved over the limit is `waiting_for_sign_off` and its thread has no saved state. The run is finished, with its set, `tiny`, N, model and reasoning effort, and the copies' model calls and time are recorded with it
- [x] pytest: `start_evaluation` gets 409 while a dispatch runs, and `start_dispatch` while an evaluation runs
- [x] Backend pytest: `start_evaluation` sends N, the set and `tiny` to the agent's service; an unknown set gets 422
- [x] vitest: a copy's page shows no sign-off form and names the claim it copies
- [x] After `npm run seed`, Supabase MCP `list_tables` shows `held_out_claims` and `handler_decisions` in `undercover`, and `select count(*) from undercover.claims` is 25
- [x] `npm run check` passes, and passes with `.env` moved away

## Phase 5: The scoreboard

Add `backend/scores.py`, `list_evaluations` and `get_evaluation`, and the Scoreboard and evaluation pages.

- [x] pytest, `scores.py`: each mistake cost (a wrongful decline, a wrongful approval, a needless referral, a right approval with the wrong amount, a right answer), a payout within a dollar counting as right, and a claim with no decision counting as a referral
- [x] Backend pytest: an evaluation of the five tiny claims, played out through the API with decisions, model calls and work times chosen for the test, gets `decision_accuracy`, `accuracy`, `cost_of_mistakes`, `straight_through`, `cost_per_claim`, `seconds_per_claim` and `seconds` equal to the values worked out by hand in the test
- [x] Backend pytest: `list_evaluations` is newest first, with a stopped evaluation shown as stopped; `get_evaluation` gives each copy the handler's decision and payout beside the agent's, whether it's right, and its mistake cost, cost and time
- [x] vitest: the scoreboard lists the evaluations with the set, N, model, reasoning effort, status and every measure, and its start form sends N, the set and `tiny`; an evaluation's page marks its misses and links each claim to its page
- [x] e2e: a handler starts an evaluation of the held-out set's five tiny claims at N=5, and the stand-in gets `POST /evaluations` with `{"n": 5, "eval_set": "held_out", "tiny": true}`
- [x] e2e: the scoreboard shows an evaluation the test plays out through the API, with its measures, and it opens to its claims, with a miss marked and each claim linking to its page
- [x] Browser: screenshots of the scoreboard and of an evaluation, played out through curl, in light and dark mode, follow the brand, and `browser_console_messages` shows no errors
- [x] `npm run check` passes, and passes with `.env` moved away

## Phase 6: The live runs and the documents

After one `npm run seed`, with `npm run dev` running and the default model, checked through the Playwright MCP server. Then bring the product's documents up to date.

- [x] Live: start a dispatch at N=3 on the queue page. Once a few claims are decided and others in progress, stop it with `kill -9` on every process from `lsof -ti tcp:8002` (uvicorn's reloader and its worker), which makes `npm run dev` stop the others, then start `npm run dev` again. The dispatch shows Stopped
- [x] Live: a dispatch at N=25 carries on the claims left in progress, each on the same thread with the same `attempts` and one decision, and works the rest with 25 at once: their stretches in `work_times` all start within a few seconds. Its run takes well under the sum of its claims' times
- [x] Live: comparing claims worked from the start, each takes about as long at N=25 as at N=3. If they are slower, report where the time goes, keeping to 4 connections
- [x] Live: claims held for sign-off wait. Signed off on the dashboard, one is paid within five seconds, with the handler and the time
- [x] Live: no claim fails for want of a database connection, and Supabase MCP, checked several times during the N=25 dispatch, never shows more than 12 connections in `pg_stat_activity` whose user is `postgres`
- [x] Live: through Langfuse's API, `api.trace.list(tags=[<the N=25 dispatch's id>])` finds a trace for each of its claims (checked through the v2 observations API, filtering root observations on the tag: `api.trace.list` now answers 410 Gone)
- [x] Live: an evaluation of the evaluation set at N=25 and one of the held-out set's five tiny claims at N=5 appear on the scoreboard with every measure, and the queue page's counts are the same before and after them
- [x] `docs/SPEC.md`'s sections on working the queue and on what the team needs to see describe dispatches with N claim agents, the retries, one run at a time, the summary from our records, cost and time, evaluations and the scoreboard. Its Rules are unchanged
- [x] `docs/TECH_STACK.md` describes GPT-6 Luna, the dispatcher, the service's operations, a saver per claim run, cost from OpenRouter, the Langfuse tags and the answer key's tables, without the queue agent
- [x] `docs/PROCESS.md` says live runs with the real model come after one reseed and keep to the runs a plan names
- [x] `docs/CODE_STANDARDS.md`: rule 9 names five parts, the dispatcher being the fifth, without the queue agent's middleware; rule 8 still holds
- [x] `docs/STATUS.md` describes what's built, how to start a dispatch and an evaluation, and the live runs' results
- [x] `npm run check` passes, and passes with `.env` moved away

## Not in this plan

- Starting a dispatch from the command line. `uv run -m agent CLM-1001` works one claim; dispatches start from the dashboard.
- Stopping a running dispatch or evaluation from the dashboard.
- A rate limit during the service's carry-on after a sign-off, or during `uv run -m agent CLM-1001`, isn't waited out: the claim stays in progress for the next dispatch.
- The time of a stretch cut off by a kill, and the thread of a copy cut off by a stop. Neither is looked at again.
- Clearing old checkpoints, as before.
- Scores in Langfuse, as the lab's `create_score` adds them.
- Moving to `error_handler` once a LangGraph release stops re-raising a handled error from a fan-out.
