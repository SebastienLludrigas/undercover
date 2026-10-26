# Status

The claims pilot from `docs/PLAN.md` is built: all six phases are done. The harness from `docs/PLAN_HARNESS.md` is in progress: phases 1 to 5 of 6 are done.

- `backend/`: FastAPI on SQLite, seeded from `data/` (never `data/evals/`), with the policy wording and the claims manual. Read operations: `list_claims`, `get_claim`, `get_policy`, `get_claim_history`, `list_handlers`, `get_instructions` (the instructions for running the queue and for working a claim), and `list_sections` and `read_section` for each document's `## ` sections; a section read names its document. Runs: `start_run`, `get_latest_run`, `get_run`, `update_todos` and `finish_run`; a run has a cap, a to-do list, a summary and `remaining`, the claims it should still work. Workflow: `start_claim` (within the run's cap), `fail_claim`, `record_step`, `list_steps`, `record_decision`, `pay_claim` and `sign_off_claim`. A claim that fails goes back to `waiting`, and to `left_for_handler` on its second failure. A payout over the limit in `company.json` is held: `pay_claim` refuses it until a handler signs off, and the sign-off releases the payment
- `backend/instructions/`: `queue.md` and `claim.md`, the agent's instructions, served by `get_instructions`
- `agent/`: the UnderCover Agent, on DeepSeek V4.1 Flash by default. `claim.work_claim(claim_id, run_id)` starts the claim in the run and works it with a new claim agent on a new thread, which records each step on the claim. Its tools are `get_claim`, `get_policy`, `get_claim_history`, `list_sections`, `read_section`, `record_decision` and `pay_claim`. `ModelRetryMiddleware` retries a failed model call 3 times with backoff. A claim the agent leaves without a decision, or that fails on a backend error, a provider error or the recursion limit of 60, goes to `fail_claim`. `work_claim` reports back in a line, such as `CLM-1001  approve  $420.00`
- `agent/queue.py`: the queue agent, with `list_claims`, `update_todos` and `work_claim`. It plans the run as a to-do list in the backend, hands each claim to `work_claim`, and finishes with a summary that is recorded on the run. A missed-claims check (`after_model`) sends it back to work while its run still has claims `remaining`
- `dashboard/`: React Router with three pages in the brand's style: the queue (`/`), a claim (`/claims/:claimId`) and the agent's instructions for running the queue and working a claim (`/instructions`). The queue and a claim page refresh every two seconds. The queue page counts the claims in each of the five states and shows the current run: its cap, its to-do list with a badge on each item, and its summary once it has finished. A claim page shows the decision and payment, the agent's steps as they happen (a failure as "Failed: " and the error), what the agent read, and a sign-off form for a held payout
- `e2e/`: Playwright tests of the pages, the agent at work, a sign-off, a run followed on the queue page, and a claim page with what the agent read and its failures, on their own backend (port 8001, fresh database) and dashboard (port 5174)

## Last live run

On 2026-10-22, `uv run -m agent` on a fresh database worked all 25 claims with `openai/gpt-6-luna` in under five minutes: 16 approved, 6 declined and 3 referred. Four approvals were over $1,000 and waited for a sign-off; every other approval was paid its exact payout. The decisions have not yet been scored against the handlers' decisions in `data/evals/`.

## Running it

- `npm run dev` starts the backend on port 8000 and the dashboard on http://localhost:5173
- The database is `undercover.db` at the root, or the file in `UNDERCOVER_DB`. The backend creates it on startup when it is missing
- `uv run -m backend.seed` rebuilds the database from `data/`, which resets the queue
- `uv run -m agent --cap 5` runs the queue agent on at most five waiting claims, and `uv run -m agent` on every waiting claim. It prints each claim's line as it comes back, then the summary. `uv run -m agent CLM-1001` works one claim in a run of its own. All need the backend running and `OPENROUTER_API_KEY` in `.env`
- `npm run check` runs every check; `npm run e2e` works while `npm run dev` is running
