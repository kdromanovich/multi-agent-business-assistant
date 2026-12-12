# Multi-Agent Business Assistant

[![CI](https://github.com/kdromanovich/multi-agent-business-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/kdromanovich/multi-agent-business-assistant/actions/workflows/ci.yml)

[Русская версия](README_RU.md)

A **LangGraph** multi-agent reference backend that routes business requests to specialist agents, persists runs, requires human approval for action-oriented requests, and exposes reusable tools through the **Model Context Protocol (MCP)**.

## Try the quote desk in 30 seconds

A sales rep needs a quote for ten seats. The local price book selects the team tier, computes the line discount and attaches the exact policy reference to a reviewable draft. The reviewer can approve or reject it. The only destination is a **sandbox CRM table in SQLite**.

```bash
python3 -m app.quote_demo
python3 -m unittest discover -s tests -p 'test_quote_desk.py' -v
```

Both commands use Python 3.12 and disposable databases. The CLI scripts both review decisions. The API waits for an explicit decision.

| Request | Selected policy | Discount | Amount before tax | Decision | CRM rows |
|---|---|---:|---:|---|---:|
| 10 × OPS | demo-2026.1/OPS/team | USD 9.98 | USD 189.52 | Approve twice | 1 |
| 9 × OPS | demo-2026.1/OPS/standard | USD 0.00 | USD 179.55 | Reject | 0 |

The synthetic OPS price is USD 19.95 per seat. A 5% team discount on USD 199.50 gives USD 9.975, rounded half up to USD 9.98 **before** subtraction. The workflow uses Python Decimal throughout.

### Reproduce the review in FastAPI

After starting the API, open `/docs` and supply the configured `x-api-key` header. Use synthetic references.

1. `POST /v1/quotes` with `{"request_id":"Q-1","customer_ref":"DEMO","sku":"OPS","units":10}`.
2. Inspect the proposal, the pricing tier and the total in `draft`. Copy the top-level `digest`.
3. `POST /v1/quotes/Q-1/decision` with `{"decision":"approved","digest":"<copied digest>"}`. Replay the same call.
4. `GET /v1/quotes/Q-1` returns a single CRM reference. Changing the decision now yields HTTP 409. Try another request ID for the rejected path.

A request ID fixes the input and frozen terms. A different payload under the same ID is a conflict. A digest binds the review to this request and draft. The decision and CRM write share a SQLite transaction. Tests cover 12 concurrent approval attempts, a forced CRM write failure and safe recovery.

This deterministic workflow sits alongside the LangGraph endpoint and works in either mode. Model output cannot change prices or authorize a write. The shared API key grants access to both steps. Production deployment would require separate reviewer identity and permissions. A remote CRM would require its own idempotency and delivery protocol.

## Architecture

```mermaid
flowchart TD
    U[Client] --> API[FastAPI]
    API --> S[Supervisor]
    S --> R[Research Agent]
    S --> D[Document Agent]
    S --> A[Data Agent]
    S --> X[Action Agent]
    X --> H{Human approval}
    R --> DB[(Run store)]
    D --> DB
    A --> DB
    X --> DB
    T[MCP clients] --> MCP[MCPServer v2]
    MCP --> K[Knowledge / ROI / planning tools]
```

## What it demonstrates

- LangGraph state graph and conditional routing;
- supervisor + specialist agent pattern;
- OpenAI-backed routing and generation in live mode;
- deterministic `DEMO_MODE=true` so the repository runs without paid APIs;
- human-in-the-loop boundary before high-impact actions;
- persisted run/audit state;
- separate MCP v2 server exposing typed tools;
- FastAPI, Docker, integration tests and CI.

## Agents

| Agent | Purpose |
|---|---|
| Research | Finds relevant local knowledge and synthesizes context |
| Document | Analyzes only supplied document/context text |
| Data | Handles numeric/business-analysis requests |
| Action | Creates an action proposal and forces human approval |

## CI verification

The CI suite exercises the FastAPI surface in deterministic demo mode. It verifies API-key protection, supervisor routing, persisted run state, the `pending_approval` safety boundary and the explicit approval transition. Tool-level and routing unit tests run alongside this API integration flow.

## Run the API

```bash
cp .env.example .env
docker compose up --build
```

The default is demo mode. Set `DEMO_MODE=false` and provide `OPENAI_API_KEY` for live LLM routing and specialist responses.

API: `http://localhost:8001/docs`

## Run the MCP server

```bash
pip install -e .
python -m app.mcp_server
```

The MCP server uses the current SDK v2 style and exposes typed tools for knowledge lookup, ROI calculation and action-plan preparation.

## Safety design

The action agent **never performs an external side effect**. It produces a proposal with `pending_approval`, and `/v1/agent/runs/{run_id}/approve` records explicit approval. A real integration can attach execution only after that state transition.

## Scope

This is a portfolio reference implementation, not a claim of a deployed customer production system. Demo mode is intentionally deterministic so reviewers can inspect the architecture and run the API without paid credentials.

## License

MIT
