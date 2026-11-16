# Plan: an improver for the claim agent, and handlers who sign in

This plan builds `docs/IMPROVE.md` on top of the swarm, in six phases. Each phase leaves `npm run check` green and is committed before the next one starts.

SIDENOTE: For consistency with the course, please read `labs/week2day5.ipynb` and build the judge, the configuration's versions and the improver in the same style as the lab. Where the lab and this brief differ, follow the brief. Include this sidenote in your plan too.

When it's done, handlers sign in to the dashboard through Supabase Auth, and the backend checks the handler on every action. The claim agent's instructions, model and reasoning effort are one configuration kept in versions, and every dispatch and evaluation records the version it used. Jev grades each claim's explanation against the handler's reason. From a new Improvement page, a handler runs a round of the improver: it reads the results, proposes a new version, waits for a handler's approval, asks for the evaluations, and proposes a better recipe. The backend keeps or rolls back each version by the business's rule, inside a spending limit for the round. A Settings page holds the approval limit and the improvement settings, and every page is brought up to the same enterprise standard.

## Where the brief's notes differ from this build

- `handlers` already has an `email` column, and `data/handlers.json` already holds the addresses. Only the two `can_approve_over_limit` flags change.
- `styles.css` already sets the colors from `data-theme` on the page as well as from `prefers-color-scheme`, and `ThemeToggle.tsx` sets it.
- The sign-off form is `SignOffForm` inside `dashboard/src/DecisionPanel.tsx`.
- `docs/CODE_STANDARDS.md` has 11 rules here. The brief's rule 13 (one API module per client) is our rule 8, and its rule 14 (instructions as goals) is our rule 11. Rule 9 says every tool goes in `agent/tools.py`, so the improver's four tools go there too, beside the claim tools, and reach the backend only through `agent/improver_api.py`.

## Design

### Sign-in

- The dashboard signs in with `@supabase/supabase-js` and `signInWithPassword`, from `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY`. `dashboard/src/auth.ts` holds the one Supabase client, the session and the access token, as `api.ts` holds the backend's paths. There's no sign-up.
- `dashboard/vite.config.ts` sets `envDir` to the repo root in development mode only, so `npm run dev` reads `.env` and vitest and the e2e dashboard (`--mode e2e`) take their own values.
- `backend/auth.py` checks the bearer token on a handler's action: `PyJWKClient` on `<VITE_SUPABASE_URL>/auth/v1/.well-known/jwks.json` (the address read once), audience `authenticated`, then the handler by the token's email. Two FastAPI dependencies: `SignedIn` (any handler, else 401) and `Approver` (a handler who `can_approve_over_limit`, else 403 with "<name> can't …"). No Supabase secret: the project signs with asymmetric keys. Why a dependency: it's FastAPI's own way to share a check across routes (rule 10).
- Actions that need `SignedIn`: `start_dispatch`, `start_evaluation`. Actions that need `Approver`: `sign_off_claim` (which drops its `handler_id` body and records the signed-in handler), `start_round`, `stop_round`, `decide_proposal` and `change_settings`. The service's own writes under `/api/runs`, `/api/claims/{id}/…` and `/api/improver/…` stay open until Week 3.
- `get_signed_in_handler` (`GET /api/handlers/me`) gives the header the handler's name and role and whether they can approve over the limit.
- `data/handlers.json`: Marcus Oyelaran and Priya Raman get `can_approve_over_limit: false`.

### Settings

