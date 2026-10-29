# Code standards

1. Keep it simple, do not overcomplicate.
2. Comments only when necessary.
3. Be concise: a short README and no emojis.
4. IMPORTANT: avoid overly defensive code. Handle exceptions only when necessary.
5. Use uv: ALWAYS `uv run`, NEVER `python3`.
6. TypeScript: strict mode, never `any`.
7. One module per concern, named for what it holds. No catch-all module of shared odds and ends, and no module that reaches into another for something that isn't that module's job. In `backend/`, each router holds one area's operations and `main.py` only assembles the app.
8. Each client of the backend has one API module, which holds the base URL and every path to the backend: `agent/api.py` and `dashboard/src/api.ts`. Nothing else builds a backend URL or path.
9. In `agent/`, keep the harness apart from the tools and from UnderCover's workflow. The model, the middleware and building and running the agents go in `harness.py`, every tool goes in `tools.py`, and working a claim and working the queue go in `claim.py` and `queue.py`. What a tool or middleware needs from its run comes through LangChain's runtime context (`context_schema`, `ToolRuntime`), not closures.
10. Use what the framework provides before writing your own, such as LangChain middleware and runtime context, and FastAPI routers and dependencies.
11. An agent's instructions give it a goal, what it works with, and what its work must meet. Never a numbered script of tool calls: if the steps are fixed, write code instead. For business rules, point the agent to the business documents rather than copying them.
