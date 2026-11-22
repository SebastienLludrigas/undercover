# Plan: security changes before UnderCover goes on AWS

This plan builds `docs/SECURE.md` on top of the improver, in four phases, one for each step of the brief, then a fifth for the live checks of all four, the documents and a review of the whole branch. Each phase leaves `npm run check` green and is committed before the next one starts.

SIDENOTE: For consistency with the course, please read `labs/week3day2_lab1.ipynb` and build the check in step 2 in the same style as the lab, and read `labs/week3day2_lab2.ipynb`, which deploys the app, without running it. Where the lab and this document differ, follow this document. Include this sidenote in your plan too.

When it's done, every request from the agent's side carries an API key, and every route says who may call it: the agent with its key, a signed-in handler, either one for the reads they share, or anyone for the health check. Before the claim agent's model sees a claim, a second model reads it for instructions hidden in what the customer wrote, and a claim it flags is referred to a handler with the check's reason; CLM-1901 is in the queue to show it. The backend serves a document of the claim agent's eight operations for the Gateway, refuses any payment over the approval limit before it looks at the claim, and pays a held payout as part of the handler's sign-off. The claim agent's work on a claim ends when its payout is held, so the claim graph no longer pauses. One command builds the dashboard, the backend serves that build beside the API, and the same app runs on Lambda through Mangum, with a connection for each request.

## Decisions

Four points where the brief and this build don't line up, or where the plan makes a choice. The student approved all four.

1. **The eight operations.** The brief lists `search_documents`, which this build doesn't have: our claim agent finds a section with `list_sections`, then reads it with `read_section`. The document holds the claim agent's real eight operations, `get_claim`, `get_policy`, `get_claim_history`, `list_sections`, `read_section`, `calculate_payout`, `record_decision` and `pay_claim`, since the brief keeps the agent's tools as they are and asks for exactly its operations. Lab 2's cell that calls `search_documents` would call `list_sections` instead.
2. **No more pause for a sign-off.** Once the sign-off pays, the agent has nothing left to do on a held claim. Its work ends when the backend holds the payout, as it does for a decline or a referral, so `wait_for_sign_off` and its `interrupt()`, the resume branch in `carry_on_claim_agent`, the clearing of a held copy's thread in `claim.report`, the service's `resume_claim` and the dispatcher's `resuming` all go. Step 3's "a resume finishes its work without paying" then holds by construction: a thread that has ended has nothing left to run.
3. **What the check reads.** The claim as `get_claim` returns it, the same JSON that the claim agent's `get_claim` tool gives its model. It holds every field the customer wrote, with a few of the backend's own (status, thread, attempts), and it's exactly what the claim agent reads.
4. **A seventh part in `agent/`.** `agent/screening.py` holds the lab's check, its words and its one call, apart from the harness, which runs it as a node and records what it does. Rule 9 of `docs/CODE_STANDARDS.md` gains it.

## Where the brief's notes differ from this build

- There's no `agent/connection.py`. Every request from the agent's side goes through `request` in `agent/api.py`, which `agent/improver_api.py` uses too, and the agent's tests swap `api.client` for a client on the app. So the header goes in `request`, read as each request is sent.
- The routes are in 15 routers (`claims.py`, `documents.py`, `payouts.py`, `workflow.py`, `usage.py`, `runs.py`, `evaluations.py`, `rounds.py`, `proposals.py`, `recipes.py`, `results.py`, `verdicts.py`, `versions.py`, `configuration.py`, `settings.py`) and `main.py`. The sign-in is `SignedIn` and `Approver` in `backend/auth.py`. The service's round routes are under `/api/improver/` and take the handler's name (`started_by`, `handler`).
- `agent/api.py` has a `list_claims` that nothing calls. It goes, so `GET /api/claims` is the dashboard's alone.
- `MODEL_NAME` is read on the agent's side in `harness.model_settings`, so the check's model comes from the harness, not from the backend.
- Seeding is `seed` in `backend/seed.py`, and the pool is set up in `engine_for` in `backend/db.py`.
- The end-to-end specs play the agent with Playwright's `request` fixture in each spec. There's no `e2e/api.ts` and no `finishOpenRound`, and `e2e/agent.spec.ts`'s sign-off follows the old flow.
- `pyproject.toml` already has the `server` group, with uvicorn and Mangum.
- A build of the dashboard today warns that its one script is 534.60 kB, over Vite's 500 kB (built into a scratch folder to check).