- Kept in the existing `settings` table and read from there by every part of the product. Seeding adds, beside `payout_approval_limit` from `company.json`:
  - from a new `data/improvement.json`: `objectives` (`accuracy` 0.6, `grade` 1.0), `noise` and `tolerance` for accuracy, grade, cost per claim and time per claim (the lab's values), `round_spending_limit` ($0.50) and `round_claim_agents` (25)
  - from a new `data/models.json`, read only: the models allowed, each with its reasoning efforts and its prices as numbers in dollars per million input and output tokens (the lab's three models)
- With `MODEL_NAME` set, the models allowed are that model alone, at reasoning effort `default` and a price of 0.
- `setting_changes` records each change: the key, the new value, who and when.
- A new approval limit applies to the decisions recorded after it: `decisions` gets `approval_limit`, the limit in force when the decision was recorded, and `pay_claim` checks the payout against it.
- The appearance (light, dark, or the same as the computer) is the one setting kept in the browser, and every handler can change it. Its control on the Settings page takes the place of the header's theme button: `ThemeToggle.tsx` becomes `Appearance.tsx`, which holds the three-way control and the function that `main.tsx` calls before the first render, so every page opens in the saved appearance. "Same as the computer" forgets the saved choice and removes `data-theme`, and `color-scheme: light dark` follows the computer. Its vitest and the theme check in `e2e/pages.spec.ts` move to the new control.

### The configuration's versions

- `configuration_versions`: `version`, `instructions`, `model`, `reasoning_effort`, `reason`, `proposed_by`, `approved_by`, `approved_at`, `round_id`, `status` (`kept`, `trying` or `rolled_back`) and `why`. The current version is the newest one kept.
- Seeding makes version 1 from `backend/instructions/claim.md` with `openai/gpt-6-luna` at `low`, proposed and approved by UnderCover.
- `runs` gets `version` and `round_id`. `open_dispatch` (`{run_id, n}`) records the current version, and `open_evaluation` (`{run_id, n, eval_set, tiny, version, round_id}`, `round_id` null for the Scoreboard) records the one it's given. A run keeps its model and reasoning effort as before: the version's, or `MODEL_NAME` at `default`.
- The agent's service builds each run's claim agents from the run's version: the model from its model and effort (`default` passes none; Luna's `none` is a real level), the instructions from its text. A claim worked in no run (a resume, `uv run -m agent`) uses the current version. `get_instructions` gives way to `get_version` (`GET /api/versions/{version}`) and `get_current_version` (`GET /api/versions/current`), which hold the configuration and no scores.
- `backend/diffs.py` works out a diff with `difflib.unified_diff`, as the lab does, as lines marked added, removed or unchanged, with two lines of context. One diff view on the dashboard shows it, for versions and recipes alike.

### The judge

- `backend/judge.py` holds the one call to Jev (`typesafe/jev-1.13`) through `openrouter`'s `alpha.decisions.create`, with the lab's rubric and three questions. Each call passes `server_url` (the origin in `OPENROUTER_URL`, read once, `https://openrouter.ai` by default), `timeout_ms=10_000` and retries turned off (`RetryConfig("none", …)`). The SDK's path is `/api/alpha/decisions` under that origin.
- Its state is the handler's decision, reason and reference beside the agent's decision, reason and section. The grade is Jev's `score`; the letter is the level with the highest probability, never the score rounded; `same_grounds` and `same_section` are kept as probabilities and shown as yes or no (0.5 and over is yes).
- `backend/grades.py` grades an evaluation's copies in parallel (a thread pool) as `finish_run` finishes it, and stores them in `grades` (`claim_id`, `run_id`, `grade`, `letter`, `same_grounds`, `same_section`, `cost`). A copy with no decision gets an F without asking Jev. A copy Jev couldn't grade is stored as not graded and left out of the average. With `MODEL_NAME` set, Jev isn't called and every copy is not graded. Why the backend: it holds the handlers' reasons, so the held-out set's never leave it.
- Seeding stores each label's `reason` and `reference` in `handler_decisions`. The answer key is read only by seeding, `backend/evaluations.py`, `backend/grades.py` and `backend/results.py`.
- An evaluation's scores add `grade` (the average of its graded copies, or none) and `judge_cost`, apart from the claim agents' `cost_per_claim`.

### Rounds, in the backend

- `rounds`: `round_no`, `round_id`, `thread_id`, `status` (`open`, `finished`, `stopped`), `stage`, `recipe_version`, `settings` (a copy of the improvement settings and the models allowed as they stood at the start), `version` (the one tried, if any), `reason`, `held_out_before`, `held_out_after`, `verdict` (`kept` or `rolled_back`), `why`, `started_by`, `started_at`, `finished_at`, `stopped_by`.
- Stages: `first_evaluations` → `improving` → `waiting_for_change` → `improving` → `evaluating` → `improving` (with its verdict) → `waiting_for_recipe` → `improving` → `finished`, or `stopped` at any point. The backend moves the stage as the service records the round's work, so the service records nothing just for the page. During `first_evaluations` and `evaluating`, the round shows how many of its three evaluations have started.
- `proposals`: `proposal_id`, `round_id`, `kind` (`change` or `recipe`), `content` (instructions, model and effort, or the recipe), `reason`, `status` (`waiting`, `approved`, `rejected`), `decided_by`, `decided_at`, `rejection`. Recording an approval makes the new configuration version (`trying`) or the new recipe version in the same transaction, with who approved it and when. Nothing a proposal holds takes effect before that.
- `recipe_versions`: `version`, `recipe`, `reason`, `proposed_by`, `approved_by`, `approved_at`, `round_id`. Seeding makes version 1 from `backend/instructions/recipe.md`, the lab's first recipe. A round follows the newest.
- `improver_calls`: each of the improver's model calls with its round: model, tokens and OpenRouter's `usage.cost`.
- `backend/spending.py`: a round's spend (its improver calls, its evaluations' model calls, the judge's cost on them) and an evaluation's estimate: its claims times the highest cost per claim seen so far for its model; for a model with no runs yet, the current model's, scaled by the larger of the ratios of their input and output prices; $0 before any run at all.
- Spending limit: `open_evaluation` in a round refuses (409) an evaluation whose estimate is more than what's left. `start_claim` refuses a copy in a round's evaluation once the round has spent its limit or is stopped, and `finish_run` marks such an evaluation stopped. The OpenRouter key's credit limit covers everything as well.
- A version's scores (`backend/scores.py`, pure functions) are the averages, per set, of the whole-set evaluations that rounds ran on it and that finished. The rule, as in the lab's `compare` and `keep_or_roll_back`: kept when the held-out average meets the objectives, at least one measure improves by more than its noise and none gets worse by more than its tolerance; accuracy and grade compared as differences, cost and time as fractions of the old value. A run with no graded claims has no grade, and a version with no grade is rolled back. A version missing any of its three evaluations, because one was stopped or refused, is rolled back.
- `backend/results.py` builds what `read_results` returns (`get_results`): the current version and its scores on both sets; from its latest whole-set evaluation on the evaluation set, the wrong claims and the five right ones with the lowest grades, each with the handler's decision, payout, reason and reference beside the agent's decision, payout, reason and section, and the judge's grade, letter and two checks; the earlier rounds; the round's objectives, noise, tolerance and rule; what's left of its spending limit; and its models allowed. From the held-out set, the scores only.
- Stopping a round (`stop_round`) marks it stopped and rolls back the version it was trying, if its verdict hadn't come; after the verdict, the verdict stands. Once stopped, the backend refuses everything the round records (409). On the service's startup, `stop_runs` also stops each round that was working (not waiting for a handler), as stopped by a restart.

### API

Every operation has an `operation_id`, a one-line docstring and no optional inputs.

| Operation | Route | Who |
| --- | --- | --- |
| `get_signed_in_handler` | `GET /api/handlers/me` | Signed in |
| `get_settings` | `GET /api/settings` | Dashboard: values, changes, models allowed |
| `change_settings` | `PUT /api/settings` | Approver: every editable setting in the body |
| `get_configuration` | `GET /api/configuration` | Dashboard: the versions, newest first, each with its status, held-out scores and its change from the one before |
| `get_current_version` | `GET /api/versions/current` | Agent: the configuration only |
| `get_version` | `GET /api/versions/{version}` | Agent: the configuration only |
| `start_round` | `POST /api/rounds` | Approver, relayed to the service |
| `stop_round` | `POST /api/rounds/{round_id}/stop` | Approver; tells the service |
| `decide_proposal` | `POST /api/rounds/{round_id}/proposals/{proposal_id}/decision` | Approver, `{decision, reason}`, relayed to the service |
| `list_rounds` | `GET /api/rounds` | Dashboard: newest first, with stage, progress, proposals with their diffs, scores before and after, verdict and cost |
| `list_recipes` | `GET /api/recipes` | Dashboard: the recipe's versions with their diffs |
| `open_round` | `POST /api/improver/rounds` | Service: `{round_id, thread_id, started_by}`; 409 while a round is open; says which first evaluations the current version still needs |
| `get_round` | `GET /api/improver/rounds/{round_id}` | Improver |
| `get_results` | `GET /api/improver/rounds/{round_id}/results` | Improver: `read_results` |
| `get_current_recipe` | `GET /api/improver/recipes/current` | Improver |
| `record_proposal` | `POST /api/improver/rounds/{round_id}/proposals` | Improver |
| `record_proposal_decision` | `POST /api/improver/rounds/{round_id}/proposals/{proposal_id}/decision` | Service: `{decision, reason, handler}` |
| `record_improver_call` | `POST /api/improver/rounds/{round_id}/model-calls` | Improver |
| `record_verdict` | `POST /api/improver/rounds/{round_id}/verdict` | Improver: keeps or rolls back the version tried |
| `finish_round` | `POST /api/improver/rounds/{round_id}/finish` | Service |

`get_instructions` goes. `start_dispatch`, `start_evaluation`, `sign_off_claim`, `open_dispatch`, `open_evaluation`, `finish_run`, `start_claim`, `stop_runs`, `list_evaluations` and `get_evaluation` change as above.

### The improver, in the agent

- `agent/improver.py`, the sixth part: a LangChain `create_agent` on GPT-6 Luna at `medium` (or `MODEL_NAME` at `default`), built in `harness.py` with the claim agent's model, and its saver from `harness.checkpointer()`: a `PostgresSaver` of its own on Supabase, or the process's `InMemorySaver`. It runs with `durability="sync"`, on the round's own thread id, in a Langfuse session named after the round.
- Its middleware, all LangChain's: `HumanInTheLoopMiddleware` on `propose_change` and `propose_recipe` (`approve` and `reject`), whose `when` lets a proposal outside the models allowed through to the tool, which refuses it, so it goes back to the improver without reaching a handler; `ModelCallLimitMiddleware` with a `thread_limit` of 30 for the round, as the claim agent's 30; a `wrap_model_call` that sets `parallel_tool_calls=False` in its model settings, so a reply never holds two proposals; an `after_model` that records each call's cost with the round; and a `before_model` that ends the improver's work once its round is stopped.
- Its instructions wrap the recipe and give it a goal: a better version of the claim agent's configuration by the business's rule, within the round's spending limit. They say what the claim agent works from (its instructions, the policy wording and the claims manual it reads section by section, the claim, the policy and the customer's earlier claims, and its tools for listing and reading sections and working out a payout), that a change never names a claim, and that nothing takes effect until a handler approves it. The recipe is data it follows, so it may be a list of steps.
- Its tools, in `agent/tools.py` with the lab's names: `read_results`, `propose_change(instructions, model, reasoning_effort, reason)`, `run_evaluation` and `propose_recipe(recipe, reason)`. What they need from the round (its id, its models allowed, and `evaluate`, its one way to run an evaluation) comes through the runtime context (`ImproverContext`). `propose_change` and `propose_recipe` record nothing: the service records a proposal when the improver pauses on it, and the backend makes the version when the approval is recorded. `run_evaluation` asks for the version's three evaluations, stops at the first refusal, then calls `record_verdict` and returns the verdict with the scores.
- `agent/improver_api.py` holds the improver's paths to the backend, so `agent/api.py` still has no way to the scores or the handlers' decisions.
- The round's workflow, in `improver.py`: open the round; run the first evaluations the current version still needs (one on the evaluation set, two on the held-out set), each through the dispatcher in a fresh `contextvars.Context`, as the harness runs each claim graph; then run the improver until it pauses on a proposal (recorded with the backend) or finishes (`finish_round`). An approval or a rejection resumes it with `Command(resume={"decisions": [...]})`. Claims in a round's evaluations are tagged in Langfuse with the round as well as their run.
- `agent/service.py`: `start_round` (`POST /rounds`, `{started_by}`), `decide_proposal` (`POST /rounds/{round_id}/decision`, `{proposal_id, decision, reason, handler}`) and `stop_round` (`POST /rounds/{round_id}/stop`). The one-run lock stays a `threading.Lock` and now keeps what holds it, so every refusal names it, such as "Round 2 is running". A round's stretch of work holds it: from the start to the first pause, and from each approval or rejection to the next pause or the end, with its evaluations inside it. While a round waits for a handler, dispatches and evaluations can run. A decision records the decision and the handler with the backend before it resumes the improver. A stop lets the work in hand finish and starts no more claims or model calls for the round.

