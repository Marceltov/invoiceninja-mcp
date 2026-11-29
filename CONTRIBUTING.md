# Contributing

- [Local development environment](#local-development-environment)
  - [Dev fixture credentials](#dev-fixture-credentials)
  - [Talking to the MCP server](#talking-to-the-mcp-server)
  - [Resetting the fixture](#resetting-the-fixture)
- [Running the tests](#running-the-tests)
  - [The easy way: run-tests.sh](#the-easy-way-run-testssh)
  - [Manually](#manually)
- [Tools generated from the OpenAPI spec](#tools-generated-from-the-openapi-spec)

## Local development environment

The repo ships a ready-to-run dev stack: a throwaway Invoice Ninja instance (app + nginx + mysql + redis), plus the MCP server built from local source.

```bash
docker compose up -d --build --wait
python3 scripts/mint_dev_token.py
```

This starts five services (see [`docker-compose.yaml`](docker-compose.yaml)):

| Service | URL | Notes |
| --- | --- | --- |
| `invoiceninja` (nginx) | http://localhost:8082 | Web UI + API (`/api/v1`) |
| `app` | (internal only) | PHP-FPM, Invoice Ninja itself |
| `mysql` / `redis` | (internal only) | App datastores |
| `invoiceninja-mcp` | http://localhost:8081/mcp | MCP endpoint (built from local `Dockerfile`) |

The `invoiceninja-mcp` service is built from your checkout (`SESAMCP` names another base image). After changing anything under `config/`, rebuild with `docker compose up -d --build --wait`.

Check the MCP server is up:

```bash
curl http://localhost:8081/health   # -> ok
```

### Dev fixture credentials

All **committed dev fixture** values, scoped to this disposable instance only — do not reuse them anywhere real.

- **Invoice Ninja web UI:** http://localhost:8082, log in with `admin@example.com` / `invoiceninja-mcp-dev`.
- **API token:** not committed (unlike trillium-mcp's `etapi.token`) — a fresh container boot creates a new admin user, so the token can't be static. Run `python3 scripts/mint_dev_token.py` after bringing the stack up; it writes to [`invoiceninja.token`](invoiceninja.token) (gitignored).

### Talking to the MCP server

Point any MCP client at the endpoint with the dev token:

```bash
claude mcp add invoiceninja-dev --transport http \
  http://localhost:8081/mcp \
  --header "Authorization: Bearer $(cat invoiceninja.token)"
```

### Resetting the fixture

This stack uses named Docker volumes, not a bind-mounted, git-resettable directory like trillium-mcp's `trilium-data/`. To discard all local data and return to a pristine fixture:

```bash
docker compose down -v
docker compose up -d --wait
python3 scripts/mint_dev_token.py
```

## Running the tests

Tests live in `tests/` and come in two kinds:

- **Unit tests** (`tests/test_*.py`) run against a mock Invoice Ninja transport — no running Invoice Ninja required.
- **Live integration tests** (`tests/live/`) drive the real MCP server over HTTP against the running stack. They **auto-skip** when the MCP `/health` endpoint is unreachable.

### The easy way: `run-tests.sh`

[`run-tests.sh`](run-tests.sh) runs the whole suite against a **clean, disposable fixture**. It stops the containers, wipes the fixture volumes, rebuilds and starts them (blocking until every healthcheck passes), mints a fresh dev token, runs `pytest`, then stops the containers and wipes the volumes again — even if a test fails. Extra arguments pass through to pytest:

```bash
./run-tests.sh                  # full suite against a fresh fixture
./run-tests.sh tests/live -q    # just the live tests, quietly
./run-tests.sh -k clients       # a single test by keyword
```

It leaves the stack **stopped** at the end; run `docker compose up -d --wait` to bring it back for interactive work.

### Manually

```bash
uv run pytest        # or: .venv/bin/python -m pytest
```

Without the stack up, the live tests skip and the unit tests still run.

## Tools generated from the OpenAPI spec

Everything the server does is in `config/`: `sesamcp.yaml` (spec, sign-in, what is never a tool) and `overlay.yaml` (what the spec gets wrong). What they can't express becomes a feature of [Sesamcp](https://sesamcp.marceltov.de), never code here. Cover a changed operation with a live test under `tests/live/` and add its operationId to `_TESTED_OPERATIONS` in `tests/test_coverage.py`.