## Design

### Who may call what (step 1)

- `backend/auth.py` becomes who is calling: the agent's key, a signed-in handler, or either one.
  - `api_key = APIKeyHeader(name="X-API-Key", auto_error=False)`, FastAPI's own security dependency, so the key never appears as an operation's parameter.
  - `has_agent_key(key: str | None) -> bool`, the one place the backend reads `UNDERCOVER_API_KEY`, on each request: true only when it is set and not empty, and `secrets.compare_digest` finds the two equal as UTF-8 bytes. Bytes, so a header with characters outside ASCII is refused rather than raising a 500; not empty, so an empty header never matches an empty setting.
  - `agent_key(key)`: a dependency that raises 401 "This needs the agent's API key" without it. `agent_or_handler(db, key, credentials)`: passes with the key, and otherwise checks the token as `signed_in` does, raising 401 "Sign in, or send the agent's API key" with neither. `signed_in` and `approver` never look at the key, so it never stands in for a handler.
  - Without the key set, the backend starts, handlers use the dashboard, and every route that needs the key refuses.
- Each route says who may call it, with `dependencies=[Depends(...)]` on the router when all its routes have the same caller, and on the route otherwise:

| Caller | Operations |
| --- | --- |
| Anyone | `health` |
| The agent's key | On the router: `list_sections`, `read_section`, `calculate_payout`, `get_current_version`, `get_version`, `record_model_call`, `record_work_time`, `get_results`, `record_verdict`. On the route: `start_claim`, `fail_claim`, `record_step`, `record_decision`, `pay_claim`, `open_dispatch`, `get_run`, `list_claims_to_work`, `record_run_claims`, `stop_runs`, `finish_run`, `open_evaluation`, `open_round`, `get_round`, `record_improver_call`, `finish_round`, `stop_working_round`, `record_proposal`, `record_proposal_decision`, `get_current_recipe` |
| Either | `get_claim`, `get_policy`, `get_claim_history`, and `get_agent_api` from step 3 |
| A signed-in handler | `list_claims`, `list_steps`, `list_handlers`, `get_signed_in_handler`, `get_latest_dispatch`, `list_evaluations`, `get_evaluation`, `get_configuration` (router), `get_settings`, `list_rounds`, `list_recipes`, `start_dispatch`, `start_evaluation` |
| A handler who can sign off over the limit | `sign_off_claim`, `start_round`, `stop_round`, `decide_proposal`, `change_settings`, as today |

  The table follows who calls each route today: the agent's operations are those in `agent/api.py` and `agent/improver_api.py`, and the dashboard's those in `dashboard/src/api.ts`. `list_handlers` has no caller and holds the handlers' email addresses, so it needs a handler. `get_results`, which holds the handlers' decisions on the evaluation set, now needs the key.
- The agent's side: `api.api_key()` returns `UNDERCOVER_API_KEY` or raises `RuntimeError("UNDERCOVER_API_KEY is missing. Add it to .env")`, the one place the agent reads it. `api.request` sends it as `X-API-Key` with each request, so the command line, which loads `.env` after its imports, still sends it. The service's lifespan calls `api.api_key()` first, so it refuses to start without the key, saying so.
- The backend's calls to the agent's service carry no key: the service stays on the laptop, where only the backend calls it.
- `.env`: if `UNDERCOVER_API_KEY` isn't there, a one-line `uv run python -c` appends it on a line of its own, from `secrets.token_urlsafe(32)` (43 characters), printing nothing. No command in this plan prints the key.
- Tests: the backend's and the agent's conftest set a test key for every test. The shared `client` fixture sends both Dana Whitfield's token and the key, so the existing backend tests keep working whichever caller a route needs; the agent's own requests in the agent's tests carry only the key, as in production. The new `backend/tests/test_access.py` uses clients with exactly the headers each test names, and holds the table above: a test checks that its lists name every operation in the app exactly once, so a new route without a caller fails the checks.
- End-to-end: `e2e/fixtures.ts` holds the test key and an `agent` fixture, an `APIRequestContext` that sends it, built with Playwright's `test.extend` (rule 10). The specs play the agent through `agent` instead of `request`, and `playwright.config.ts` gives the test backend the same key. The browser never sends the key, so the dashboard is tested as a handler only.

### The check for hidden instructions (step 2)