### Dashboard

- A sign-in page (`/sign-in`) with email and password; every other page needs a signed-in handler. The header shows who is signed in and Sign out, and no longer a theme button.
- New pages: Configuration (`/configuration`, in place of Instructions), Improvement (`/improvement`) and Settings (`/settings`).
- Shared pieces in `components.tsx` and their own small modules: `PageHeader` (a title and a line on what the page is for), `ConfirmDialog` (a `<dialog>` of our own before any action that changes the agent or a setting), `DiffView`, `ScoreChart` (SVG, no new library), status badges with a color and a word for rounds, stages, versions and proposals, and loading, empty and error states that say what to do next.
- A handler who can't approve over the limit sees, on a held payout, a round or the settings, what they can't do and why, with the controls disabled.
- Pages keep their last data while they refresh, with fixed column widths and `tabular-nums`, so nothing jumps.

### End-to-end tests

- Stand-ins started by `playwright.config.ts` as `.mjs` web servers, so they work on Windows: `e2e/stand-ins/auth.mjs` signs tokens with a key of its own, serves its public keys and the password sign-in, and answers the browser's cross-origin checks; `e2e/stand-ins/judge.mjs` answers `POST /api/alpha/decisions`. The backend and the dashboard point at them through `VITE_SUPABASE_URL` and `OPENROUTER_URL`.
- A setup project signs in once as Dana Whitfield and saves the browser's storage for every spec; a helper signs in through the stand-in for the specs' API calls that need a token.

