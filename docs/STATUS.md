# Status

The claims pilot from `docs/PLAN.md` and the harness from `docs/PLAN_HARNESS.md` are built: all six phases of each are done.

- `backend/`: FastAPI on SQLite, seeded from `data/` (never `data/evals/`), with the policy wording and the claims manual.
  - Read operations: `list_claims`, `get_claim`, `get_policy`, `get_claim_history`, `list_handlers`, `get_instructions` (for running the queue and for working a claim), and `list_sections` and `read_section` for each document's `## ` sections. A section read names its document
  - Runs: `start_run`, `get_latest_run`, `get_run`, `update_todos` and `finish_run`. A run has a cap, a to-do list, a summary and `remaining`, the claims it should still work
  - Workflow: `start_claim` (within the run's cap), `fail_claim`, `record_step`, `list_steps`, `record_decision`, `pay_claim` and `sign_off_claim`. A claim that fails goes back to `waiting`, and to `left_for_handler` on its second failure. A payout over the limit in `company.json` is held: `pay_claim` refuses it until a handler signs off, and the sign-off releases the payment
- `backend/instructions/`: `queue.md` and `claim.md`, the agent's instructions, served by `get_instructions`
- `agent/`: the UnderCover Agent, on DeepSeek V4.1 Flash by default, with `ModelRetryMiddleware` on both agents
  - `queue.py`: the queue agent, with `list_claims`, `update_todos` and `work_claim`. It plans the run as a to-do list in the backend, hands each claim to `work_claim`, and finishes with a summary recorded on the run. A missed-claims check (`after_model`) sends it back to work while its run still has claims `remaining`
  - `claim.py`: `work_claim(claim_id, run_id)` starts the claim in the run and works it with a new claim agent on a new thread, which records each step on the claim. Its tools are `get_claim`, `get_policy`, `get_claim_history`, `list_sections`, `read_section`, `record_decision` and `pay_claim`. A claim left without a decision, or that fails on a backend error, a provider error or the recursion limit of 60, goes to `fail_claim`. It reports back in a line, such as `CLM-1001  approve  $420.00`
- `dashboard/`: React Router with three pages in the brand's style, which refresh every two seconds
  - The queue (`/`): the counts for the five states, the current run with its cap, its to-do list with a badge on each item and its summary once finished, and the claims table
  - A claim (`/claims/:claimId`): the decision and payment, the agent's steps as they happen (a failure as "Failed: " and the error), what the agent read, and a sign-off form for a held payout
  - The instructions (`/instructions`): running the queue and working a claim, read only
- `e2e/`: Playwright tests of the pages, the agent at work, a sign-off, a run followed on the queue page, and a claim page with what the agent read and its failures, on their own backend (port 8001, fresh database) and dashboard (port 5174)

## Last live run

On 2026-10-26, on a fresh database, `uv run -m agent --cap 5` on `deepseek/deepseek-v4.1-flash` worked five claims in a little over two minutes, the five oldest by its own choice: 3 approved, 1 declined and 1 referred. Two approvals were over $1,000 and wait for a sign-off; the other was paid its exact payout. No claim failed. The queue page showed the to-do list filling in and each item going from To do to In progress to Done, then the summary, with 20 claims still waiting. Each claim page lists the 8 to 10 sections the agent read. The decisions have not yet been scored against the handlers' decisions in `data/evals/`.

## Running it

- `npm run dev` starts the backend on port 8000 and the dashboard on http://localhost:5173
- The database is `undercover.db` at the root, or the file in `UNDERCOVER_DB`. The backend creates it on startup when it is missing
- `uv run -m backend.seed` rebuilds the database from `data/`, which resets the queue
- `uv run -m agent --cap 5` runs the queue agent on at most five waiting claims, and `uv run -m agent` on every waiting claim. It prints each claim's line as it comes back, then the summary. `uv run -m agent CLM-1001` works one claim in a run of its own. All need the backend running and `OPENROUTER_API_KEY` in `.env`
- `npm run check` runs every check; `npm run e2e` works while `npm run dev` is running