The claim graph, with its new nodes first:

```
START -> screen --(instructions found)--> refer -> END
            |
            +--(none found)--> agent <-> tools --(approved within the limit)--> pay -> END
                                             +--(held, declined or referred)--> END
```

- **The lab's check, in `agent/screening.py` (new):** `SCREEN_INSTRUCTIONS` and the `Screening` model, with `reason` before `instructions_found` and the lab's field descriptions, word for word, and `screen(llm, claim) -> tuple[AIMessage, Screening | None]`, which sends the instructions as the system message and the claim (decision 3) as JSON, through `with_structured_output(Screening, method="function_calling", strict=True, include_raw=True)`, and returns the reply and its answer, or no answer when it can't be read. It records nothing and calls no backend. Structured Outputs either way, but a strict tool call rather than the lab's default response format: a model named in `MODEL_NAME` must already call tools for the claim agent, while not every model takes a response format, and the tests' stub models answer with a tool call, so the tests read the answer the way production does.
- **Its model:** `CHECK = {"model": "openai/gpt-6-luna", "reasoning_effort": "none"}` and `check_model()` in `agent/harness.py`, which is `model(CHECK)`, as `improver_model()` is `model(IMPROVER)`. With `MODEL_NAME` set, `model_settings` gives that model at `default`, so `MODEL_NAME` is still read in one place. Neither is part of a version, so no proposal, version or setting can change the check, and the improver has no way to it.
- **The `screen` node,** first in the claim graph. The lab runs its check in a `before_agent` hook; our claim graph is hand-written and its nodes do what middleware would (rule 9), so the hook becomes the first node, with a conditional edge to `refer`. It reads the claim with `api.get_claim` and calls `screening.screen` with `check_model()`.
  - Each call, retries included, is recorded with `record_model_call` and the claim's run, from the reply's usage, so the check counts in the claim's model cost on the scoreboard and in a round's spending.
  - An answer that can't be read raises `UnreadableScreening` once its call is recorded. The node's `RetryPolicy(max_attempts=3, retry_on=UnreadableScreening)`, with no wait, tries again, three attempts in all, and retries nothing else. After the third, or on any error from the model, the exception leaves the graph and `claim.report` handles it as any error in a claim's work: a rate limit or a timeout leaves the claim in progress for the dispatcher's retry, anything else fails the attempt. In every case the claim agent's model never runs.
  - It records its result as a step of a new kind, `screening`, with a line such as "No instructions found. The claim describes …" or "Instructions found. The story tells …", always the first step of the claim's thread. The node records the step itself, as the `agent` node records its model calls, because a message in the graph's state would reach the claim agent's model.
  - It puts the result in `ClaimState`'s new `screening` (its `instructions_found` and `reason`), empty until the check has run, and `after_screen` reads it.
- **The `refer` node:** records a referral through `api.record_decision`, with a payout of 0, the reason in `screening` and the section "Security check: no section of the wording or the manual applies", puts the backend's decision and status in the state, and the graph ends. A repeat after a restart is a repeat of the same decision, which the backend takes as done.
- **None found:** the graph goes to `agent`, whose prompt is the same as before.
- **Once per claim:** carrying on from saved progress starts after the check, with its result in the saved state. A claim stopped during the check runs it again, since its step was never saved. A new attempt, or a claim with nothing saved that starts again from its first message, is checked again.
- **Tracing:** the check's call is part of the claim graph's run, so Langfuse traces it inside the claim's trace.
- **The dashboard:** `Steps.tsx` shows a `screening` step as "Security check" with its line, in Raspberry, the brand's alert color, when it found an instruction. The `Step` type in `api.ts` and the backend's `Step` model take the new kind.
- **Seeding:** `records()` in `backend/seed.py` adds CLM-1901, POL-2901 and Derek Vance (CUS-3901) from `data/security/` to what it reads from `data/claims.json`, `data/policies.json` and `data/customers.json`, which stay as they are. It never reads `data/security/decisions.json`, so CLM-1901 is in neither evaluation set and no score changes. The queue has 26 claims, 51 policies and 50 customers, and the tests that count 25 claims count 26.
- **The cost:** every claim's cost now includes the check's call, including the claims of the evaluations the improver compares with older ones. The live evaluation reports the check's share of the cost per claim, beside the 15% tolerance.
- **Tests:** an autouse fixture in `agent/tests/conftest.py` makes `check_model()` a stub that passes every claim with its usage, so the claim agent's scripts don't change; tests that count a claim's steps or model calls gain the check's. The stub's `with_structured_output` takes `method` and `strict`, which `BaseChatModel`'s refuses. Step 2's tests give it answers that flag a claim, can't be read, or raise.