### How the criteria are checked

Tests never call a model, Jev or Supabase Auth: pytest stubs the model, `judge.py`'s one call and the key lookup in `auth.py` (tokens signed with a test key), and runs the backend and the service in the test process on SQLite. Live checks run against `npm run dev` after one `npm run seed`, through the Playwright MCP server, signed in with `HANDLER_PASSWORD`. Only the criteria marked "Live" use the real model, Jev and Supabase Auth.

## Phase 1: Handlers sign in

Sign-in first, so every later page is built signed in. Adds `pyjwt[crypto]` (`uv add "pyjwt[crypto]"`) and `@supabase/supabase-js` (`npm install`), `backend/auth.py`, the dependencies on the three existing actions, `get_signed_in_handler`, the sign-in page, the header's handler and Sign out, the sign-off as the signed-in handler, the Auth stand-in and sign-in in every spec.

- [x] pytest: `start_dispatch`, `start_evaluation` and `sign_off_claim` answer 401 with no token, a token signed with another key, an expired token and a token for an unknown email, and record nothing
- [x] pytest: a sign-off by Dana Whitfield records her name; the same sign-off as Marcus Oyelaran answers 403 "Marcus Oyelaran can't sign off payouts over the limit" and records nothing
- [x] pytest: `get_signed_in_handler` returns Priya Raman with `can_approve_over_limit` false for her token
- [x] `uv run -m backend.seed`, then `curl -s localhost:8000/api/handlers` shows only Dana Whitfield able to approve over the limit
- [x] The OpenAPI test passes: `sign_off_claim` has no body
- [x] vitest: the sign-in form, a failed sign-in's message, the header's name and Sign out, and the sign-off form as a handler who can and one who can't, against a stubbed Supabase client and `fetch`
- [x] e2e: every spec runs signed in, a signed-out visit to `/scoreboard` lands on `/sign-in`, and the sign-off spec signs off as the signed-in handler with no handler list
- [x] `grep -rn "supabase.co\|/auth/v1" dashboard/src backend agent` finds only `dashboard/src/auth.ts` and `backend/auth.py`
- [x] Live, browser: signed in as Dana Whitfield with `HANDLER_PASSWORD`, the header shows her name; Sign out returns to the sign-in page
- [x] `npm run check` passes with `.env` moved out of the way

