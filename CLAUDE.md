# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A standalone MCP server that turns the [InvoiceNinja](https://invoiceninja.com) v5 REST API into MCP tools. It runs as a **container sidecar** next to an InvoiceNinja instance and exposes ~376 tools generated at startup from the OpenAPI spec matching the instance's version, served over streamable **HTTP**.

It has **no code of its own**: the image is [Sesamcp](https://sesamcp.marceltov.de) with `config/` in it (ADR 0006). What the config can't express becomes a feature of Sesamcp, never code here.

## Commands

Development uses `uv` and Docker Compose (at the repo root).

```bash
# Run the full test suite against a fresh, disposable fixture (recommended).
# Wipes fixture volumes, rebuilds+starts the stack, waits for health, mints a
# dev token, runs pytest, then tears down and wipes volumes again — even on
# failure.
./run-tests.sh
./run-tests.sh tests/live -q     # extra args pass through to pytest
./run-tests.sh -k clients        # a single test by keyword

# Manual test run . Live tests auto-skip when the stack is down.
uv run pytest
uv run pytest -k test_behaviour   # single test

# Dev stack: throwaway InvoiceNinja (app+nginx+mysql+redis) + MCP built from
# local source.
docker compose up -d --build --wait
curl http://localhost:8081/health   # -> ok
python3 scripts/mint_dev_token.py   # mint invoiceninja.token

# Reset the fixture to a pristine state (named volumes, not bind mounts —
# "reset" means wiping the volumes, not `git checkout`):
docker compose down -v && docker compose up -d --wait
```

The image is built and pushed to GHCR by `.github/workflows/publish.yml`: every branch push produces a testable image tagged `:<branch>`, and a `v*` tag produces the versioned release plus a GitHub release. No package cleanup: in a multi-arch image the per-platform manifests are untagged versions, and deleting untagged versions broke every release (MarcelBruckner-Homelab/homelab#720).

## Testing on the Trilium host

On the CT that runs production Trilium, ports 8081/8082 belong to two production Trilium instances, so `run-tests.sh` can't bind them there, and a bare `uv run pytest` would probe production Trilium (the live tests skip without `invoiceninja.token`). Run the stack there without host ports, with pytest in the MCP container's network namespace.

## Layout

- `config/sesamcp.yaml`: the server. The login mints a token named `MCP: <client>` with the login's session token; it must **never** call `/logout`, which deletes the person's shared "User Token". Revoking deletes the minted token (InvoiceNinja archives it, and refuses archived ones).
- `config/overlay.yaml`: what InvoiceNinja's spec gets wrong. `test_every_action_finds_its_target` fails when a refreshed spec (`scripts/update_spec.sh`) no longer has one. Every `/{id}/upload` route is PUT in InvoiceNinja, and PHP reads a multipart form of a POST only: hence `_method: PUT`.
- `tests/kit.py`: the app production serves, with a stand-in for InvoiceNinja. `test_tools.py`, `test_sign_in.py`: no network.
- `tests/live/`: pinned to the dev stack, never read from the environment (`test_live_target.py`). `test_coverage.py` requires a live test for every operation in `_TESTED_OPERATIONS`.

## Dev fixture credentials

The seeded InvoiceNinja at http://localhost:8082 uses `admin@example.com` / `invoiceninja-mcp-dev` — a **committed dev fixture credential** (set via `IN_USER_EMAIL`/`IN_PASSWORD` in `docker-compose.yaml`), scoped to the disposable instance, never reuse it anywhere real. The API token itself is *not* committed: it's minted fresh on each fixture bring-up by `scripts/mint_dev_token.py` into `invoiceninja.token` (gitignored) — unlike trillium-mcp's committed `etapi.token`, this one can't be static since a fresh container boot creates a new token.

The dev compose stack also sets `MCP_BASE_URL`/`MCP_OAUTH_SECRET` for the MCP service and mounts a `mcp-oauth:/data` volume, so OAuth works against the fixture.