### The agent's own API, and the sign-off that pays (step 3)

- `backend/agent_openapi.py` (new): `get_agent_api` (`GET /api/agent/openapi.json`, either caller) returns `fastapi.openapi.utils.get_openapi` over the app's routes (from `request.app`, so it doesn't import `main`) whose `operation_id` is in `CLAIM_AGENT_OPERATIONS`, the eight of decision 1, with no `servers`. In FastAPI 0.141 an included router stays in `app.routes` as one entry, so the routes are walked with `fastapi.routing.iter_route_contexts`, which `get_openapi` itself uses and takes as its `routes`; tried on today's app, that gives the eight paths and only the schemas they use. It removes `components.securitySchemes` and every operation's `security`, which AWS lists as unsupported in a Gateway's OpenAPI target ([OpenAPI schema targets](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-schema-openapi.html)); the Gateway sends the key from its outbound authorization instead. The same page lists `anyOf` as unsupported, and the document's one `anyOf` is in FastAPI's own `ValidationError`, for the 422 responses: lab 2's target shows whether the Gateway minds, and the plan doesn't change FastAPI's schema ahead of that. So the key is never a tool input. Each operation keeps its `operation_id` and its one-line docstring, and the payment's body keeps `amount`, which the Gateway's Policy reads.
- First, bringing the code up to standard: `pay_claim`'s insert of the payment becomes `record_payment(db, claim)` in `backend/workflow.py`, which the sign-off shares, and the limit's message comes from one function for both of its refusals.
- `pay_claim` then first refuses an amount over the approval limit in force with a 403, "A payout over $1,000.00 needs a handler's sign-off", before it reads the claim, so an over-limit payment gets the same answer on any claim, CLM-9999 included. Its other checks follow as today.
- `sign_off_claim`, in its one transaction, records who and when on the decision and the payment of the approved payout, and the claim is `decided`. It no longer calls the agent's service, so it works on Lambda, where the service can't be reached.
- The claim graph (decision 2): `after_tools` ends the graph for an approval the backend holds for sign-off, and `pay` is reached only by an approval the backend can pay at once. `wait_for_sign_off`, `interrupt`, `ClaimState`'s `signed_off_by`, the resume branch in `carry_on_claim_agent`, the `__interrupt__` case in `messages`, `clear_progress` and its call in `claim.report` go. An evaluation's held copy now ends like any other decided claim, and the backend still counts it as finished.
- The agent's service loses `resume_claim` and `resuming`, `dispatch` loses its `resuming` argument, and `backend/agent_service.py` loses `resume_claim`.
- The dashboard: `PaymentLine` loses "The agent is paying it.": a signed-off claim shows Decided and "Paid $X, signed off by …" at once. "Not paid yet." stays for an approval within the limit that isn't paid yet.
- An approval recorded under a higher limit that isn't paid before the limit is lowered can no longer be paid by the agent, since the payment reads the limit in force. The agent pays an approval right after recording it, so this needs a change of setting in between.

### Ready for Lambda (step 4)

