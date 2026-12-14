# Invoice Ninja MCP server

> [!IMPORTANT]
> **Archived on 2026-12-14.** This server is no longer maintained. Its successor is **[SesaMCP](https://github.com/Marceltov/sesamcp)** ([docs](https://marceltov.github.io/sesamcp/)), which makes the same tools from Invoice Ninja's OpenAPI spec with a config file instead of code, signs each person in with their own Invoice Ninja login, and can offer the operations through discovery (`search_tools` and call tools) instead of hundreds of tools.

A standalone [MCP](https://modelcontextprotocol.io) server that exposes the [Invoice Ninja](https://invoiceninja.com) v5 REST API as MCP tools. It runs as a **container sidecar** next to your Invoice Ninja instance: nearly every documented API endpoint is turned into an MCP tool at startup via `FastMCP.from_openapi` (**377 tools** against Invoice Ninja 5.13.43, generated from the spec's 379 documented operations — `storeInvoice`, `getClients`, `showInvoice`, `storeClient`, …; the session endpoints `login`/`logout` are excluded), served over streamable **HTTP** so any MCP client connects to it by URL.

Invoice Ninja's published API spec is inaccurate in places (missing fields, wrong types, over-strict required lists), so the generated tools treat it as a hint: request bodies require nothing up front and responses aren't validated against it — Invoice Ninja's own validation errors come back instead. For anything a generated tool can't express, the **`apiRequest`** tool calls any `/api/v1/...` endpoint directly with your token.

## Architecture

The **Invoice Ninja MCP server** (this repo) runs as a container sidecar and talks to Invoice Ninja over the internal Docker network, so Invoice Ninja's API is never exposed publicly on its own. Clients reach the Invoice Ninja MCP server either through a TLS-terminating reverse proxy or directly over a trusted LAN — in both cases the credential they present (an API token, or an OAuth login that mints one) is what Invoice Ninja checks.

## Quick start

**1. Create an API token in Invoice Ninja** — *Settings → Account Management → Integrations → API tokens*. In token mode this is the only credential: the Invoice Ninja MCP server stores no secret and forwards it to Invoice Ninja as `X-API-TOKEN` (alongside a required `X-Requested-With: XMLHttpRequest` header). Each client presents its own token per request.

**2. Add the Invoice Ninja MCP server to your Invoice Ninja's `docker-compose.yaml`** — one service, pulling the prebuilt image, so there's nothing to clone or build:

```yaml
services:
  invoiceninja:
    # ... your existing InvoiceNinja service ...

  invoiceninja-mcp:
    image: ghcr.io/marceltov/invoiceninja-mcp:latest
    container_name: invoiceninja-mcp
    restart: unless-stopped
    environment:
      # Service name of your existing InvoiceNinja on the same compose network.
      INVOICENINJA_SERVER_URL: http://invoiceninja:80
    ports:
      - "8081:8081"
```

Then start it:

```bash
docker compose up -d invoiceninja-mcp
```

Both services share the compose network, so `invoiceninja` resolves to your existing container. If your Invoice Ninja instance runs elsewhere (a separate compose project or host), point `INVOICENINJA_SERVER_URL` at a URL this container can reach and attach it to the right network. The MCP endpoint is then available at `http://localhost:8081/mcp`.

**3. Connect your MCP client** with the token from step 1:

```bash
claude mcp add invoiceninja --scope user --transport http \
  http://localhost:8081/mcp \
  --header "Authorization: YOUR_INVOICENINJA_API_TOKEN"
```

The `--scope user` flag registers the server across **all** your projects. Drop it to fall back to `claude mcp add`'s default **local** scope.

Alternatively, use the provided [`.mcp.json`](.mcp.json), filling in your host and token.

## Claude Code plugin

Using Claude Code? [invoiceninja-plugin](https://github.com/Marceltov/invoiceninja-plugin) adds ready-made skills (clients, invoices, payments, reports) on top of this server and registers it for you.

## Configuration

All configuration is via environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `INVOICENINJA_SERVER_URL` | `http://invoiceninja:80` | Base URL of the Invoice Ninja instance, used **as-is** (the spec's own paths already include `/api/v1`, so no suffix is appended). |
| `MCP_HOST` | `0.0.0.0` | Interface the MCP server binds to. |
| `MCP_PORT` | `8081` | Port the MCP server listens on. |
| `MCP_PATH` | `/mcp` | HTTP path the MCP endpoint is served at. |
| `INVOICENINJA_API_SPEC` | *(unset)* | Path to a fixed OpenAPI spec file; skips the version-matched download (see below). |
| `MCP_ALLOWED_HOSTS` | *(unset = any)* | Comma-separated `Host` allowlist (DNS-rebinding protection). |
| `MCP_FETCH_ALLOWED_HOSTS` | *(unset = tool off)* | Comma-separated hosts `attachDocumentFromUrl` may download from over https, e.g. `paperless.example.com`. |
| `MCP_AUTH_MODE` | *(unset)* | `token`, `oauth` or `both`. Unset means `both` when `MCP_BASE_URL` and `MCP_OAUTH_SECRET` are set, else `token`. |
| `MCP_BASE_URL` | *(unset)* | Public HTTPS URL clients use to reach the server (the OAuth issuer). `localhost` may use http. |
| `MCP_OAUTH_SECRET` | *(unset)* | Any long random string. Encrypts the OAuth store at rest at `/data/oauth`. Changing it logs every client out. |

OAuth login (so app clients connect with only the URL) additionally needs a `/data` volume; see the [docs](https://invoiceninja-mcp.marceltov.de/connecting/).

### Which API spec is used

The tools are generated from the OpenAPI spec that matches **your** Invoice Ninja version. At startup the server reads the instance's version from the `X-APP-VERSION` header of an unauthenticated `/api/v1/ping` and downloads that release's spec from `raw.githubusercontent.com/invoiceninja/invoiceninja/v<version>/openapi/api-docs.yaml`. If that fails (no internet, instance not up, unknown version), it falls back to the bundled spec (currently 5.13.43) and logs a warning. Set `INVOICENINJA_API_SPEC` to pin a file instead, e.g. for offline setups; any Invoice Ninja image contains its own at `/var/www/html/openapi/api-docs.yaml`.

## TLS / reverse proxy

The container serves plain HTTP on `:8081`; terminate TLS at your reverse proxy. Example Caddyfile:

```
your-host {
    reverse_proxy mcp:8081
}
```

## Security

The MCP endpoint grants **full access to your Invoice Ninja instance account** — whatever the token's permissions allow. Every request must carry a valid API token in the `Authorization` header; requests with no `Authorization` header at all are rejected with `401` before reaching any tool. The server never validates the token itself — validity is enforced by Invoice Ninja when the forwarded request reaches the actual API call, and in token mode the server holds no secret of its own (in `oauth`/`both` modes it stores OAuth registrations and the tokens it minted, encrypted at rest). The `/health` endpoint is always unauthenticated (used by the container healthcheck).

The token is sent as `X-API-TOKEN` (alongside `X-Requested-With: XMLHttpRequest`) on every call. Over plain HTTP it travels in cleartext, so either keep traffic on a **trusted network** (e.g. a LAN or the Docker network) or put TLS in front.

By default the server accepts requests for **any** `Host` (DNS-rebinding protection is disabled), so it can be reached by LAN IP or by the domain your reverse proxy forwards. To lock this down, set `MCP_ALLOWED_HOSTS` to a comma-separated list of the host[:port] values you actually use.

If the OpenAPI spec cannot be loaded at startup, the server still starts and completes the MCP handshake, but exposes only a single `startup_error` tool describing how to fix it.

## How it works

`TokenCaptureMiddleware` requires an `Authorization` header on the MCP path and stashes it in a contextvar; `InvoiceNinjaTokenAuth` reads it on the outgoing call, strips a leading `Bearer ` if present, and sets it as `X-API-TOKEN`, alongside a fixed `X-Requested-With: XMLHttpRequest` header. Validity is enforced by Invoice Ninja itself — this server never validates an API token. In `oauth`/`both` modes an OAuth login with the user's Invoice Ninja email and password mints a per-client token (`MCP: <client>`) that is forwarded the same way.

## Contributing

For local development there's a ready-to-run stack — a throwaway Invoice Ninja instance plus the MCP server built from local source. See [CONTRIBUTING.md](CONTRIBUTING.md) for the dev setup and how to run the tests.

## License

Copyright © 2026 Marcel Bruckner.

Licensed under the [GNU Affero General Public License v3.0 or later](LICENSE) (AGPL-3.0-or-later). You may use, modify, and redistribute it, but any modified version — **including one you run as a network service** — must be released under the same license with its source made available to its users, and the original copyright notice preserved. See [LICENSE](LICENSE) for the full terms.
