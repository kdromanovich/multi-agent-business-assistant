# Multi-Agent Business Assistant

[Русский](README_RU.md) · [Recorded run](docs/demo.txt) · [Graph](app/graph.py) · [Recovery tests](tests/test_store.py)

A team wants to send a recommendation about an automation pilot. First it needs the approval rule, the pilot terms and a return-on-investment calculation. **What survives if the planner fails right before review?**

A small FastAPI service runs a sequence of LangGraph specialists. SQLite stores each completed step. The reviewer can accept or reject the exact draft. The assistant has no delivery tool.

## Run a failure and recovery

Use Python 3.12 in a fresh virtual environment. The first install downloads dependencies. All demo data is synthetic and the demo runs locally without provider keys.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -c constraints.txt '.[dev]'
python -m app.workflow_demo
```

If you use uv, you can install only prebuilt dependencies and run the application directly from the checkout.

```bash
uv venv --python 3.12
source .venv/bin/activate
uv pip install --only-binary=:all: -c constraints.txt -r pyproject.toml --extra dev
python -m app.workflow_demo
```

The demo sends requests through FastAPI's in-process test client. It scripts both roles, injects one planner error and opens the same temporary database with a fresh application. The first warning and HTTP 503 are deliberate. The successful specialists run once.

```text
  HTTP 503 | saved: research, document, data
  resume      retry
  action      ok        action_plan
pending_approval
  submitter: HTTP 401
  approved twice | review events: 1 | executed: False
```

[Full stdout with per-step timings](docs/demo.txt) · [Demo source](app/workflow_demo.py)

| Input for one period | What changes | Outcome |
|---|---|---|
| Gain 1,000, savings 500, cost 500 | 200% ROI. Check that estimates do not overlap. | The scripted reviewer approves twice. One decision is stored. |
| Only a year in the document | No figures are inferred from prose. | `needs_input`, no proposal |
| Same benefits, cost 2,000 | −25% ROI. The plan flags a loss. | The scripted reviewer rejects the draft. |

Read `artifacts.action.recommendation` alongside its labeled evidence. The sign of the one-period net amount determines the draft, even if the percentage rounds to zero. A separate checklist covers the requested actions, such as checking recipients before sharing or a recovery path before deletion. These are local rules. No delivery, deletion or payment tool exists.

These figures illustrate arithmetic on made-up amounts. They describe no actual pilot. Use one currency and one period. The calculation is `100 × (gain + savings − cost) / cost`, rounded half up to two decimals with Decimal. Costs must be positive. Amounts accept up to two decimal places.

## How the pieces fit

```mermaid
flowchart LR
    A[Request] --> S[Supervisor]
    S --> R[Local guidance]
    R --> D[Document]
    D --> C[ROI]
    C --> P[Draft with evidence]
    P --> H{Reviewer}
    H -->|accept or reject| V[(Decision)]
    S -.-> DB[(SQLite)]
    R -.-> DB
    D -.-> DB
    C -.-> DB
    P -.-> DB
    DB -. next unfinished step .-> P