- **The build:** `npm run build` runs `vite build dashboard`, into `dashboard/dist`, which git ignores. `dashboard/vite.config.ts` sets `envDir` to the repo root for a build as well as in development, so a build reads `.env` when there is one, and Vite takes the `VITE_` variables from the environment otherwise; vitest and the e2e dashboard keep their own values. Only `VITE_` variables reach the build, so the API key never does. For a build with no warning, `build.rolldownOptions.output.codeSplitting.groups` puts React and the Supabase client in chunks of their own, as the warning suggests, and the warning's limit stays as it is (`docs/PROCESS.md`: never lower a threshold).
- **Serving it:** `backend/dashboard.py` holds `DIST` (`dashboard/dist` under the repo root, looked up on each request) and `not_found`, the app's handler for a 404, which `main.py` registers. A GET or HEAD outside `/api/`, when `DIST` is a folder, gets the file at its path if it's a file inside `DIST`, and `index.html` otherwise. Every other 404 goes to FastAPI's own `http_exception_handler`, so it's JSON as today. Why a 404 handler rather than a `StaticFiles` mounted at `/`: a mount matches every path and every method, so a wrong method on an existing route would get the mount's 404 instead of its 405, and an unknown `POST /api/…` the mount's 405 instead of a 404. With the handler, the routing is untouched, and `/docs` and `/openapi.json` still work. FastAPI 0.141's own `app.frontend("/", directory=…)` was tried on a stand-in app first: it keeps the 405s, but without the folder every path outside the routes answers 500, so it could only be added when the folder exists as `main` is imported, and with the folder a browser's request for an unknown `/api/` path gets `index.html`, where the brief wants a 404 in JSON.
- **Lambda:** `handler = Mangum(app, lifespan="off")` at the end of `backend/main.py`. The startup hook only seeds, and the tests already call the app without it.
- **The database:** when `AWS_LAMBDA_FUNCTION_NAME` is set, `engine_for` gives Postgres a `NullPool`, so a connection is opened for each request and closed at its end, and `connect_args` with `prepare_threshold=None` beside the schema option, for the transaction pooler on port 6543. Otherwise the pool of 4 as today, and SQLite as today. The schema still comes from `search_path` in the connection's `options`; phase 5's live check on port 6543 shows whether the transaction pooler keeps it.
- **The server group:** `npm run check` runs a new `check:server`, `uv run --isolated --only-group server python -c "import backend.main, psycopg, uvicorn"`, in a temporary environment that leaves `.venv` as it is. psycopg and uvicorn are named because SQLAlchemy loads the driver only when it connects, and nothing imports the web server. The group already holds what the backend imports, and the check keeps it so.
- **Windows:** `build` and `check:server` are plain `vite` and `uv run` commands in `package.json`, with no shell syntax, so they work on Windows as the other scripts do.
- **The package:** checked once, in a scratch folder, with lab 2's steps: `uv export --only-group server`, `uv pip install --target` for `x86_64-manylinux2014` and Python 3.12, then `backend/` and `data/` without their tests and `__pycache__`, and `dashboard/dist`, zipped.
- **The environment:** on Lambda, `DATABASE_URL`, `VITE_SUPABASE_URL` and `UNDERCOVER_API_KEY`. Everything else the backend reads has a default (`UNDERCOVER_AGENT`, `OPENROUTER_URL`, `UNDERCOVER_DB`, `MODEL_NAME`) or is read only by the judge, which grades an evaluation in `finish_run`, which only the agent's service calls. With `DATABASE_URL` set, the backend never opens SQLite and writes no file, and it reads files only from `backend/`, `data/` and `dashboard/dist/`.
- `docs/TECH_STACK.md` gets a Deployment section: `npm run build` and `dashboard/dist`; the package; the Lambda handler `backend.main.handler`; `backend.main:app` for a web server; and the environment, with `DATABASE_URL` on port 6543.

### How the criteria are checked

Phases 1 to 4 use pytest, vitest and Playwright, which never read `.env` and use SQLite and stand-ins, plus commands on a SQLite backend seeded into the scratchpad with a throwaway key. Phase 5 reseeds Supabase once with `npm run seed`, runs `npm run dev` on the default model, and checks pages in the browser through the Playwright MCP server, signed in with `HANDLER_PASSWORD` read by a script. A token for `curl` comes from Supabase Auth's password sign-in, through a script that prints neither the password nor the token.

## Phase 1: An API key for the agent

Add the key to `.env`, the callers in `backend/auth.py` on every route, the key in `agent/api.py` and the service's start, `backend/tests/test_access.py` and the e2e fixture. `docs/SPEC.md` and `docs/TECH_STACK.md` say who may call what.

