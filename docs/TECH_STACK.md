# Tech stack

- `backend/`: FastAPI on SQLAlchemy Core. Every API operation has an `operation_id`, a one-line docstring and no optional inputs. Paying a claim is a separate operation that takes the amount.
  - The database is Supabase's Postgres, in the `undercover` schema, when `DATABASE_URL` is set (psycopg 3, a pool of at most 4 connections), and SQLite otherwise. The tests always run on SQLite. The tables are in `backend/tables.py`, and each write operation is one transaction.
  - The payout rules are in `backend/payout_rules.py`, and `calculate_payout` works out a payout without recording anything.
  - The backend reaches the agent's service only through `backend/agent_service.py`, at `UNDERCOVER_AGENT` or `http://127.0.0.1:8002`. A sign-off calls it as a FastAPI background task, once the sign-off is saved.
- `agent/`: two agents on OpenRouter, built with LangChain and LangGraph. No other agent framework.
  - The queue agent is LangChain's `create_agent` with middleware. It runs once per run, with the tools `list_claims`, `update_todos` and `work_claim`. Its entry point takes a run id, and its tools and middleware read the run from LangChain's runtime context (`context_schema`, `ToolRuntime`). Its middleware: `ModelRetryMiddleware` (3 retries with backoff, then the error becomes the model's reply), a `wrap_tool_call` middleware that gives a refusal from the backend back to the model as the tool's result, and an `after_model` check that sends it back to work while its run has claims remaining.
  - The claim agent is a hand-written LangGraph `StateGraph` with the nodes `agent`, `tools`, `wait_for_sign_off` and `pay`, and the tools `get_claim`, `get_policy`, `get_claim_history`, `list_sections`, `read_section`, `calculate_payout` and `record_decision`. The `agent` node makes at most 30 model calls and retries provider errors 3 times (`RetryPolicy`); `ToolNode` gives the backend's refusals back to the model; `wait_for_sign_off` is an `interrupt()`. `work_claim` takes a claim id and a run id, and `carry_on` a claim id.
  - The claim graph saves every step before the next (`durability="sync"`) with LangGraph's `PostgresSaver` in the `undercover` schema when `DATABASE_URL` is set, and with an `InMemorySaver` otherwise. Its thread is the claim's `thread_id`.
  - The agent's service, `agent/service.py`, is a FastAPI app with one operation, `resume_claim`, on port 8002.
  - The agents reach claims, documents, runs and their instructions only through the backend's API, in `agent/api.py`. The model client has a 120-second timeout and no retries of its own.
  - They use `deepseek/deepseek-v4.1-flash` with low reasoning effort by default, or the model in the environment variable `MODEL_NAME` if set, such as `openrouter/free`.
  - Each claim agent run is traced in Langfuse, when `LANGFUSE_PUBLIC_KEY` is set, as a root run in the session `<claim id>-<thread id>`. Langfuse is read back through its v2 observations API.
- `dashboard/`: React, Vite and TypeScript.
- `e2e/`: Playwright tests.
- `data/`: the business data the backend starts from. The agent never sees `data/evals/`, which holds the answer key.

Python 3.12 with uv, all in the root `pyproject.toml`. Node 26. The keys are in `.env`: `OPENROUTER_API_KEY`, `DATABASE_URL` for Supabase, and the Langfuse keys.