```

The diagram shows the full demo path and the restart at the planner. A request can select a subset. The supervisor orders explicit intents and any model suggestion, then the graph follows a cursor. An action is last. A missing document, missing ROI inputs or an unmatched lookup required for a proposal stops the chain. A revised request needs a new ID.

| Specialist | Local demo | Optional live mode |
|---|---|---|
| Supervisor | English and Russian keyword rules | Adds one structured model suggestion. Explicit action intents and supplied ROI survive routing. |
| Research | Exact terms in a three-entry glossary | May summarize matched entries using the model |
| Document | Up to 1,200 characters of supplied text | Model analysis of the supplied text |
| Data | Named ROI inputs or a numeric preview | Same ROI tool. Other data questions may use the model. |
| Action | Combines evidence, calculation-dependent checks and review steps | Same code path. No model can approve or send. |

For policy-dependent drafts, set `"required_articles": ["approval", "automation"]` on the request. The research step checks those IDs even without keywords. The fixture also supports `rag`. A missing ID stops the run at `needs_input`. Without this field, any glossary match can satisfy the lookup. For example, a question about customs and automation may retrieve only the automation entry. A reviewer still needs to check relevance and completeness.

These specialists are ordered functions over shared state. There is no autonomous agent swarm. The glossary is a fixture, the document preview is an excerpt, and keyword routing can miss paraphrases or misread negation. Model-generated text still needs human verification.

## Try both roles over HTTP

Copy `.env.example` to `.env` in a fresh checkout. Its distinct demo placeholders are public. Keep the service on loopback and use synthetic data.

```bash
cp .env.example .env
uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Alternatively run `docker compose up --build` after preparing `.env`. Compose persists SQLite in a named volume. The container runs as a non-root user who needs write access to `/app/data`, including any reused volume. [Open the API docs](http://127.0.0.1:8001/docs).

1. With `x-api-key` set to `API_KEY`, submit `POST /v1/agent/run` using the [sample request](docs/pilot.json).
2. Inspect `plan`, `artifacts`, `trace` and `status`. Use `GET /v1/agent/runs/pilot` to re-read the run. A new ID is generated if omitted. Supply an ID for recovery after a lost connection.
3. With `x-review-key` set to `REVIEWER_KEY`, fetch `GET /v1/agent/runs/pilot/review` and compare the full input document with the excerpt and draft. Copy its `digest`.
4. Using the same reviewer header, call `POST /v1/agent/runs/pilot/decision` with `{"decision":"approved","digest":"<copied value>"}` or choose `rejected`. A retry returns the original decision. A different decision or a stale digest yields HTTP 409.

The two keys represent roles. They do not identify individual people. The API records a decision and stops. The sample is a single shared workspace. Any holder of a role key can access that role's routes across runs.

### Recovery guarantees

[Workflow driver](app/workflow.py) · [Transactions and leases](app/store.py) · [API tests](tests/test_workflow.py)

- A supplied `request_id` fixes the normalized input, mode and configured model. A repeated request reads the existing state. Changed input under the same ID returns 409. An active run returns 202 on replay.
- Application-level checkpoints consume LangGraph updates. Each successful node commits its state, status and trace event together. No database write lock spans a model call.
- A failed step returns HTTP 503 with a run ID and `step_failed`. Call `POST /v1/agent/runs/{run_id}/resume` with the submitter header. After a process crash the current lease must expire first, 90 seconds from the latest checkpoint or acquisition. Only one worker can take over. The previous owner cannot overwrite the new result.
- A step interrupted before commit can run again, including a model request. There is no guarantee of single billing. Failed storage writes may leave a running lease until expiry.
- The trace records tool names, status and elapsed node time. A failed step includes dispatch overhead. Live token counts come from provider metadata when available. Missing counts remain null. The trace omits request bodies and exception messages. SQLite retains input and artifacts in plaintext.

## MCP tools

The graph calls local Python functions directly. A separate MCP v2 server exposes the same `knowledge_lookup`, `roi` and `action_plan` functions. No approval or delivery tools are registered. The server has no authentication. Use local clients only.

```bash
python -m app.mcp_server --stdio
# Or use Streamable HTTP at http://127.0.0.1:8000/mcp
python -m app.mcp_server
```

[Protocol tests](tests/test_mcp_protocol.py) run an official SDK client against a child process over stdio and against a loopback HTTP server. They check discovery, results, invalid amounts and recovery after errors.

## Quote desk without dependencies

```bash
python3 -m app.quote_demo
python3 -m unittest discover -s tests -p 'test_quote_desk.py' -v
```

This separate workflow uses only the Python standard library. The local price book charges USD 19.95 per OPS seat. For ten seats the 5% line discount rounds from 9.975 to 9.98 **before** subtraction.

| Order | Policy | Before tax | Scripted outcome | Sandbox CRM rows |
|---|---|---:|---|---:|
| 10 × OPS | demo-2026.1/OPS/team | USD 189.52 | Approve twice | 1 |
| 9 × OPS | demo-2026.1/OPS/standard | USD 179.55 | Reject | 0 |

Submit `POST /v1/quotes` with `{"request_id":"Q-1","customer_ref":"DEMO","sku":"OPS","units":10}` and the submitter header. Use the reviewer header for `GET /v1/quotes/Q-1/review` and `POST /v1/quotes/Q-1/decision` with the same decision format as above. Read the result at `GET /v1/quotes/Q-1` as the submitter. Frozen terms, the decision and the local CRM reference survive retries. [Quote tests](tests/test_quote_desk.py) include concurrent approvals and rollback on a failed CRM write. No external CRM is connected.

## Verification and boundaries

```bash
ruff check app tests
ruff format --check app tests
python -m pytest -q
```

The suite uses an isolated database, no provider credentials and one random loopback port for MCP. It exercises the live adapter with stubbed replies. It measures no real model quality, cost or latency.

- Keep `DEMO_MODE=true` for free local runs. Live routing and text generation use the OpenAI API and may incur charges. Missing credentials, public example keys in live mode or invalid role configuration trigger HTTP 503 on health and agent execution. Review what data would leave your machine before enabling live mode.
- For compatibility only, demo mode with an empty `REVIEWER_KEY` accepts one submitter key for quote decisions and the old `/approve` route for simple action-only drafts. Compound drafts still require a separate reviewer. Keep both keys configured as shown in the sample.
- SQLite serializes writers. Use this as a single-host reference. A remote action would need its own delivery and idempotency protocol. This repository implements no such transport.

[MIT license](LICENSE)