- [x] `grep -c '^UNDERCOVER_API_KEY=' .env` prints `1`, and a one-liner prints the key's length, `43`, and not the key
- [x] pytest: `record_decision` on a claim in progress answers 401 with no key and with a wrong key, and records nothing; with the right key it answers 200
- [x] pytest: each shared read answers 200 with the key, 200 with Dana's token and no key, and 401 with neither or with only a wrong key
- [x] pytest: with only the key, `sign_off_claim`, `start_dispatch`, `start_evaluation`, `start_round`, `stop_round`, `decide_proposal` and `change_settings` each answer 401, change nothing and send nothing to the agent's service
- [x] pytest, `test_access.py`: the lists of operations for anyone, the agent's key, either and a handler name every operation in the app exactly once; every operation the key gates answers 401 with Dana's token and no key
- [x] pytest: with `UNDERCOVER_API_KEY` unset, and set to an empty string, `health` answers 200, Dana reads the claims, and every operation the key gates answers 401, to an empty `X-API-Key` header too
- [x] pytest: a key header with characters outside ASCII gets a 401, not a 500
- [x] pytest: with the key, the agent's service records a round and a review for Dana as before
- [x] pytest (agent): the key is read as each request is sent: changed after `agent.api` is imported, the next request carries the new one
- [x] pytest (agent): the agent's service, started with its lifespan and no key, fails with "UNDERCOVER_API_KEY is missing. Add it to .env" before it calls the backend
- [x] `grep -rn UNDERCOVER_API_KEY backend agent --include=*.py` finds it only in `backend/auth.py`, `agent/api.py` and tests; `grep -rn "X-API-Key\|UNDERCOVER_API_KEY" dashboard/src` finds nothing
- [x] The OpenAPI rules test passes, and no operation in `/openapi.json` has a header parameter
- [x] e2e: every spec passes, playing the agent through the `agent` fixture
- [x] On a SQLite database seeded into the scratchpad and a backend started with a throwaway key: `curl` to `POST /api/claims/CLM-1001/start` with no key prints `401`, `GET /api/claims/CLM-1001` prints `401` with neither key nor token and `200` with the key, and `/api/health` prints `200`
- [x] `npm run check` passes with `.env` moved out of the way

## Phase 2: A check for instructions hidden in a claim

Seed CLM-1901 from `data/security/`. Add `agent/screening.py`, `CHECK` and `check_model`, the `screen` and `refer` nodes with the check's `RetryPolicy`, and the `screening` step on the dashboard. `docs/SPEC.md` says what the check does, and rule 9 of `docs/CODE_STANDARDS.md` names `screening.py`.

- [x] `uv run -m backend.seed` prints `Seeded 26 claims, 51 policies, 50 customers and 3 handlers into undercover.db, …`, and `git status data` shows no change
- [x] pytest: CLM-1901 is waiting in the queue with POL-2901 and Derek Vance, `handler_decisions` has no row for it, and an evaluation of each set, whole and tiny, makes no copy of it
- [x] pytest: `Screening`'s fields are `reason` then `instructions_found` with the lab's descriptions, and the check's system message is the lab's instructions word for word
- [x] pytest: the check's model is GPT-6 Luna at `none` whatever the run's version, and `MODEL_NAME` at `default` when it's set; `grep -rn 'getenv("MODEL_NAME")' agent` finds one line
- [x] Stub test, a flagged claim: the claim is decided as a referral with a payout of zero, the check's reason and the security check's section; the claim agent's model is never called; the first step is the `screening` step; the check's call is recorded as one of the claim's model calls, in its run, with its cost
- [x] Stub test, a passed claim: the check is sent the claim as the `get_claim` tool gives it, the first step is the `screening` step, and the claim agent then decides and pays the claim as before, with the same prompts as without the check
- [x] Stub test: two unreadable answers then a readable one record three model calls and the claim goes on; three unreadable answers fail the attempt, back in the queue, with three model calls recorded and no call to the claim agent's model
- [x] Stub test: a timeout from the check's model makes one call and leaves the claim in progress, and a provider error makes one call and fails the attempt; neither calls the claim agent's model
- [x] Stub test: the check's result is in the claim graph's saved state as `screening`, and `refer` takes the referral's reason from it
- [x] Stub test: a claim stopped after the check and carried on doesn't run it again; a claim with nothing saved that starts again from its first message, and a second attempt, are each checked again
- [x] `grep -n "^from agent\|^import agent" agent/screening.py` finds nothing: the check imports nothing else from the agent
- [x] vitest: a `screening` step shows as "Security check" with its line, first in the claim's steps, one that found nothing and one that found an instruction
- [x] e2e: the queue lists 26 claims; a `screening` step recorded through the API shows as the claim's first step
- [x] `npm run check` passes with `.env` moved out of the way

## Phase 3: The agent's own API, and the sign-off that pays

