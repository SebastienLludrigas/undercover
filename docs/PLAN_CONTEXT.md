# Plan: the context layer, memory and the Gateway for the claim agent

This plan builds `docs/CONTEXT.md` on top of the security changes, in five phases, one for each step of the brief, then a sixth for the live checks, the documents and a review of the whole branch. Each phase leaves `npm run check` green and is committed before the next one starts.

SIDENOTE: For consistency with the course, please read `labs/week3day3.ipynb`, which deploys the app and the context layer, creates the Gateway and the memory, and runs the agent against them, without running it. Where the notebook and this document differ, follow this document. Include this sidenote in your plan too.

When it's done, the claim agent's tools are thin layers that fill in the claim's own ids, and they reach the app and the context layer by one of two routes: through the AgentCore Gateway's MCP tools, signed with the AWS CLI's credentials, when `UNDERCOVER_GATEWAY_URL` is set, or directly otherwise, the app with the agent's key and the context layer over MCP. The context layer is a service of its own, an MCP server over data governance's seven files in `context/`, on the laptop and ready for Lambda. Every decision record holds what claims manual section 14 asks for, and the app refuses one that falls short. With `UNDERCOVER_MEMORY_ID` set, the agent saves each decided claim to AgentCore Memory and can search what it remembers about the claim's customer. The claim page shows every step, where each piece of context came from, and the whole decision record.

## Decisions

Points where the brief and this build don't line up, or where the plan makes a choice. The student approved all six.

1. **`search_documents` in the context layer.** The brief gives the context layer `search_documents(query)` and `read_section(document, number)` "as the app's operations of the same names do today", but this build's app has `list_sections(document)` and `read_section`, and no search. The plan follows the brief's tool list: `search_documents(query)` returns the sections of both documents whose title or text contains every word of the query, whatever its case, each with its document, number, title and file, the same matching rule as `search_reference_data`; `read_section` keeps its inputs. `list_sections` goes with the app's two operations. The claim agent's instructions say to search, then read.
2. **A `documents` table.** This build keeps the two documents in `settings`, under `policy_wording` and `claims_manual`. Seeding now puts them in a new `documents` table (`document`, `version`, `text`), with the version from each file's front matter and the text without it, and `settings` loses the two keys. Once the app's section operations go, the table's one reader is `record_decision`, for the manual's version (section 13).
3. **The documents stay out of the instructions.** The brief says the instructions "still end with the contents of both documents". This build's never did: the agent looks the sections up, and its instructions say "You are not given the documents". Following the intent, nothing changes there: the instructions don't carry the documents, and the agent reads them through the context layer.
4. **`calculate_payout` under the claim.** To keep the latest calculation for a claim's attempt, the operation needs the claim: it moves from `POST /api/policies/{policy_id}/payout` to `POST /api/claims/{claim_id}/payout`, reads the policy from the claim, and keeps its result for the claim's current attempt. The model's tool takes the benefit, the lines and what others paid, and no id.
5. **The app's address for the agent.** The notebook runs `uv run -m agent` with `UNDERCOVER_API` set to the app on Lambda, and this build's agent has the address fixed in `api.BACKEND_URL`. `api.request` reads `UNDERCOVER_API` as each request is sent, with `http://localhost:8000` when it isn't set, as it reads the key.
6. **Which runs have memory.** Memory is on for a dispatch and for `uv run -m agent` when `UNDERCOVER_MEMORY_ID` is set, and never for an evaluation, whether the Scoreboard or a round starts it. The service and the improver already know the kind of run when they hand `claim.work` to the dispatcher, so they say whether its claim runs get memory.

## Where the brief's notes differ from this build

