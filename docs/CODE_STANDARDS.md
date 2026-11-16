# Code standards

1. Keep it simple, do not overcomplicate.
2. Comments only when necessary.
3. Be concise: a short README and no emojis.
4. IMPORTANT: avoid overly defensive code. Handle exceptions only when necessary.
5. Use uv: ALWAYS `uv run`, NEVER `python3`.
6. TypeScript: strict mode, never `any`.
7. One module per concern, named for what it holds. No catch-all module of shared odds and ends, and no module that reaches into another for something that isn't that module's job. In `backend/`, each router holds one area's operations and `main.py` only assembles the app. The improver's operations on the backend live apart from the claim agent's, so the claim agent has no way to the scores or the handlers' decisions.
8. Each client of the backend has its API module, which holds every path to the backend: `agent/api.py` for the claim agent and the dispatcher, with the base URL, `agent/improver_api.py` for the improver, through `api.request`, and `dashboard/src/api.ts`. Nothing else builds a backend URL or path. The dashboard's one Supabase client is in `dashboard/src/auth.ts`. In the same way, the backend reaches the agent's service only through `backend/agent_service.py`, which holds its address.
9. In `agent/`, keep six parts apart: the harness, the tools, UnderCover's workflow, the dispatcher, the improver's workflow and the agent's service. The models, the claim graph and its nodes, its savers, and building and running the claim agent and the improver with its middleware go in `harness.py`; the claim graph's nodes take the place of middleware. Every tool, the claim agent's and the improver's, goes in `tools.py`, working a claim goes in `claim.py`, the dispatcher that works a dispatch or an evaluation with N claim agents at once is `dispatcher.py`, a round's workflow is `improver.py`, and the agent's service, its entry point beside the command line, is `service.py`. What a tool or node needs from its run comes through the runtime context (`context_schema`, `ToolRuntime`), not closures.
10. Use what the framework provides before writing your own, such as LangChain middleware and runtime context, and FastAPI routers and dependencies.
11. An agent's instructions give it a goal, what it works with, and what its work must meet. Never a numbered script of tool calls: if the steps are fixed, write code instead. For business rules, point the agent to the business documents rather than copying them. The improver's recipe is data it follows and improves, so it may be a list of steps; the instructions around it follow this rule.
