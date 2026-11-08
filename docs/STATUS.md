# Status

The claims pilot from `docs/PLAN.md` and the harness from `docs/PLAN_HARNESS.md` are built: all six phases of each are done. After a code review, the agent was reorganized into an API module, its tools, its harness and its workflow, and its instructions were rewritten as goals rather than scripts (`docs/CODE_STANDARDS.md`, rules 7 to 11).

Durable state, from `docs/PLAN_DURABLE.md`, is under way: Phases 1 and 2 are done.

- The payout rules from `labs/week2day1_payout.py` are in `backend/payout_rules.py`, with the plans and the approval limit from the settings (seeding stores `plans.json`). `calculate_payout` (`POST /api/policies/{policy_id}/payout`) works out a payout and records nothing, and the claim agent has a `calculate_payout` tool
- Each claim agent run is traced in Langfuse when `LANGFUSE_PUBLIC_KEY` is set, in a session named `<claim id>-<thread id>`. It runs in a fresh context so it is a root run even inside the queue agent's tool. Langfuse is read back through its v2 observations API, filtered by `session_id`
- `.env` is read only by `uv run -m agent`, `npm run dev` and `npm run seed`, so the tests never see its keys. The tests also remove `DATABASE_URL`, so they always run on SQLite
- The backend is on SQLAlchemy Core, with its tables in `backend/tables.py`: on Supabase, in the `undercover` schema with a pool of at most 4 connections, when `DATABASE_URL` is set, and on SQLite otherwise. Each write operation is one transaction, and `start_claim` locks its run's row, so the cap holds on Postgres. Runs are ordered by `run_no`

- `backend/`: FastAPI on Supabase or SQLite, seeded from `data/` (never `data/evals/`), with the policy wording and the claims manual.
  - Read operations: `list_claims`, `get_claim`, `get_policy`, `get_claim_history`, `list_handlers`, `get_instructions` (for running the queue and for working a claim), and `list_sections` and `read_section` for each document's `## ` sections. A section read names its document
  - Runs: `start_run`, `get_latest_run`, `get_run`, `update_todos` and `finish_run`. A run has a cap, a to-do list, a summary and `remaining`, the claims it should still work
  - Workflow: `start_claim` (within the run's cap), `fail_claim`, `record_step`, `list_steps`, `record_decision`, `pay_claim` and `sign_off_claim`. A claim that fails goes back to `waiting`, and to `left_for_handler` on its second failure. A payout over the limit in `company.json` is held: `pay_claim` refuses it until a handler signs off, and the sign-off releases the payment
- `backend/instructions/`: `queue.md` and `claim.md`, the agent's instructions, served by `get_instructions`. Each gives the agent a goal, what it works with and what its work must meet, not a script of steps. The claim agent takes the business rules from the wording and the manual it looks up
- `agent/`: the UnderCover Agent, on DeepSeek V4.1 Flash by default
  - `api.py`: the backend's API, one function per operation, with the base URL. A refusal raises `httpx.HTTPStatusError`
  - `tools.py`: every tool. The claim agent's `get_claim`, `get_policy`, `get_claim_history`, `list_sections`, `read_section`, `record_decision` and `pay_claim`, and the queue agent's `list_claims`, `update_todos` and `work_claim`, which read their run from `RunContext` through `ToolRuntime`
  - `harness.py`: the model, the middleware and the two agents. `ModelRetryMiddleware` and `RefusalsAsResults`, which gives a refusal from the backend back to the model as the tool's result, on both. On the queue agent, a missed-claims check (`after_model`) sends it back to work while its run still has claims `remaining`. A claim agent stops at 60 steps, and the queue agent at 20 per claim
  - `claim.py`: `work_claim(claim_id, run_id)` starts the claim in the run and works it with a new claim agent on a new thread, recording each step on the claim. A claim left without a decision, or that fails on a backend error, a provider error or the recursion limit, goes to `fail_claim`. It reports back in a line, such as `CLM-1001  approve  $420.00`
  - `queue.py`: `work_queue(run_id)` runs the queue agent, which plans the run as a to-do list in the backend, hands each claim to `work_claim` and finishes with a summary recorded on the run
- `dashboard/`: React Router with three pages in the brand's style, which refresh every two seconds. Every API path is in `api.ts`. A button in the header switches between light and dark mode: it starts from the system setting and the browser remembers the handler's choice
  - The queue (`/`): the counts for the five states, the current run with its cap, its to-do list with a badge on each item and its summary once finished, and the claims table
  - A claim (`/claims/:claimId`): the decision and payment, the agent's steps as they happen (a failure as "Failed: " and the error), what the agent read, and a sign-off form for a held payout
  - The instructions (`/instructions`): running the queue and working a claim, read only
- `e2e/`: Playwright tests of the pages, the agent at work, a sign-off, a run followed on the queue page, and a claim page with what the agent read and its failures, on their own backend (port 8001, fresh database) and dashboard (port 5174)

## Last live run

On 2026-10-29, after the code review, on a fresh database, `uv run -m agent --cap 5` on `deepseek/deepseek-v4.1-flash` worked five claims in 69 seconds, the five oldest by its own choice: all 5 approved. One approval, CLM-1003 at $3,750.00, was over $1,000 and waits for a sign-off; the other four were paid their exact payouts. No claim failed. Every to-do item ended Done, the summary was recorded on the run, and 20 claims are still waiting. Each claim agent read 8 to 16 sections, always including the plan table, the general exclusions and how the payout is worked out, though its instructions no longer name them. The run before the review, on 2026-10-26 with the scripted instructions, decided the same five claims as 3 approved, 1 declined and 1 referred. Neither run has been scored against the handlers' decisions in `data/evals/`.

## Running it

- `npm run dev` starts the backend on port 8000, with `.env`, and the dashboard on http://localhost:5173
- The database is Supabase's `undercover` schema when `DATABASE_URL` is set, and otherwise `undercover.db` at the root, or the file in `UNDERCOVER_DB`. The backend seeds it on startup when it has no `claims` table
- `npm run seed` rebuilds the database `npm run dev` uses from `data/`, which resets the queue. `uv run -m backend.seed`, without `.env`, rebuilds the SQLite file
- `uv run -m agent --cap 5` runs the queue agent on at most five waiting claims, and `uv run -m agent` on every waiting claim. It prints each claim's line as it comes back, then the summary. `uv run -m agent CLM-1001` works one claim in a run of its own. All need the backend running and `OPENROUTER_API_KEY` in `.env`
- `npm run check` runs every check; `npm run e2e` works while `npm run dev` is running
