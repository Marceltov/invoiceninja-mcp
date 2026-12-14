# Invoice Ninja MCP

!!! warning "Archived"
    **Archived on 2026-12-14.** This server is no longer maintained. Its successor is **[SesaMCP](https://github.com/Marceltov/sesamcp)** ([docs](https://marceltov.github.io/sesamcp/)), which makes the same tools from Invoice Ninja's OpenAPI spec with a config file instead of code, signs each person in with their own Invoice Ninja login, and can offer the operations through discovery (`search_tools` and call tools) instead of hundreds of tools.

A standalone [MCP](https://modelcontextprotocol.io) server that exposes the [Invoice Ninja](https://invoiceninja.com) v5 REST API as MCP tools, so any MCP client (Claude Code, Claude Desktop, …) can manage clients, invoices, quotes, payments and more.

It runs as a **container sidecar** next to your Invoice Ninja instance and serves **streamable HTTP**. Nearly every documented API endpoint becomes a tool at startup: **377 tools** against Invoice Ninja 5.13.43, generated from the spec's 379 operations (`login`/`logout` are excluded).

<div class="grid cards" markdown>

- :material-rocket-launch: **[Getting started](getting-started.md)** — add one service to your compose file and connect a client.
- :material-key: **[Token or OAuth auth](security.md)** — token mode stores no secret and each client sends its own API token; OAuth mode adds a login that mints a per-client token.
- :material-tools: **[Tools](tools.md)** — generated tools, plus `apiRequest` and `uploadClient`.
- :material-cog: **[Configuration](configuration.md)** — environment variables and spec selection.
- :material-puzzle: **[Claude Code plugin](https://invoiceninja-plugin.marceltov.de/)** — ready-made skills for invoices, clients, payments and reports, on top of this server.

</div>

## Claude Code plugin

Using Claude Code? [invoiceninja-plugin](https://invoiceninja-plugin.marceltov.de/) adds skills that call these tools (find clients, create and send invoices, record payments, run reports) and registers this server for you.

## Why a sidecar

Invoice Ninja's API stays on the internal Docker network. Clients reach the MCP server through a TLS-terminating reverse proxy or a trusted LAN, and the credential they present (an API token, or an OAuth login that mints one) is what Invoice Ninja checks.

## License

[AGPL-3.0-or-later](https://github.com/Marceltov/invoiceninja-mcp/blob/main/LICENSE). Modified versions, including ones run as a network service, must publish their source.
