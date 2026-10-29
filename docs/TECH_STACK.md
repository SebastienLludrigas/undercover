# Tech stack

- `backend/`: FastAPI and SQLite. Every API operation has an `operation_id`, a one-line docstring and no optional inputs. Paying a claim is a separate operation that takes the amount.
- `agent/`: two agents, each LangChain's `create_agent` with middleware, on OpenRouter. No other agent framework.
  - The queue agent runs once per run, with the tools `list_claims`, `update_todos` and `work_claim`. Its entry point takes a run id, and its tools and middleware read the run from LangChain's runtime context (`context_schema`, `ToolRuntime`).
  - The claim agent works one claim on a new thread, with the tools `get_claim`, `get_policy`, `get_claim_history`, `list_sections`, `read_section`, `record_decision` and `pay_claim`. `work_claim` takes a claim id and a run id.
  - Middleware: `ModelRetryMiddleware` on both agents (3 retries with backoff, then the error becomes the model's reply), a `wrap_tool_call` middleware on both that gives a refusal from the backend back to the model as the tool's result, and on the queue agent an `after_model` check that sends it back to work while its run has claims remaining. The model client has a 120-second timeout and no retries of its own.
  - The agents reach claims, documents, runs and their instructions only through the backend's API, in `agent/api.py`.
  - They use `deepseek/deepseek-v4.1-flash` with low reasoning effort by default, or the model in the environment variable `MODEL_NAME` if set, such as `openrouter/free`.
- `dashboard/`: React, Vite and TypeScript.
- `e2e/`: Playwright tests.
- `data/`: the business data the backend starts from. The agent never sees `data/evals/`, which holds the answer key.

Python 3.12 with uv, all in the root `pyproject.toml`. Node 26. The OpenRouter key is `OPENROUTER_API_KEY` in `.env`.
