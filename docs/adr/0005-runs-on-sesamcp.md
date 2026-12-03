---
status: accepted
date: 2026-11-29
decision-makers: Marcel Bruckner
---

# Runs on Sesamcp

## Context and Problem Statement

invoiceninja-mcp, paperless-ngx-mcp and karakeep-mcp each carried the same frame: the person's token on every call, the token gate, the error server, health, serving, and the sign-in from mcp-login-oauth (ADR 0004). Sesamcp is that frame as one library and service. Should this server use it?

## Decision Outcome

It runs on Sesamcp 0.1.3. `app/server.py` keeps what is InvoiceNinja's: fetching the spec of the running version and its patches (`parse_spec`: whole-spec fixes, so they stay here rather than becoming a per-operation `normalize`), the login that mints a token per client and deletes it on revoke, and the hand-written tools and route (uploadClient, `POST /upload/{entity}/{id}` with `UploadAuthMiddleware`, attachDocumentFromUrl, apiRequest). The token on every call (`X-API-TOKEN` and `X-Requested-With`), the token gate, the error server, health, the Host allowlist and serving are Sesamcp's. login/logout and the replaced client upload are now `never_exposed`/`replaced` paths instead of route maps. The names the tests use stay, as thin wrappers.

The token prefix `inmcp_` and the store salt are unchanged, so existing sign-ins keep working. The licence stays AGPL-3.0-or-later.

### Consequences

- Good: every tool now starts with its method and path and carries read-only/destructive hints (Sesamcp's describer), which this server never had.
- Good: a 401 or 403 from InvoiceNinja on a generated tool now says what to do (sign in again; widen the token's permissions in Settings, User Management). apiRequest, attachDocumentFromUrl and the upload route opt out (`extensions=RAW`): they return InvoiceNinja's status as data, as before.
- Good: moving here found that Sesamcp's `MCP_ALLOWED_HOSTS` was a silent no-op, the bug this server had already met (its `test_mismatched_host_is_rejected_on_mcp_path`). Fixed in Sesamcp 0.1.3, with `/health` answered in front of the guard.
- Neutral: FastMCP 4.1.4 → 4.2.6 (Sesamcp needs it).
- Neutral: `wrap_app` stays for the tests that build FastMCP's app themselves; `serve` uses Sesamcp's `build_http_app` plus `UploadAuthMiddleware`.
