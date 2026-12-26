"""Run an actual server process and exercise MCP JSON-RPC over stdio."""

import asyncio
import sys

from mcp import Client, StdioServerParameters


async def exercise(client):
    tools = {item.name for item in (await client.list_tools()).tools}
    assert tools == {"knowledge_lookup", "roi", "action_plan"}
    policy = await client.call_tool("knowledge_lookup", {"query": "approval policy"})
    assert "Human approval" in policy.structured_content["result"]
    plan = await client.call_tool("action_plan", {"request": "send a report"})
    assert any("approval" in step for step in plan.structured_content["result"])

    amounts = dict(revenue_gain=1000, cost_saving=500, implementation_cost=500)
    result = await client.call_tool("roi", amounts)
    assert not result.is_error
    assert result.structured_content == {
        "benefit": 1500,
        "implementation_cost": 500,
        "net_gain": 1000,
        "roi_percent": 200,
    }
    for invalid in (
        {"implementation_cost": 0},
        {"cost_saving": False},
        {"revenue_gain": 1.001},
    ):
        error = await client.call_tool("roi", {**amounts, **invalid})
        assert error.is_error
    another = await client.call_tool(
        "roi", dict(revenue_gain=0.1, cost_saving=0.2, implementation_cost=0.3)
    )
    assert another.structured_content["roi_percent"] == 0


def test_stdio_handshake_and_tools():
    async def check():
        server = StdioServerParameters(
            command=sys.executable, args=["-m", "app.mcp_server", "--stdio"]
        )
        async with Client(server, read_timeout_seconds=90) as client:
            await exercise(client)

    asyncio.run(check())


def test_http_tools_on_loopback(monkeypatch):
    import socket

    import uvicorn

    from app.mcp_server import mcp

    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")

    async def check(sock):
        port = sock.getsockname()[1]
        app = mcp.streamable_http_app(stateless_http=True, json_response=True)
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", ws="none"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(30):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("MCP server exited during startup")
                    await asyncio.sleep(0.01)
            async with Client(f"http://127.0.0.1:{port}/mcp", read_timeout_seconds=30) as client:
                await exercise(client)
        finally:
            server.should_exit = True
            await task

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        asyncio.run(check(sock))
