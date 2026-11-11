# Code standards

1. Keep it simple, do not overcomplicate.
2. Comments only when necessary.
3. Be concise: a short README and no emojis.
4. IMPORTANT: avoid overly defensive code. Handle exceptions only when necessary.
5. Use uv: ALWAYS `uv run`, NEVER `python3`.
6. TypeScript: strict mode, never `any`.
7. One module per concern, named for what it holds. No catch-all module of shared odds and ends, and no module that reaches into another for something that isn't that module's job. In `backend/`, each router holds one area's operations and `main.py` only assembles the app.
8. Each client of the backend has one API module, which holds the base URL and every path to the backend: `agent/api.py` and `dashboard/src/api.ts`. Nothing else builds a backend URL or path. In the same way, the backend reaches the agent's service only through `backend/agent_service.py`, which holds its address.
9. In `agent/`, keep five parts apart: the harness, the tools, UnderCover's workflow, the dispatcher and the agent's service. The model, the claim graph and its nodes, its savers, and building and running the claim agent go in `harness.py`; the claim graph's nodes take the place of middleware. Every tool goes in `tools.py`, working a claim goes in `claim.py`, the dispatcher that works a dispatch or an evaluation with N claim agents at once is `dispatcher.py`, and the agent's service, its entry point beside the command line, is `service.py`. What a tool or node needs from its run comes through the runtime context (`context_schema`, `ToolRuntime`), not closures.
10. Use what the framework provides before writing your own, such as LangChain middleware and runtime context, and FastAPI routers and dependencies.
11. An agent's instructions give it a goal, what it works with, and what its work must meet. Never a numbered script of tool calls: if the steps are fixed, write code instead. For business rules, point the agent to the business documents rather than copying them.
