---
status: accepted
date: 2026-11-29
decision-makers: Marcel Bruckner
---

# A Sesamcp config, without code of its own

Supersedes the module of ADR 0005, and of ADR 0002 the part about `apiRequest`.

## Context and Problem Statement

ADR 0005 moved this server onto Sesamcp but kept 846 lines of Python, and Sesamcp had parameters that existed only for them. A tool that turns an API into MCP tools without code should not need code for InvoiceNinja.

## Decision Outcome

The repository is `config/sesamcp.yaml`, an OpenAPI Overlay, the bundled spec, and tests. The image is `FROM ghcr.io/marceltov/sesamcp`. Every part of `server.py` has its replacement or its reason to go:

| `server.py` | Now |
|---|---|
| version from `X-APP-VERSION`, that release's spec, bundled fallback | `openapi.spec` with `version_header` |
| `INVOICENINJA_API_SPEC` | dropped: mount a spec over the bundled one, or your own `/config` |
| YAML's numeric keys as strings | Sesamcp does it for every spec |
| 40 missing request bodies, the design's parts, `design_id`, no `required` | `overlay.yaml` |
| a patch applied only where upstream still lacks the body | dropped: an overlay merges. If upstream documents a body, the action is to be removed |
| `X-API-TOKEN`, `X-Requested-With` | `upstream_headers`, `openapi.headers`; they are no parameters of the tools any more |
| `uploadClient` by hand, the other upload tools broken | every upload is a tool, through the overlay (`documents[]`, `_method: PUT`) |
| `attachDocumentFromUrl(entity, id, url)` | the upload tools' `url` (`MCP_FETCH_ALLOWED_HOSTS`). A host with a private address now needs `MCP_FETCH_PRIVATE=true`; 50 MB instead of 25 |
| `POST /upload/{entity}/{id}` | `POST /upload/<tool>?id=` |
| `apiRequest`: fields the spec lacks | passed on by every tool; removed after a live test stored `po_number` and `footer` on a quote |
| `apiRequest`: PDFs | file answers (`actionQuote`, `action=download`) |
| `apiRequest`: a 4xx returned as data | the tool's error, with InvoiceNinja's message |
| `apiRequest`: endpoints missing from the spec | dropped: the overlay can add an operation |
| `preimport` as a tool no client accepts (`files[invoice]`) | removed by the overlay |
| login, minted token named `MCP: <client>`, 100 characters | `login.exchange` in two steps; Sesamcp cuts the client's name at 64 |
| a login answer that is one company instead of a list | dropped: InvoiceNinja's login answers with a list (seen live) |
| InvoiceNinja's own message for a refusal | `reason: [message]` |
| revoke deletes the minted token, never logs out | `revoke` |
| token prefix `inmcp_`, its store salt | dropped: everyone signs in again |
| `MCP_AUTH_MODE` | dropped: OAuth, and a raw API token, always. `MCP_BASE_URL` and `MCP_OAUTH_SECRET` are required |
| `MCP_PATH` | dropped: `/mcp` |
| `MCP_HOST`, `MCP_PORT`, `MCP_ALLOWED_HOSTS`, `/health` | Sesamcp's, unchanged |
| the error server for a wrong auth configuration | dropped: the container stops with the reason in its log. A missing spec still gives `startup_error` |
| runs as root | runs as user 10001: an existing `/data` volume needs that owner |
| live tests that took their target from the environment | pinned to the dev stack: they create and delete clients |

### Consequences

- Good: all 15 uploads work as tools; before, only `uploadClient` did.
- Bad: skills that call `apiRequest`, `attachDocumentFromUrl` or `/upload/{entity}/{id}` change with this (invoiceninja-plugin).
- Bad: a stale `inmcp_` token is passed to InvoiceNinja as a raw token, so an old connector's calls fail until it is reconnected by hand. Tokens the old server minted stay in InvoiceNinja: delete them there.

### Confirmation

36 unit tests on the app production serves, and the whole suite (46) against a throwaway InvoiceNinja with the image: sign-in and revoke, clients, invoices, undeclared fields, a rendered PDF, uploads by tool and by route.
