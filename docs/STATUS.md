# Status

The claims pilot from `docs/PLAN.md` is built: all six phases are done. The harness from `docs/PLAN_HARNESS.md` is in progress: phases 1 and 2 of 6 are done.

- `backend/`: FastAPI on SQLite, seeded from `data/` (never `data/evals/`), with the policy wording and the claims manual. Read operations: `list_claims`, `get_claim`, `get_policy`, `get_claim_history`, `list_handlers`, `get_instructions`, and `list_sections` and `read_section` for each document's `## ` sections. Runs: `start_run`, `get_latest_run`, `get_run`, `update_todos` and `finish_run`; a run has a cap, a to-do list, a summary and `remaining`, the claims it should still work. Workflow: `start_claim` (within the run's cap), `fail_claim`, `record_step`, `list_steps`, `record_decision`, `pay_claim` and `sign_off_claim`. A claim that fails goes back to `waiting`, and to `left_for_handler` on its second failure. A payout over the limit in `company.json` is held: `pay_claim` refuses it until a handler signs off, and the sign-off releases the payment
- `backend/instructions.md`: the agent's instructions, served with the policy wording by `get_instructions`
- `agent/`: the UnderCover Agent. `run(claim_id, thread_id)` starts the claim, reads its instructions from the backend and records each step as it works. Its tools are `get_claim`, `get_policy`, `get_claim_history`, `record_decision` and `pay_claim`
- `dashboard/`: React Router with three pages in the brand's style: the queue (`/`), a claim (`/claims/:claimId`) and the agent's instructions (`/instructions`). The queue and a claim page refresh every two seconds. A claim page shows the decision and payment, the agent's steps as they happen, and a sign-off form for a held payout
- `e2e/`: Playwright tests of the pages, the agent at work and a sign-off, on their own backend (port 8001, fresh database) and dashboard (port 5174)

## Last live run

On 2026-10-22, `uv run -m agent` on a fresh database worked all 25 claims with `openai/gpt-6-luna` in under five minutes: 16 approved, 6 declined and 3 referred. Four approvals were over $1,000 and waited for a sign-off; every other approval was paid its exact payout. The decisions have not yet been scored against the handlers' decisions in `data/evals/`.

## Running it

- `npm run dev` starts the backend on port 8000 and the dashboard on http://localhost:5173
- The database is `undercover.db` at the root, or the file in `UNDERCOVER_DB`. The backend creates it on startup when it is missing
- `uv run -m backend.seed` rebuilds the database from `data/`, which resets the queue
- `uv run -m agent CLM-1001` works one claim; `uv run -m agent` works every waiting claim and prints one line per claim, then the counts. Both need the backend running and `OPENROUTER_API_KEY` in `.env`
- `npm run check` runs every check; `npm run e2e` works while `npm run dev` is running