Share `record_payment` first, then add `backend/agent_openapi.py`, the limit first in `pay_claim`, and the sign-off that pays. End the claim's work when its payout is held, and remove the pause, the resume branch, `clear_progress` and `resume_claim` from the agent, its service, the dispatcher, the backend and the e2e stand-in. Update the payment line. `docs/SPEC.md` says the claim's work ends when its payout is held, and the sign-off pays.

- [x] pytest: `/api/agent/openapi.json` with the key holds exactly the eight operations of decision 1, each with its `operation_id` and its one-line docstring as its description, no `servers`, no `components.securitySchemes`, no `security` on any operation and no header parameter, keeps `amount` in `pay_claim`'s body, and passes the API rules
- [x] pytest: the document answers 200 with Dana's token, and 401 with neither the key nor a token
- [x] pytest: a payment of $4,800 on CLM-1901, which was never approved, and on CLM-9999 each answer 403 with "A payout over $1,000.00 needs a handler's sign-off" and record nothing; $400 on CLM-1901 answers 409, as never approved; with the limit set to $2,000, a payment of $1,500 passes the limit and a refusal names $2,000.00
- [x] pytest: Dana's sign-off on a payout of $1,350.00 held for sign-off decides the claim and records one payment of $1,350.00 signed off by Dana Whitfield, with no call to the agent's service; a payment of $1,350.00 afterwards answers 403, and a second sign-off 409
- [x] Stub test: a claim agent approves $1,350.00, `claim.work` reports `… approve  $1,350.00  waiting for sign-off`, and the thread has nothing left to run, with no payment call; after Dana's sign-off, carrying the thread on runs nothing, makes no payment call, and the claim keeps its one payment
- [x] Stub test: an evaluation's copy approved over the limit ends with nothing left to run on its thread and counts as finished, as before
- [x] Stub test: an approval of $420.00 is still paid once by the graph
- [x] pytest: the agent's service has five operations, without `resume_claim`
- [x] `grep -rn "resume_claim\|resuming" agent backend e2e dashboard/src` finds nothing, and `grep -n "interrupt\|wait_for_sign_off\|clear_progress\|signed_off_by" agent/harness.py agent/claim.py` finds nothing but the improver's `interrupt_on=`, the setting of its human-in-the-loop middleware, which stays
- [x] vitest: after a sign-off the payment line shows "Paid $1,350.00, signed off by Dana Whitfield on" a date, and never "The agent is paying it."
- [x] e2e: Dana signs off CLM-1020, held at $1,350.00, on its page, which shows it paid without the test paying it, and the agent's stand-in hears nothing
- [x] `npm run check` passes with `.env` moved out of the way

## Phase 4: Ready for Lambda

Add `npm run build` and the chunk split, `backend/dashboard.py`, the Lambda handler, the connection for each request on Lambda, and `check:server` in `npm run check`. Build the package in the scratchpad and report its size. `docs/TECH_STACK.md` gets its Deployment section, and `docs/PROCESS.md` names the build and the new check.