## Phase 2: The configuration's versions and the Settings page

Settings in the database, version 1 of the configuration, runs recording their version, the claim agent built from it, and the Configuration and Settings pages, with the page header, the dialog and the diff view they introduce. The appearance control moves from the header to Settings.

- [x] `uv run -m backend.seed` adds version 1 and the settings; `curl -s localhost:8000/api/versions/current` returns version 1 with the instructions, `openai/gpt-6-luna` and `low`, and no scores
- [x] pytest: a dispatch and an evaluation each record their version; a Scoreboard evaluation records the current version
- [x] pytest, stub model: the service builds the claim agents from the run's version (its instructions reach the model as the system prompt, its model and effort reach the client), and `default` passes no reasoning effort
- [x] pytest: `change_settings` as Dana records each changed setting with her name and the time; as Marcus it answers 403 and changes nothing; with no token, 401
- [x] pytest: an approval of $1,200 recorded under the $1,000 limit waits for sign-off; after the limit is set to $1,500, the next approval of $1,200 is paid without one, and the first still needs it
- [x] pytest: `diffs.py` marks the lines added, removed and unchanged between two texts
- [x] pytest: with `MODEL_NAME` set, the models allowed are that model alone at `default`, priced 0
- [x] `test_the_agent_cant_read_the_scoreboard` still passes, and `agent/api.py` has `get_version` and `get_current_version` but no `get_instructions`
- [x] vitest: the Configuration page (current version, versions table, a version's diff), the Settings page (values with units, history, models allowed, read only for a handler who can't approve, with why), the appearance control and `ConfirmDialog`
- [x] e2e: change a setting through the dialog and see it in the history; switch the appearance to dark and back to the computer's
- [x] Browser: `/instructions` is gone from the navigation, and `/configuration` shows version 1 as Current
- [x] `npm run check` passes

