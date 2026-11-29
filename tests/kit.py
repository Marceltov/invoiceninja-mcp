"""The app production serves, with a stand-in for InvoiceNinja."""

from pathlib import Path

import httpx
import httpx2
from sesamcp import testing
from sesamcp.app import build_service_app
from sesamcp.config import Config, load_service_config
from sesamcp.login import build_hooks

CONFIG = Path(__file__).parent.parent / "config"
ENV = {"INVOICENINJA_SERVER_URL": "http://invoiceninja:80"}


def service(**env):
    return load_service_config(CONFIG / "sesamcp.yaml", {**ENV, **env})


def spec_web(version="5.12.55", found=True):
    """InvoiceNinja refusing a ping without a token, and GitHub with that release's spec."""
    spec = (CONFIG / "invoiceninja-api-docs.yaml").read_text()

    def answer(request):
        if request.url.path == "/api/v1/ping":
            return httpx2.Response(403, headers={"X-APP-VERSION": version} if version else {})
        assert request.url.host == "raw.githubusercontent.com"
        return httpx2.Response(200, text=spec) if found else httpx2.Response(404)
    return httpx2.MockTransport(answer)


def app(tmp_path, ninja=lambda r: httpx2.Response(200, json={}), spec=None, **env):
    config = Config(service=service(**env), base_url="https://mcp.example", oauth_secret="s")
    return build_service_app(config, tmp_path / "oauth", env={}, api_transport=httpx2.MockTransport(ninja),
                             spec_transport=spec or spec_web())


def client(app):
    return testing.client(app, "Bearer raw-token")


async def tools(app):
    async with client(app) as c:
        return {t.name: t for t in await c.list_tools()}


def hooks(handler):
    return build_hooks(service(), httpx.AsyncClient(transport=httpx.MockTransport(handler)))
