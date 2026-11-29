"""Shared helpers for the live integration tests (see conftest.py for the skip)."""

import asyncio
from pathlib import Path

import httpx
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

# Pinned to the in-repo throwaway stack (docker-compose.yaml). Deliberately NOT overridable from the
# environment: these tests create and delete clients and invoices, and a developer's shell may carry the
# URL and token of a real instance.
REPO_ROOT = Path(__file__).resolve().parents[2]
MCP_URL = "http://localhost:8081/mcp"
HEALTH_URL = str(httpx.URL(MCP_URL).copy_with(path="/health", query=None))
TOKEN_FILE = REPO_ROOT / "invoiceninja.token"


def _token() -> str | None:
    """Minted for the dev stack by scripts/mint_dev_token.py."""
    return TOKEN_FILE.read_text().strip() if TOKEN_FILE.exists() else None


TOKEN = _token()

_reachable: bool | None = None


def stack_reachable() -> bool:
    """True if the MCP /health endpoint answers 200 and we have a token.
    Cached so the network probe runs once per session."""
    global _reachable
    if _reachable is None:
        try:
            _reachable = bool(TOKEN) and (
                httpx.get(HEALTH_URL, timeout=2.0).status_code == 200
            )
        except httpx.HTTPError:
            _reachable = False
    return _reachable


def client() -> Client:
    return Client(StreamableHttpTransport(MCP_URL, headers={"Authorization": f"Bearer {TOKEN}"}))


def run_async(coro):
    return asyncio.run(coro)


async def call(tool: str, args: dict | None = None):
    async with client() as c:
        return await c.call_tool(tool, args or {})