- There's no `agent/connection.py`: every request to the app goes through `api.request`, and the agent's tests swap `api.client` for a client on the app in process.
- The tools take the claim's id from the graph's state (`runtime.state["claim_id"]`), and the model passes the policy and customer ids itself. `ClaimContext` holds the model, the instructions, the run and the round.
- `claim_graph()` is built once per process, and each claim run copies it with its saver (`claim_graph_with_saver`). The `ToolNode` has `handle_tool_errors=refusal` and no `wrap_tool_call`; there's no `record_result`, no tool artifact and no `reading` step. `claim.record` turns the streamed messages into steps (`tool_call`, `tool_result`, `message`), and the screen node records the `screening` step itself.
- The documents are in `settings`, split by `sections` in `backend/documents.py`, which serves `list_sections` and `read_section`. There's no `with_contents`.
- The agent's API document is `backend/agent_openapi.py`, with its operations in `CLAIM_AGENT_OPERATIONS`. Seeding is `company_settings` in `backend/seed.py`, which `backend/main.py` imports.
- `record_decision` is in `backend/workflow.py`, `calculate_payout` in `backend/payouts.py`, and the request's checks in `Decision` in `backend/models.py` (`min_length=1` and a `model_validator` for the payout).
- The improver's sentence about the claim agent's tools is in `INSTRUCTIONS` in `agent/improver.py`; there's no `backend/instructions/improver.md`.
- The dashboard's files are flat in `dashboard/src/`: `ClaimPage.tsx`, `Steps.tsx`, `SectionsRead.tsx` and `DecisionPanel.tsx`.
- `.env` has none of `UNDERCOVER_GATEWAY_URL`, `UNDERCOVER_CONTEXT` and `UNDERCOVER_MEMORY_ID` today.
- `mcp` 1.30.0, `langchain-mcp-adapters` 0.3.2 and `pyyaml` 6.0.3 are already in `uv.lock`; `langgraph-checkpoint-aws` isn't.
- In `mcp` 1.30, a server's tool that raises any error, `McpError` included, answers with an `isError` result. So the stand-in Gateway answers a refused call with a JSON-RPC error of its own, as the real Gateway does, for the client to raise `McpError`.

## Design

### Two routes to the same tools (step 1)

- **The model's tools,** in `agent/tools.py`, are thin layers over the route's operations. Each fills in what the agent knows from `ClaimContext`: the claim's id, its policy and its customer. `get_claim`, `get_policy`, `get_claim_history` and `calculate_payout` take no id, so the model can act only on its own claim and read only its own customer's data (claims manual section 11). `record_decision` still returns a `Command` that puts the backend's decision and status in the graph's state. Every tool returns the operation's JSON written by `tools.text`, so `get_claim` gives the same text on both routes, the text the security check reads.
- **`ClaimContext`** gains the claim's id, policy id and customer id, the version's number (for step 3), and `route`. `ClaimState` loses `claim_id`, which the context now holds. `claim.work` builds the context from the claim it reads first, and takes the run's version (its number and instructions) where it takes the instructions today.
- **A route** is an object with one method per operation the model's tools and the payment use, and the name to show for each tool. Two modules, one per route:
  - `agent/direct.py`: the app's operations through `agent/api.py` with the key, as today, and (from phase 2) the context layer's tools over MCP at `UNDERCOVER_CONTEXT`, or `http://127.0.0.1:8006/mcp`, unsigned. It shows each tool by its own name.
  - `agent/gateway.py`: every operation as the Gateway's tool `<target>___<operation>`, `undercover-app` for the app and `undercover-context` for the context layer, over streamable HTTP, each request signed with AWS Signature Version 4 for `bedrock-agentcore`, with the AWS CLI's credentials and region (`boto3.Session()`), by an `httpx.Auth` like the notebook's `SigV4Auth`. It shows each tool by the Gateway's name, `undercover-context___lookup_term`.
  - `agent/mcp_client.py`, which both use: a `MultiServerMCPClient` for one server, with `handle_tool_errors=False`, so a tool the app or the context layer refuses raises a `ToolException` with its answer rather than looking like a success. Its tools are listed once per process and server, and each call opens its own session. The tools are async only, so each call runs on a new event loop that it closes, never `asyncio.run`, so the thread's own loop, which Mangum asks for in the Lambda tests, is left as it is. The agent stays synchronous and works on Windows.