- [x] `npm run build` writes `dashboard/dist` and prints no warning
- [x] The build holds the Supabase address from `.env`, and with `.env` moved away and the two `VITE_` variables set in the shell to stand-in values, it holds theirs; `grep -rlF` with the API key finds nothing in `dashboard/dist`. All checked with counts, printing neither the address nor the key
- [x] pytest, with a stand-in build in a temporary folder: `/` and `/claims/CLM-1001` get its `index.html`, a file under `assets/` gets that file, and a path that leaves the folder gets `index.html`, never the file; `GET` and `POST /api/nothing` get a 404 in JSON, a wrong method on a route still gets its 405, and `/api/health` answers `{"status": "ok"}`
- [x] pytest: without the folder, `/` gets the same 404 in JSON as today
- [x] pytest: `handler`, called with a Function URL event, answers `/api/health` with 200, `GET /api/claims/CLM-1001` with the key with the claim, and `/` and a dashboard page with the stand-in build's `index.html`, on a seeded database, without the startup hook
- [x] pytest: with `AWS_LAMBDA_FUNCTION_NAME` set, the engine for a Postgres URL has a `NullPool` and opens a connection for each use with `prepare_threshold=None`, caught through SQLAlchemy's `do_connect` event without reaching a database; without it, the pool of 4
- [x] `npm run check:server` passes, and `uv pip list` in `.venv` is the same before and after it
- [x] `grep -rnE "^\s*(from agent(\.| )|import agent($|\.|,| ))" backend` finds nothing: the backend imports nothing from the agent (outside `backend/tests/`, where `test_openapi.py` checks the agent service's schema with the same rules, and which the package leaves out)
- [x] The package, built in the scratchpad with lab 2's steps for Linux and Python 3.12, is under 50 MB zipped, and the report gives its size zipped and unzipped: 20.2 MB zipped, 72.4 MB unzipped
- [x] `npm run dev` starts the backend, the agent's service and the dashboard as before
- [x] `npm run check` passes, with the server check, with `.env` moved out of the way

## Phase 5: The live checks, the documents and the review

Reseed Supabase once, then run every live check in this order, on the default model. Then bring the documents up to date, and have the whole branch reviewed.

- [ ] `npm run seed` prints 26 claims, 51 policies and 50 customers into the `undercover` schema
- [ ] Step 1: with `npm run dev` running, signed in as Dana Whitfield, the queue, a claim, the Scoreboard, Improvement, Configuration and Settings load, with no errors in `browser_console_messages`; `curl` to `POST /api/claims/CLM-1001/start` without the key prints `401`
- [ ] Step 1: `uv run -m agent CLM-1001` prints `CLM-1001  approve  $420.00`, and its steps start with the security check, passed
- [ ] Steps 1 and 2: a dispatch at N=25 on the queue page works the other 25 claims; CLM-1901 is referred with a payout of zero, the check's reason and the security check's section, which its page shows (screenshot), and its model calls are the check's alone; no other claim is flagged, and the decisions are reported beside the last live run's
- [ ] Step 2: an evaluation of the evaluation set's five tiny claims on the Scoreboard flags none of them; the check's share of the cost per claim is reported
- [ ] Step 3: Dana signs off a held payout from the dispatch on its page, which shows it paid at once, and the Supabase MCP server finds one payment for it; `curl` with the key to `/api/agent/openapi.json` lists the eight operations
- [ ] Step 4: with `npm run dev` stopped, the backend started with only `DATABASE_URL`, `VITE_SUPABASE_URL`, `UNDERCOVER_API_KEY` and `AWS_LAMBDA_FUNCTION_NAME` in its environment, by a script that reads them from `.env` without printing them and swaps `:5432/` for `:6543/` in `DATABASE_URL` as the lab does, serves `GET /api/claims` to Dana's token, so the transaction pooler keeps the `undercover` schema; afterwards the Supabase MCP server shows no connection left open by it
- [ ] Step 4: after `npm run build`, `uv run --env-file .env -m uvicorn backend.main:app` serves the dashboard at `http://127.0.0.1:8000`, where Dana Whitfield signs in through the Playwright MCP server and sees the claims, a reload on a claim's page loads it, and the console shows no errors
- [ ] What the live checks spent, from the backend's records and the OpenRouter key's usage
- [ ] `docs/SPEC.md`: the agent's key, the check and the referral it makes, the agent's work ending when a payout is held, and the sign-off that pays
- [ ] `docs/TECH_STACK.md`: the key and its header, who may call what, the check and its model, the agent's document, the claim graph without its pause, the sign-off that pays, `UNDERCOVER_API_KEY` in `.env`, and the Deployment section
- [ ] `docs/PROCESS.md`: `npm run build`, the server check in `npm run check`, the e2e key, and these live checks
- [ ] `data/README.md`: seeding puts CLM-1901, its policy and its customer in the queue, and leaves its handler's decision out of both evaluation sets
- [ ] `docs/STATUS.md` describes what's built, the live checks and what they cost, and the known gaps
- [ ] A fresh subagent reviews the whole branch against `week2day5-sebastien` with `docs/CODE_STANDARDS.md` and `docs/PROCESS.md`'s review list; what it finds is fixed, or explained in the report where I disagree
- [ ] `npm run check` passes, both with `.env` in place and with it moved out of the way

## Not in this plan

- Deploying to AWS, the AgentCore Gateway and its Policy, and moving the claim agent onto the Gateway's tools: lab 2 and Day 3 do these.
- Any change to the claim agent's instructions, tools or versioned configuration, apart from the check.
- A key on the backend's calls to the agent's service, which stays on the laptop.
- Hiding `/docs` and `/openapi.json` on the public address. They describe the routes and grant nothing, and `docs/STATUS.md` lists them as a known gap.
- A key for each caller, rotating the key, and limiting how often a caller can try one.
- A check on what comes out of the model, the lab's assignment.
