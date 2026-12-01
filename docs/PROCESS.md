# Process

`uv sync` and `npm install` at the repo root install everything, including a git pre-commit hook. `npm run dev` starts the backend, the agent's AgentCore app on 127.0.0.1:8080, the Copilot's on 127.0.0.1:8081, the context layer and the dashboard, the first three with `.env`. `npm run build` builds the dashboard into `dashboard/dist`, which the backend serves beside the API. `npm run seed` reseeds the database they use, from `data/` and `context/`: Supabase when `DATABASE_URL` is set in `.env`, and `undercover.db` otherwise.

`npm run check` runs every check:

- Python: ruff (lint and format), pyright, and pytest with 80% coverage
- The server group (`check:server`): the backend imports with only the `server` dependency group, the one the Lambda package installs, in a temporary environment
- The context group (`check:context`): the context layer's server imports with only the `context` dependency group, the one its Lambda package installs, in a temporary environment
- The runtime group (`check:runtime`): the platform team's `runtime/main.py` and `runtime/copilot.py` import with only the `runtime` dependency group, the one the agent's runtime installs, in a temporary environment
- TypeScript: ESLint, Prettier, tsc, and vitest with 80% coverage
- Playwright end-to-end tests, signed in as Dana Whitfield, with stand-ins for the agent's and the Copilot's AgentCore apps, Supabase Auth and the judge. The Copilot's, `e2e/stand-ins/copilot.mjs` on port 8007, plays a scripted turn through the app with the handler's sign-in, which it checks with `/api/handlers/me`: a lookup, an action, a refusal and a formatted answer, or a pause for a sign-off and the answer to it; it lists the payloads at `GET /started` with the handler it checked each one as. The agent's, `e2e/stand-ins/agent.mjs` on port 8003, accepts each payload at `/invocations` and works none of them, answers `/ping`, lists the payloads it was given at `GET /started`, which the specs read through `started` and `sentAfter` in `e2e/fixtures.ts`, and at `POST /stop` stops each run and round it was given that's still going, through the agent's own operations with "The test is over". The specs start work from the dashboard, read the run's or the round's id from `/started`, play the agent, and call `/stop` after each test (`stopAgentWork`). Since the specs share one database and the app refuses a second start, Playwright runs one file at a time (`workers: 1`). The test backend has a key of its own in `e2e/fixtures.ts`, which the specs' `agent` fixture sends when they play the agent; the browser never sends it

The pre-commit hook runs the format, lint, type and unit test checks on every commit.

## Planning

When asked to plan, as in "Please plan the pilot", write the plan to `docs/PLAN.md` and write no code.

- Split the work into phases, usually 5 or 6, each building on the last.
- Lay out the code: the modules the work adds or changes and what each one holds, following `docs/CODE_STANDARDS.md`. For an agent's instructions, say what goal and rules they give it, not a list of steps.
- Give each phase detailed success criteria that you can verify yourself: tests that pass, commands and their output, API calls and their responses, and pages you check in the browser with the Playwright MCP server. Write each one as a checkbox.
- Then stop and wait until you are asked to implement the plan.

## Implementing

When asked to implement the plan, as in "Please implement the plan for the pilot", build every phase in order without stopping. For each phase:

1. Build it, with tests.
2. Check every success criterion and fix whatever fails.
3. Review its diff, as below, and fix what you find.
4. Tick off its criteria in `docs/PLAN.md` and update `docs/STATUS.md`.
5. Commit. The pre-commit hook runs the checks; if it fails, fix the problem and commit again.

When the last phase is done, run `npm run check`, review the whole build as below, and report the results and what the review found.

## Review

Green checks are not a review: lint, types and coverage all pass on code that is badly organized. Read the diff as a reviewer would, against `docs/CODE_STANDARDS.md`, and look for:

- Code in the wrong module: a module that holds odds and ends, a module that reaches into another, a backend URL or path outside an API module, an improver's operation in the claim agent's `agent/api.py`, a Copilot path outside `agent/copilot/api.py` or the agent's key on one of the Copilot's calls, a Supabase client outside `dashboard/src/auth.ts`, tools outside `agent/tools.py`, or harness code outside `agent/harness.py`.
- The same thing done two ways, or done by hand where the framework has a way to do it.
- A long function that does several jobs.
- Agent instructions written as a script of steps rather than a goal and the rules the work must meet.

The review is part of the change: fix what it finds before you commit.

## Rules

