"""Guard: live tests must only ever target the in-repo throwaway stack."""

import importlib

from tests.live import _client


def test_live_tests_ignore_real_instance_env(monkeypatch):
    monkeypatch.setenv("INVOICENINJA_MCP_URL", "https://real.example/mcp")
    monkeypatch.setenv("INVOICENINJA_API_TOKEN", "real-token")
    try:
        client = importlib.reload(_client)
        assert client.MCP_URL == "http://localhost:8081/mcp" and client.TOKEN != "real-token"
    finally:
        monkeypatch.undo()
        importlib.reload(_client)