## Phase 3: The judge

The handlers' reasons in seeding, `judge.py`, `grades.py`, grading on finish, and the grade and judge cost on the Scoreboard and an evaluation's page.

- [x] `uv run -m backend.seed`: every row of `handler_decisions` has a reason and a reference
- [x] pytest, stub judge: the letter is the most likely level, not the score rounded (a score of 1.6 with B most likely gives B); the checks are kept as probabilities
- [x] pytest: an undecided copy gets an F without a call to the judge; a copy whose call times out is not graded and left out of the average; a run with no graded copies has no grade
- [x] pytest: grading 25 copies with a stub judge that takes 2 seconds a call finishes `finish_run` in under 20 seconds
- [x] pytest: the judge's cost is recorded with the evaluation, apart from `cost_per_claim`; with `MODEL_NAME` set the judge isn't called
- [x] pytest: the state sent to the judge holds the handler's decision, reason and reference and the agent's decision, reason and section
- [x] vitest: the Scoreboard's grade column, and an evaluation's page with each claim's letter, grade and the two checks as Yes or No, and Not graded
- [x] e2e, judge stand-in: an evaluation played out through the API shows its average grade on the Scoreboard and each claim's grade on its page
- [ ] Live, one call: a one-line `uv run --env-file .env python -c` that grades CLM-1007's handler's own reason through `judge.py` returns A or B
- [x] `npm run check` passes

## Phase 4: Rounds in the backend

The rounds, proposals, recipes and improver calls tables, the recipe's first version, the spending module, the rule, a version's scores, the improver's view and the round operations, with the service's side stubbed in tests.

- [x] pytest: the rule, with measures worked out by hand: a version kept (accuracy up by more than its noise, nothing worse than its tolerance); one rolled back on cost (more than double); one rolled back for missing an objective; one with no grade rolled back; cost and time compared as fractions, accuracy and grade as differences
- [x] pytest: a version's scores count only the finished whole-set evaluations its rounds ran, not a Scoreboard evaluation, a tiny one or a stopped one
- [x] pytest: `get_results` holds the current version's wrong claims and its five right ones with the lowest grades, with the handlers' reasons; from the held-out set it holds the scores alone (no held-out claim id, reason or reference anywhere in it)
- [x] pytest: a recorded proposal changes nothing until it is approved: no version, no recipe, the current version unchanged; an approval makes the version with the approver and the time; a rejection records the reason
- [x] pytest: an evaluation refused when its estimate is over what's left of the round's limit; a round that has spent its limit gets no new claim started, and its evaluation finishes as stopped; a version whose evaluations were stopped or refused is rolled back
- [x] pytest: the estimate for a model with no runs is the current model's cost per claim scaled by the larger price ratio
- [x] pytest: a round stopped before its verdict leaves the current version as it was and its version rolled back; one stopped after a kept verdict keeps it; a stopped round's records are refused
- [x] pytest: a round keeps the settings it started with after `change_settings`; a second round can't open while one is open
- [x] pytest: `stop_runs` stops a round that was working and leaves one waiting for a handler open
- [x] pytest: `start_round`, `stop_round` and `decide_proposal` answer 401 with no token and 403 for Marcus Oyelaran, and record nothing
- [x] The OpenAPI test passes with every new operation
- [x] `npm run check` passes

