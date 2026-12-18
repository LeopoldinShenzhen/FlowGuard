"""Expose an allowlist of workflows over MCP, with out-of-process approval."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .demo import demo_session, expense_steps
from .engine import Engine, Workflow
from .signing import approved_by, public_key


def expense_spec() -> Workflow:
    return Workflow("expense", "local-expense-desk", expense_steps())


@dataclass(frozen=True)
class Tool:
    workflow: Workflow
    session: Callable
    fields: tuple[str, ...]
    description: str


def expense_tool(directory: Path) -> Tool:
    return Tool(
        expense_spec(),
        lambda: demo_session(directory),
        ("operation_id", "target", "amount", "memo"),
        "Submit one synthetic expense. Pass strings for operation_id, target, amount and memo. Requires a signed approval.",
    )


def create_server(directory: Path, approver: Path, tools: list[Tool]):
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("FlowGuard")
    engine = Engine(directory)
    trust = public_key(approver)

    @server.tool()
    def operation_status(operation_id: str) -> dict[str, Any]:
        """Return operation progress without business data."""
        return engine.ledger.status(operation_id) or {"state": "unknown"}

    def register(tool: Tool):
        def dispatch(params: dict[str, str], approval: dict) -> dict[str, Any]:
            if set(params) != set(tool.fields):
                raise ValueError(f"Expected fields {tool.fields}")
            check = approved_by(trust, approval)
            if not check(tool.workflow.fingerprint(params)):
                raise PermissionError("Request was not approved")
            with tool.session() as (browser, _, read_rows):
                return engine.run(tool.workflow, params, browser, read_rows, authorize=check)

        @server.tool(name=tool.workflow.name, description=tool.description)
        async def execute(params: dict[str, str], approval: dict) -> dict[str, Any]:
            # Keep synchronous Playwright, including its setup and teardown,
            # on a single worker thread outside the MCP event loop.
            return await asyncio.to_thread(dispatch, params, approval)

    names = [tool.workflow.name for tool in tools] + ["operation_status"]
    if len(names) != len(set(names)):
        raise ValueError("Duplicate workflow name")
    for tool in tools:
        register(tool)
    return server