- Add tests with each change. Tests never call a model, Jev, Supabase Auth, AWS or the Gateway, or reach the network: use a stub model and the stand-ins, including the stand-in Gateway and the stand-in for AgentCore Memory, and run the backend, the agent's and the Copilot's AgentCore apps and the context layer in the test process, waiting on the app's `/ping` for the work a request started to end. pytest's setup removes `UNDERCOVER_AGENT_RUNTIME`, the Copilot's settings (`UNDERCOVER_COPILOT`, `UNDERCOVER_COPILOT_RUNTIME` and `UNDERCOVER_COPILOT_MEMORY_ID`) and every `AGENTCORE_CREDENTIAL_*`, and the end-to-end backend blanks `UNDERCOVER_AGENT_RUNTIME`, `UNDERCOVER_COPILOT_RUNTIME`, `DATABASE_URL` and `MODEL_NAME`. They never read `.env`, and always run on SQLite.
- Browser checks of the real product sign in as a handler with `HANDLER_PASSWORD` from `.env`, read by a script, never typed into a tool call or shown.
- Live runs with the real model come after one `npm run seed`, and keep to the runs the plan names.
- Live checks of the security work the seeded queue: a dispatch refers CLM-1901 with the check's reason and flags no other claim, a tiny evaluation flags none, and a handler's sign-off pays at once.
- Live checks of the context layer run on the direct route with memory off: `grep -c` finds neither `UNDERCOVER_GATEWAY_URL` nor `UNDERCOVER_MEMORY_ID` in `.env`, printing no value; then, with `npm run dev` running, `uv run -m agent` on CLM-1001, CLM-1005 and CLM-1006, a dispatch at N=25, a tiny evaluation, and CLM-1005's and CLM-1006's pages through the Playwright MCP server, with no errors in the browser's console. Report what the runs spent, from the backend's records and the OpenRouter key's usage.
- Live checks of the agent as an AgentCore app run on the default model, on the direct route with memory off, with Lab 1's `agentcore dev` stopped, after one `npm run seed`: `grep -c` finds none of `UNDERCOVER_GATEWAY_URL`, `UNDERCOVER_MEMORY_ID` and `UNDERCOVER_AGENT_RUNTIME` in `.env`, printing no value; with `npm run dev` stopped, `uv run --env-file .env --isolated --only-group runtime python -m runtime.main` answers `{"operation": "health"}` at `/invocations` with `{"healthy": true}`; then, with `npm run dev` running and Dana Whitfield signed in through the Playwright MCP server, the pages load with no console errors, a dispatch at N=25 works the queue while a second Start is refused, each held claim has an interrupt on its thread, a send back is decided again, a sign-off is paid at once and its resume ends the work, a tiny evaluation finishes, and Supabase has no run left running and the one decision sent back. Report what the runs spent.
- Live checks of the Copilot run on the default model, on the direct route with memory off, with Lab 1's `agentcore dev` stopped, after one `npm run seed`: `grep -c` finds none of `UNDERCOVER_GATEWAY_URL`, `UNDERCOVER_MEMORY_ID`, `UNDERCOVER_COPILOT_MEMORY_ID`, `UNDERCOVER_AGENT_RUNTIME` and `UNDERCOVER_COPILOT_RUNTIME` in `.env`, printing no value; with `npm run dev` stopped, `uv run --env-file .env --isolated --only-group runtime python -m runtime.copilot` answers `{"operation": "health"}` at `/invocations` with `{"healthy": true}`; then, with `npm run dev` running and Dana Whitfield signed in through the Playwright MCP server, one conversation works the queue and says what needs her, explains a held payout, sends it back with a note, signs off another through its card and checks the success criteria, each figure matching the dashboard's; after a restart the conversation opens from the earlier ones and answers a follow-up from its turns; Marcus Oyelaran's sign-off is declined with no card; the sidebar shows no console errors in light and dark mode; and Supabase has no turn working and no run running. Report what the runs spent, from the turns' and runs' recorded cost and the OpenRouter key's usage.
- Live checks of the deployment start the backend as on Lambda, with only `DATABASE_URL` on port 6543, `VITE_SUPABASE_URL`, `UNDERCOVER_API_KEY` and `AWS_LAMBDA_FUNCTION_NAME`, from a script that reads them from `.env` without printing them, and serve the result of `npm run build` from `backend.main:app` at http://127.0.0.1:8000.
- Outside a plan, commit each change once you have checked it.
- Run `npm run check` and the review before you hand work over.
- Never use `git commit --no-verify`.
- Never lower a threshold, turn off a rule or exclude a file to get a green run. If a rule looks wrong, stop and ask.
- Keep `docs/STATUS.md` up to date.
- Never push.
- Don't open `data/evals/` unless you're asked to.
- Everything must work on Windows: write `package.json` scripts as `uv run` commands or `.mjs` files.