## Phase 5: The improver and the Improvement page

`agent/improver_api.py`, `agent/improver.py`, the four tools, the service's round operations and the named one-run lock, then the Improvement page.

- [x] pytest, stub model: a round on a fresh database runs the first evaluations (1 on the evaluation set, 2 held-out), then the improver reads its results and pauses on a proposal, recorded with the backend, and the lock is free
- [x] pytest, stub model: a rejection's reason reaches the improver in the tool's message, and it proposes again
- [x] pytest, stub model: a proposal outside the models allowed goes back to the improver as a refusal, with no proposal recorded
- [x] pytest: an approval while a dispatch runs is refused with "A dispatch is running", and nothing is recorded; a dispatch while a round's stretch runs is refused with "Round 1 is running"; a dispatch while a round waits for a handler starts
- [x] pytest, stub model: an approval runs the three evaluations on the new version, the verdict, then a recipe proposal; approving it makes recipe version 2 and the round finishes
- [x] pytest, stub model: a round in which the improver proposes nothing finishes with no version tried; a stopped round starts no more claims or model calls
- [x] pytest: the improver's model calls are capped at 30 for the round, and the model is bound with `parallel_tool_calls=False`
- [x] pytest: the round's evaluations' claims are tagged with the round and the run, and the improver's runs share one session named after the round
- [x] pytest: the claim agent still can't reach the scores or the handlers' decisions: `agent/api.py` has none of the improver's operations
- [x] vitest: the Improvement page in each stage (first evaluations 2 of 3, the improver working, a change waiting with its diff and model and effort before and after, evaluations, the verdict, a recipe waiting, finished, stopped), the rounds table, the chart and the recipe's versions, and the page as Marcus, with what he can't do and why
- [x] e2e: a round played out through the API as the service would, a change approved on the page through the dialog, and the backend relaying the approval with Dana Whitfield to the agent's stand-in
- [x] `npm run check` passes

## Phase 6: The look of the whole dashboard, and the live runs

The same header, spacing, tables, buttons and states on the Queue, a claim, the Scoreboard and an evaluation, without changing how they work; then the documents and the live runs.

- [x] Browser, every page in light and dark mode at 1440×900 and 1280×800: a page header with what the page is for, the navigation showing where you are, numbers right-aligned with their units, statuses with a color and a word, no horizontal scroll
- [x] Browser, with `browser_evaluate`: the fonts and backgrounds from `docs/BRAND.md`, and no element's position moving between two refreshes of a running page
- [x] A fresh subagent reviews the screenshots once, as a senior product designer would, against `docs/BRAND.md` and point 8 of the brief, and what it finds is fixed
- [ ] Live, after one `npm run seed`, signed in as Dana Whitfield: two rounds from the Improvement page, the first proposal rejected with a reason, the next approved, then the rest; each stage seen as it happens; afterwards the rounds show the scores before and after, the verdict and the cost, and the Configuration page shows the versions and their diffs
- [ ] Live: through Langfuse's API, each round's improver traces are found in one session
- [ ] Live: report how far version 1's two held-out runs differed on each measure, beside the noise and tolerance
- [ ] Live: a dispatch at N=25 on the current version; signed in as Marcus Oyelaran, a payout waiting for sign-off can't be signed off and the settings can't be changed; signed in as Dana Whitfield, the same payout is signed off and paid
- [ ] Live: report what the live checks spent, under $1 on GPT-6 Luna
- [x] `docs/SPEC.md` (the approval limit as a setting, what the improver reads, sign-in, the improver, what the team needs to see), `docs/TECH_STACK.md`, `docs/PROCESS.md`, `docs/CODE_STANDARDS.md` (rules 7 and 8 for the improver and its client and the dashboard's Supabase client, rule 9 for the sixth part), `docs/STATUS.md` and `data/README.md` describe the product as it now is
- [x] `npm run check` passes with `.env` moved out of the way

## Not in this plan

- An API key for the agent's calls to the backend: Week 3.
- Running rounds on free models: they need more requests than the free models allow in a day.
- Any change to the policy wording, the claims manual, the claim agent's graph or its tools.
