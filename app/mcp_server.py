"""The MCP surface shares the workflow's local tools. It has no review capability."""

import argparse
from typing import Annotated

from mcp.server import MCPServer
from pydantic import Field

from app.tools import build_action_plan, calculate_roi, search_demo_knowledge

mcp = MCPServer(
    "Business Assistant Tools",
    instructions="Read-only analysis and planning tools. Decisions are recorded through a separate API.",
)

Text = Annotated[str, Field(min_length=2, max_length=6000)]
Amount = Annotated[
    float, Field(strict=True, ge=0, le=9999999999.99, multiple_of=0.01, allow_inf_nan=False)
]
Cost = Annotated[
    float, Field(strict=True, gt=0, le=9999999999.99, multiple_of=0.01, allow_inf_nan=False)
]


@mcp.tool()
def knowledge_lookup(query: Text) -> str:
    """Find entries in a small local business glossary."""
    return search_demo_knowledge(query) or "No matching local knowledge found."


@mcp.tool()
def roi(revenue_gain: Amount, cost_saving: Amount, implementation_cost: Cost) -> dict[str, float]:
    """Return one-period ROI. Costs must be positive and amounts have at most two decimals."""
    return calculate_roi(revenue_gain, cost_saving, implementation_cost)


@mcp.tool()
def action_plan(request: Text) -> list[str]:
    """Prepare a human-reviewable action plan without executing it."""
    return build_action_plan(request)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stdio", action="store_true", help="Use JSON-RPC over standard input and output"
    )
    parser.add_argument("--port", type=int, default=8000, help="Loopback port in HTTP mode")
    args = parser.parse_args()
    if args.stdio:
        mcp.run(transport="stdio")
    else:
        mcp.run(
            transport="streamable-http",
            host="127.0.0.1",
            port=args.port,
            stateless_http=True,
            json_response=True,
        )
