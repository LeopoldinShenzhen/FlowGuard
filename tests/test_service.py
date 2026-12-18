"""Run the stdio protocol through the installed MCP client and a real browser."""

import asyncio
import os
import sys

import pytest

from flowguard.service import expense_spec
from flowguard.signing import issue_approval, keypair, publish


@pytest.mark.skipif(os.getenv("FLOWGUARD_BROWSER_TESTS") != "1", reason="Requires a browser")
def test_mcp_end_to_end(tmp_path):
    mcp = pytest.importorskip("mcp")
    from mcp.client.stdio import stdio_client

    private = keypair(tmp_path / "operator.key")
    pinned = tmp_path / "operator.pub"
    publish(private, pinned)
    params = {"operation_id": "mcp-01", "amount": "27.99", "memo": "Ticket", "target": "E-25"}
    token = issue_approval(private, expense_spec().fingerprint(params))
    server = mcp.StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "flowguard",
            "--state",
            str(tmp_path / "state"),
            "serve",
            "--approver",
            str(pinned),
        ],
        env={"FLOWGUARD_CHANNEL": os.getenv("FLOWGUARD_CHANNEL", "")},
    )

    async def exercise():
        async with stdio_client(server) as (read, write), mcp.ClientSession(read, write) as session:
            await session.initialize()
            assert {t.name for t in (await session.list_tools()).tools} == {
                "expense",
                "operation_status",
            }
            denied = await session.call_tool(
                "expense", {"params": dict(params, amount="999"), "approval": token}
            )
            assert denied.isError
            result = await session.call_tool("expense", {"params": params, "approval": token})
            assert not result.isError, result.content
            assert result.structuredContent["status"] == "verified"
            status = await session.call_tool("operation_status", {"operation_id": "mcp-01"})
            assert status.structuredContent == {
                "state": "verified",
                "leased": False,
                "operation_id": "mcp-01",
            }

    asyncio.run(exercise())