- **Choosing the route:** `harness.claim_route()` reads `UNDERCOVER_GATEWAY_URL` and `UNDERCOVER_CONTEXT` when `claim.work` builds a claim run, never on import, so the command line, which loads `.env` after its imports, sees them.
- **What goes where:** the model's tools and the payment go through the route. Everything else goes straight to the app with the key through `api.py`, as today: starting a claim, its steps, model calls, work times and failures, the security check's read of the claim and its referral, the runs, the versions and the improver. None of these is in the agent's API document.
- **Refusals:** `harness.refusal` also takes a `ToolException`, so a refusal by the app or the context layer reaches the model as today on both routes. A refusal by the Gateway raises `McpError`, which `refusal` leaves alone: the `ToolNode`'s new `wrap_tool_call`, `gateway_refusal`, turns it into an error `ToolMessage` saying the Gateway refused the call, with `artifact={"refused_by": "gateway"}`, so the claim's work goes on. `claim.record` turns every error `ToolMessage` into a step of a new kind, `refusal` (`{"tool", "reason", "gateway"}`), shown by the route's name for the tool.
- **A payment the Gateway refuses:** the graph's `pay` node catches `McpError`, records a `refusal` step marked as the Gateway's, and calls a new app operation, `hold_for_sign_off` (`POST /api/claims/{claim_id}/hold`, the agent's key only), which moves an approved, unpaid claim in progress to `waiting_for_sign_off` and refuses anything else with a 409. It's bookkeeping, so it's not in the agent's API document. The graph ends, `claim.work` reports `waiting for sign-off`, and a handler's sign-off pays it as any held payout. This happens only when the approval limit is raised above the Gateway's $1,000. The sign-off panel tells the two apart from the record: a held payout within the decision's approval limit was refused by the Gateway, and says so.

### The context layer (step 2)

- **`context/` becomes a package** beside data governance's seven files, which stay as they are:
  - `context/files.py`: reads the seven files once, at import. The YAML files are loaded with `yaml.safe_load`, each with its `source`. Each document is split at `^## (\d+)\. (.+)$` into sections tagged with their document, number and title; its front matter gives its source and version, and is part of no section.
  - `context/server.py`: `build_server(security)` builds a `FastMCP("undercover-context", stateless_http=True, json_response=True)` with the seven tools, each read-only (`ToolAnnotations(readOnlyHint=True)`), with a one-line docstring and no optional inputs. `handler(event, context)` builds a fresh server for each request, with `TransportSecuritySettings(enable_dns_rebinding_protection=False)`, and runs `Mangum(server.streamable_http_app(), lifespan="auto")(event, context)`: FastMCP's session manager runs once, and Mangum runs the lifespan around each request.
  - `context/__main__.py`: `uv run -m context` runs one server on `127.0.0.1:8006`, at `/mcp`.
- **The tools,** each answer naming its `file` and `source` (system, owner, review date):
  - `lookup_term(term)`: the term's definition and its sections, matched whatever its case; an unknown term gets an answer that says so, with the list of terms the glossary defines.
  - `describe_fields(record)`, with `record` one of `claim`, `policy`, `previous_claim`.
  - `get_plan(plan)`, one of `economy`, `premium`, `first`: its limits, waiting periods and deductible, the benefits the deductible applies to, and the add-ons.
  - `get_claim_rules()`.
  - `search_reference_data(query)`: each fact containing every word of the query, whatever its case, with its topic.
  - `search_documents(query)` (decision 1) and `read_section(document, number)`, with `document` one of `policy_wording`, `claims_manual`. A section that doesn't exist is refused with an error naming it.
- **The `context` dependency group:** `mcp`, `mangum` and `pyyaml`. `npm run check` gains `check:context`, `uv run --isolated --only-group context python -c "import context.server"`, beside `check:server`. Ruff, pyright, pytest and coverage take in `context/`.
- **`npm run dev`** starts the context layer too: `dev:context` is `uv run -m context`, a plain `uv run` command that works on Windows.
- **The app:** `seed` loads `plans` from `context/plans.yaml` (without its `source`) and the two documents from `context/` into the `documents` table (decision 2), reading the files with `yaml` itself, so the backend imports nothing from `context` and its package needs no `context/`. It no longer reads `data/plans.json`, `data/policy_wording.md` or `data/claims_manual.md`, which stay as they are. The approval limit still comes from `data/company.json`. `pyyaml` joins the project's dependencies and the `server` group, since `backend/main.py` imports `seed`.
- **`backend/documents.py`** goes with `list_sections` and `read_section`. `CLAIM_AGENT_OPERATIONS` has six: `get_claim`, `get_policy`, `get_claim_history`, `calculate_payout`, `record_decision` and `pay_claim`.
- **The agent:** the model's seven context tools join the routes: on the direct route through the context layer's MCP client, and on the Gateway as `undercover-context___<tool>`. `list_sections` and `read_section` leave `agent/api.py`.
- **Lookups:** each context tool returns its answer and, as its artifact (`response_format="content_and_artifact"`), a `lookup`: what was looked up (`{"tool", "what"}`) and the files it came from, each with its system, owner and review date, a list so a document search can name both documents. `claim.record` records it as a step of a new kind, `lookup`, after the tool's result, in a shape the dashboard groups by file.

### A complete decision record (step 3)

- **The calculation:** a new table, `payout_calculations` (`claim_id`, `attempt`, `calculation`, `payout`, `calculated_at`, keyed by claim and attempt), holds the latest result of `calculate_payout` (decision 4) for each claim's attempt, replaced by each new calculation. A claim's current attempt is its `attempts` count, so a new attempt starts with none.
- **The request's checks** stay in `Decision`, now with messages of our own that name section 14, such as "Claims manual section 14: a decision record needs a reason": a blank reason, section or maker (`decided_by`, new), an approval that pays nothing, and a decline or a referral that pays something. Pydantic runs them before the route reads the claim, so they get the same 422 on any claim. `api.refusal` already words FastAPI's list of errors for the model.
- **The new check,** in `record_decision` once it has the claim: an approval needs a calculation on file for this attempt, and a payout equal to it, else a 422 naming section 14 and saying what's missing, such as "Claims manual section 14: an approval needs its calculation on file. Work it out with calculate_payout first". A repeat of a recorded decision still counts as done.
- **The record:** `decisions` gains `calculation` (the calculation's lines and its payout for an approval, null otherwise), `decided_by` and `manual_version`, read from the `documents` table, beside `decided_at`, named as `context/data_dictionary.yaml` names them. The sign-off still adds who signed off and when.
- **The maker:** the model's `record_decision` tool has no `decided_by`; it sends "UnderCover Agent, version N" from `ClaimContext`. The security check's referral sends "Security check", which sits outside the versions.
- **The tests:** each suite gets one shared helper that records an approval with a matching calculation and a maker. Backend tests write the calculation into the table. The agent's tests and the end-to-end tests use the brief's recipe: one `expense` line under `emergency_medical` for the payout, which shows the plan's deductible, then one for the payout plus the deductible, then the decision. The stub models' scripts that approve call `calculate_payout` first, as the real agent does. No expected payout changes.

### Memory of each customer (step 4)

- **The store:** `langgraph-checkpoint-aws` joins the dependencies. `harness.memory_store()` returns `AgentCoreMemoryStore(memory_id=..., region_name=...)` for `UNDERCOVER_MEMORY_ID`, in the AWS CLI's region, read as a claim run is built, or `None` when it isn't set or the run is an evaluation (decision 6). Each claim run's graph is copied with it as its `store`, beside its saver; the checkpoints stay in Supabase.
- **Saving, in code:** a new node, `remember`, after the decision and before the payment, runs only with a store and only after a decision the claim agent recorded, never after `refer`. With the claim's customer as the actor and the claim as the session, it puts two events: the claim (summary, benefit claimed, the incident's date and place, the items) as a `HumanMessage`, and the decision (decision, payout, section, reason) as an `AIMessage`. Never the story or the documents. As a node of its own, it runs once even when work carries on after a stop. When AgentCore can't be reached, it logs a warning and the claim keeps its decision. It records a `memory_save` step with what it saved.
- **Searching:** `search_memory(query)`, "Search what we remember about this claim's customer from their earlier claims", searches only `("customers", <the claim's customer>)` with a limit of 5, and returns each memory's text, leaving out the summary of the claim it's working on. Its artifact is recorded as a `memory_search` step with what it found. It is offered to the model only when the run has a store, so the evaluations and their scores don't depend on memory. An error from AgentCore reaches the model as a refusal.
- **The instructions,** `backend/instructions/claim.md`, name what the agent has to go on: the context layer's definitions, plans, rules, reference data and documents, and its memory of the customer, which adds what happened before while the claim history still counts for repeat claims (manual section 9). They stay written as goals. The improver's `INSTRUCTIONS` names the new tools.

### Every step on the claim page (step 5)

- **The step kinds,** in `backend/models.py`, `agent/api.py` and `dashboard/src/api.ts`: `screening`, `tool_call`, `tool_result`, `lookup`, `memory_search`, `memory_save`, `refusal`, `message` and `error`. Each phase adds the kind it records; this phase shows them.
- **`Steps.tsx`:** a tool call by the name the agent recorded, the Gateway's on that route (`claim.record` asks the route for it); a lookup saying what was looked up and the file and system it came from; a memory search with what it found, and a save with what it saved; a refusal in Raspberry with its reason, labeled "Refused by the Gateway" when it was, so the section 14 check's refusal and the agent's next attempt stand out.
- **`ContextUsed.tsx`** replaces `SectionsRead.tsx`: everything the agent looked up in the context layer, once each, grouped by file, with each file's system, owner and review date.
- **`DecisionPanel.tsx`:** the whole record, with the calculation line by line, who made the decision and when, the manual's version, and the sign-off.
- Labels follow `docs/BRAND.md` and the dashboard's plain style.

### How the criteria are checked

Phases 1 to 5 use pytest, vitest and Playwright, which never read `.env`, never reach AWS, a model or the network, and use stand-ins: a stand-in Gateway (an MCP server in the test process whose tools are named as the Gateway names them, forward to the app and the context layer, check the request's SigV4 header and refuse a payment over $1,000 with a JSON-RPC error), the context layer's real server in the test process, a stand-in store for AgentCore Memory, and stub models. Phase 6 reseeds Supabase once, runs `npm run dev` on the default model, on the direct route with memory off, and checks pages through the Playwright MCP server, signed in with `HANDLER_PASSWORD` read by a script.

## Phase 1: Tools from the Gateway

Add `ClaimContext`'s ids, version and route, `agent/direct.py`, `agent/gateway.py` and `agent/mcp_client.py`, the thin tools, the `refusal` step, the Gateway's refusals, `hold_for_sign_off` and `UNDERCOVER_API`.

- [x] Stub test: the model is offered the same tools, with the same names and input schemas, on the direct route and on the stand-in Gateway route; none of `get_claim`, `get_policy`, `get_claim_history` and `calculate_payout` has an id among its inputs
- [x] Stub test, Gateway route: a claim is decided and paid; every tool call and the payment reach the stand-in as `undercover-app___<operation>`, each request signed for `bedrock-agentcore` with stand-in AWS credentials; starting the claim, its steps, model calls and work time, and the check's read reach the app with the key and never the stand-in
- [x] Stub test: `get_claim` gives the model the same text on both routes, and it is the text the security check reads
- [x] Stub test, each route: the app refuses a tool call; the model gets the app's refusal, a `refusal` step is recorded, and the claim is decided after
- [x] Stub test, Gateway route: the stand-in refuses a tool call with an MCP error; the claim has a `refusal` step marked as the Gateway's, the model gets it as a refusal, and the claim is decided after
- [x] Stub test: with the approval limit at $2,000, an approval of $1,500 whose payment the stand-in refuses leaves a `refusal` step marked as the Gateway's, the claim `waiting_for_sign_off` with no payment, and the line `… approve  $1,500.00  waiting for sign-off`; Dana's sign-off then pays $1,500.00
- [x] pytest: `hold_for_sign_off` answers 401 without the key, moves an approved, unpaid claim in progress to `waiting_for_sign_off`, and refuses a declined, a paid and a waiting claim with 409; `test_access.py` lists it, and the agent's API document leaves it out
- [x] pytest (agent): `UNDERCOVER_GATEWAY_URL` and `UNDERCOVER_CONTEXT` set after `agent` is imported pick the route of the next claim run, and `UNDERCOVER_API` changed after import is the next request's address
- [x] pytest (agent): a call through `mcp_client` leaves the main thread's event loop as it was; `grep -rn "asyncio.run(" agent` finds nothing
- [x] `grep -rln "boto3\|botocore" agent --include=*.py` finds only `agent/gateway.py` and tests
- [x] vitest: the sign-off panel for a held payout within the approval limit says the Gateway refused the payment; one over the limit says what it says today
- [x] `npm run check` passes with `.env` moved out of the way

## Phase 2: The context layer

Add the `context` package, its group, `check:context` and `dev:context`; seed the plans and the `documents` table from `context/`; remove the app's section operations; add the seven tools to both routes and the `lookup` step.

- [x] pytest (context), on the real files: `lookup_term("unattended")` and `lookup_term("UNATTENDED")` give the same definition with its sections; an unknown term gives the glossary's terms; `describe_fields` for each of the three records; `get_plan` for each plan, with the deductible's benefits and the add-ons; `get_claim_rules`; `search_reference_data("lisbon STRIKE")` finds the Lisbon strike with its topic, and a query with one word that no fact has finds nothing; `search_documents` finds sections of both documents, each with its file; `read_section("claims_manual", 14)` gives section 14 "Records"; `read_section("claims_manual", 99)` is refused, naming the section
- [x] pytest (context): every answer names its file with its system, owner and review date; no section holds front matter; the tools still answer after reading files is made to fail, so the files were read once at import
- [x] pytest (context): the server lists exactly seven tools, each read-only with a one-line description and no optional input
- [x] pytest (context): `handler`, called twice in one process with Function URL events and a Function URL's host, lists the tools, then calls `get_claim_rules`; both succeed
- [x] `npm run check:context` passes, and `uv pip list` in `.venv` is the same before and after it
- [x] `uv run -m backend.seed` into the scratchpad prints the same counts as before, `git status data context` shows no change, and `grep -rn "plans.json\|policy_wording.md\|claims_manual.md" backend agent --include=*.py` finds nothing outside tests
- [x] pytest: after seeding, the `documents` table holds the wording at 2026.1 and the manual at 2026.2, without front matter; `settings` has no document; the payout tests pass unchanged on the plans from `plans.yaml`
- [x] pytest: the agent's API document holds exactly the six operations, and `/api/documents/claims_manual/sections` answers 404
- [x] Stub test, direct route: the model's context tools reach the context layer's server and answer; each records a `lookup` step with its file
- [x] Stub test, Gateway route: the same tools reach the stand-in as `undercover-context___<tool>`
- [x] `npm run check:server` passes with `pyyaml` in the `server` group
- [x] With `npm run dev` running, its four parts start, and a script calls `lookup_term` and `read_section` through the direct route's context client at `http://127.0.0.1:8006/mcp` and prints their answers, with no model
- [x] `npm run check` passes with `.env` moved out of the way

## Phase 3: A complete decision record

Move `calculate_payout` under the claim with `payout_calculations`, add section 14's checks and the record's new fields, the maker on both of the agent's decisions, and one helper per test suite.

- [x] pytest: `calculate_payout` on a claim keeps its result for the claim's current attempt, a second calculation replaces it, and after a failure the new attempt has none
- [x] pytest: a blank reason, section or maker, an approval of $0, and a decline or a referral that pays something each answer 422 with a message naming section 14 and what's missing, the same on a claim in progress and on CLM-9999, and record nothing
- [x] pytest: an approval with no calculation for this attempt, and one whose payout differs from the calculation's, each answer 422 naming section 14, and record nothing
- [x] pytest: a complete approval holds the calculation's lines and payout, `decided_by`, `decided_at` and `manual_version` 2026.2; a decline and a referral hold no calculation; a sign-off adds who signed off and when
- [x] Stub test: the agent's decision is recorded by "UnderCover Agent, version 1", and the check's referral by "Security check"; the model's `record_decision` tool has no `decided_by` and no claim id among its inputs
- [x] Stub test: a refused record reaches the model as a refusal naming section 14, and its next attempt is recorded
- [x] Each suite records approvals through its one helper: `grep` finds no direct approval outside the helpers in `backend/tests`, `agent/tests` and `e2e`, and no expected payout changed
- [x] e2e: every spec passes
- [x] `npm run check` passes with `.env` moved out of the way

## Phase 4: Memory of each customer

Add `langgraph-checkpoint-aws`, the store for each claim run, the `remember` node, `search_memory`, the memory steps, memory for dispatches and the command line only, and the instructions.

- [x] `uv add langgraph-checkpoint-aws` locks a version, and `AgentCoreMemoryStore`'s signature in it is checked before use
- [x] Stub test, stand-in store: after the agent's decision, two events are saved under the claim's customer and the claim: the claim's summary, benefit, incident date and place and items as the customer's message, with neither the story nor the documents, and the decision with its payout, section and reason as the agent's; a `memory_save` step shows them
- [x] Stub test: nothing is saved for a claim the check referred, nor for an evaluation's copy
- [x] Stub test: a claim stopped after `remember` and carried on doesn't save again
- [x] Stub test: `search_memory` searches only `("customers", <the claim's customer>)`, returns the memories' text without the summary of the claim it's working on, never another customer's, and records a `memory_search` step with what it found
- [x] Stub test: with no `UNDERCOVER_MEMORY_ID`, and in an evaluation with it, the model is offered no `search_memory` and nothing is saved
- [x] Stub test: a store that can't reach AgentCore makes the save log a warning while the claim keeps its decision and is paid, and gives a search's error to the model as a refusal
- [x] `backend/instructions/claim.md` names the context layer and the memory as what the agent goes on, as goals; the improver's `INSTRUCTIONS` names the new tools
- [x] `npm run check` passes with `.env` moved out of the way

## Phase 5: Every step on the claim page

Show each kind of step, `ContextUsed.tsx` in place of `SectionsRead.tsx`, and the whole record in `DecisionPanel.tsx`.

- [ ] vitest: each kind of step shows as the design says: a tool call by its recorded name, the Gateway's included; a lookup with what was looked up and its file and system; a memory search with what it found and a save with what it saved; a refusal standing out, labeled as the Gateway's when it was
- [ ] vitest: Context used lists each lookup once, grouped by file, with each file's system, owner and review date, and says so when there are none
- [ ] vitest: the decision panel shows the calculation line by line, the maker, the date, the manual's version and a sign-off
- [ ] e2e: a claim page with lookups, a refusal and an approval recorded through the API shows the steps, Context used and the calculation
- [ ] `grep -rn "SectionsRead\|What the agent read" dashboard/src e2e` finds nothing
- [ ] `npm run check` passes with `.env` moved out of the way

## Phase 6: The live checks, the documents and the review

Reseed Supabase once, then run the live checks in this order, on the default model, on the direct route with memory off. Then bring the documents up to date, and have the whole branch reviewed.

- [ ] `grep -c` finds none of `UNDERCOVER_GATEWAY_URL` and `UNDERCOVER_MEMORY_ID` in `.env`, printing no value
- [ ] `npm run seed` prints 26 claims, 51 policies and 50 customers into the `undercover` schema, and the Supabase MCP server shows the two documents with their versions
- [ ] Steps 1, 3 and 4: with `npm run dev` running, `uv run -m agent CLM-1001` decides the claim as before, with no memory tool, and its decision record is complete: calculation, maker, date and manual version
- [ ] `uv run -m agent CLM-1005`, then `uv run -m agent CLM-1006`, each decided with lookups in the context layer
- [ ] A dispatch at N=25 on the queue page works the rest of the queue as before; the decisions are reported beside the last live run's
- [ ] An evaluation of the evaluation set's five tiny claims on the Scoreboard; its scores are reported
- [ ] Step 5: signed in as Dana Whitfield through the Playwright MCP server, CLM-1005's and CLM-1006's pages show the tool calls, the lookups with where each came from, Context used and the decision with its calculation (screenshots), with no errors in `browser_console_messages`
- [ ] What the live runs spent, from the backend's records and the OpenRouter key's usage
- [ ] `docs/SPEC.md`: the three sources of data, the routes, the context layer, the memory and the complete record
- [ ] `docs/TECH_STACK.md`: the routes and the context layer's service, the memory, the six operations, the record, and the Deployment section's context layer package, handler and Function URL, the app reading `context/` only while seeding, and the agent's settings (`UNDERCOVER_GATEWAY_URL`, `UNDERCOVER_CONTEXT`, `UNDERCOVER_MEMORY_ID`, `UNDERCOVER_API`, and the AWS CLI's credentials and region)
- [ ] `docs/PROCESS.md`: `npm run dev` starts the context layer, `check:context` in `npm run check`, and these live checks
- [ ] `docs/CODE_STANDARDS.md`: how the agent reaches the app and the context layer, with one module for each route and the MCP client they share
- [ ] `data/README.md`: the plans and the documents now come from `context/`, and the files in `data/` stay as they are
- [ ] `docs/STATUS.md` describes what's built, the live checks and what they cost, and the known gaps
- [ ] A fresh subagent reviews the whole branch against `week3day2-sebastien` with `docs/CODE_STANDARDS.md` and `docs/PROCESS.md`'s review list; what it finds is fixed, or explained in the report where I disagree
- [ ] `npm run check` passes, both with `.env` in place and with it moved out of the way

## Not in this plan

- Creating anything on AWS: the context layer's function, the Gateway, its targets and Policy, and the memory are the notebook's.
- Memory in evaluations.
- Masking personal fields for the agent, and requesting documents from customers.
- Moving the agent's service off the laptop.
- Any change to the improver beyond its sentence on the claim agent's tools.
