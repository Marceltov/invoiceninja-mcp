# SPDX-License-Identifier: AGPL-3.0-or-later
#
# invoiceninja-mcp — Standalone MCP server exposing the InvoiceNinja API over HTTP.
# Copyright (C) 2026 Marcel Bruckner
#
# This program is free software: you can redistribute it and/or modify it under
# the terms of the GNU Affero General Public License as published by the Free
# Software Foundation, either version 3 of the License, or (at your option) any
# later version.
#
# This program is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE. See the GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License along
# with this program. If not, see <https://www.gnu.org/licenses/>.
#
# Runs on Sesamcp (https://github.com/Marceltov/sesamcp): the person's token on every call, the token
# gate, describing the tools, the error server and the sign-in come from there. This module keeps what
# is InvoiceNinja's: its spec and the patches it needs, the login that mints a token per client, and
# the upload, attach-from-URL and apiRequest tools.

import base64
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

import httpx2
import uvicorn
import yaml
from fastmcp import FastMCP
from fastmcp.tools import ToolResult
from fastmcp.utilities.types import File
from key_value.aio.protocols import AsyncKeyValue
from mcp.types import TextContent
from sesamcp import server as frame
from sesamcp.signin import BearerPrefixMiddleware, LoginClient, LoginField, LoginOAuthProvider, LoginRejected, build_store
from sesamcp.tools.auth import GrantAuth, TokenCaptureMiddleware, _incoming_auth, strip_scheme  # noqa: F401
from sesamcp.tools.refusal import RAW
from starlette.requests import Request
from starlette.responses import JSONResponse

# All configuration comes from the environment so the server runs cleanly as a
# container sidecar with no command-line arguments.
SERVER_ENV = "INVOICENINJA_SERVER_URL"     # Base URL of the InvoiceNinja instance
SPEC_ENV = "INVOICENINJA_API_SPEC"         # Override path to the OpenAPI spec
MCP_HOST_ENV = "MCP_HOST"                  # Interface the MCP server binds to
MCP_PORT_ENV = "MCP_PORT"                  # Port the MCP server listens on
MCP_PATH_ENV = "MCP_PATH"                  # HTTP path the MCP endpoint is served at
MCP_ALLOWED_HOSTS_ENV = "MCP_ALLOWED_HOSTS"  # comma-separated Host allowlist

AUTH_MODE_ENV = "MCP_AUTH_MODE"            # token | oauth | both (see resolve_auth_mode)
BASE_URL_ENV = "MCP_BASE_URL"              # public URL clients reach us at (OAuth issuer)
OAUTH_SECRET_ENV = "MCP_OAUTH_SECRET"      # encrypts the OAuth store at rest
FETCH_HOSTS_ENV = "MCP_FETCH_ALLOWED_HOSTS"  # hosts attachDocumentFromUrl may download from

DEFAULT_SERVER_URL = "http://invoiceninja:80"
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8081
DEFAULT_PATH = "/mcp"
MAX_FETCH_BYTES = 25 * 1024 * 1024
HEALTH_PATH = "/health"

AUTH_MODES = ("token", "oauth", "both")
OAUTH_STORE_DIR = Path("/data/oauth")      # mount a volume at /data to keep logins

# OAuth (see build_oauth_provider). Issued codes/tokens carry this prefix so
# a stale one is recognizably ours and never mistaken for a raw InvoiceNinja token.
OAUTH_TOKEN_PREFIX = "inmcp_"
# Salt of the encrypted store. "-v2" since mcp-login-oauth (now Sesamcp's sign-in): entries written by the
# old in-repo provider have another shape, so they must decrypt to misses (clients
# log in again) rather than be read.
OAUTH_STORE_SALT = "invoiceninja-mcp-oauth-v2"
# InvoiceNinja's limit on a token's name.
TOKEN_NAME_MAX = 100

def headers_for(grant: dict) -> dict[str, str]:
    """InvoiceNinja takes the raw token as X-API-TOKEN, not Authorization. X-Requested-With is set too:
    InvoiceNinja's developer docs call it required on API calls, and it costs nothing where it isn't."""
    return {"X-API-TOKEN": strip_scheme(grant["api_token"]), "X-Requested-With": "XMLHttpRequest"}


def InvoiceNinjaTokenAuth() -> GrantAuth:  # noqa: N802 — the name the tests use
    """Every call to InvoiceNinja carries the signed-in person's token (sesamcp's GrantAuth): the
    OAuth grant's `api_token`, or in token mode the raw client header."""
    return GrantAuth(headers_for, static_variable="api_token")


def _invoiceninja_error(response: httpx2.Response) -> str:
    """A human sentence for a failed InvoiceNinja call."""
    try:
        message = response.json().get("message")
    except (ValueError, AttributeError):
        message = None
    if isinstance(message, str) and message:
        return message
    return f"InvoiceNinja rejected the request (HTTP {response.status_code})."


# The InvoiceNinja OpenAPI spec ships alongside this server (baked into the
# image). Tools are generated from it at startup.
DEFAULT_SPEC = Path(__file__).parent / "invoiceninja-api-docs.yaml"


def _stringify_keys(obj):
    """Recursively coerce dict keys to strings.

    OpenAPI is a JSON format (JSON only has string keys), but this spec is
    authored as YAML, and YAML's default resolver parses unquoted numeric
    map keys -- e.g. the `200:`/`401:`/... status codes under `responses` --
    as ints rather than strings. The OpenAPI/pydantic validator FastMCP uses
    requires string keys, so we normalize back to JSON's key model here.
    """
    if isinstance(obj, dict):
        return {str(k): _stringify_keys(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_stringify_keys(v) for v in obj]
    return obj


# operationId -> components/schemas name, for write operations the upstream
# spec documents with no requestBody at all (see _patch_missing_request_bodies).
# Each schema name was chosen to match the sibling operation on the same
# resource that *does* document a body (e.g. updateInvoice takes the same
# InvoiceRequest storeInvoice does; updateCompany/storeCompany have no such
# sibling anywhere, so both fall back to the plain response schema, Company,
# the same way the spec's own storePaymentTerm/storeTaskStatus do).
_MISSING_REQUEST_BODY_SCHEMAS = {
    "storeBankIntegration": "BankIntegration",
    "updateBankIntegration": "BankIntegration",
    "storeBankTransaction": "BankTransaction",
    "updateBankTransaction": "BankTransaction",
    "storeBankTransactionRule": "BankTransactionRule",
    "updateBankTransactionRule": "BankTransactionRule",
    "storeClientGatewayToken": "ClientGatewayToken",
    "updateClientGatewayToken": "ClientGatewayToken",
    "storeCompany": "Company",
    "updateCompany": "Company",
    "storeCompanyGateway": "CompanyGateway",
    "updateCompanyGateway": "CompanyGateway",
    "updateCompanyUser": "CompanyUser",
    "storeDesign": "Design",
    "updateDesign": "Design",
    "storeExpenseCategory": "ExpenseCategory",
    "updateExpenseCategory": "ExpenseCategory",
    "storeExpense": "Expense",
    "updateExpense": "Expense",
    "storeGroupSetting": "GroupSetting",
    "updateGroupSetting": "GroupSetting",
    "updatePaymentTerm": "PaymentTerm",
    "storeRecurringExpense": "RecurringExpense",
    "updateRecurringExpense": "RecurringExpense",
    "storeRecurringQuote": "RecurringQuote",
    "updateRecurringQuote": "RecurringQuote",
    "storeSubscription": "Subscription",
    "updateSubscription": "Subscription",
    "updateTaskStatus": "TaskStatus",
    "updateTaxRate": "TaxRate",
    "storeToken": "CompanyToken",
    "updateToken": "CompanyToken",
    "storeUser": "User",
    "updateUser": "User",
    "storeWebhook": "Webhook",
    "updateWebhook": "Webhook",
    "updateCredit": "CreditRequest",
    "updateRecurringInvoice": "RecurringInvoiceRequest",
    "updateInvoice": "InvoiceRequest",
    "updatePayment": "PaymentRequest",
}


def _patch_missing_request_bodies(spec: dict) -> None:
    """Fill in the requestBody the upstream spec omits for ~40 core CRUD
    write endpoints (companies, invoices, payments, users, webhooks, ...).

    Without this, FastMCP.from_openapi still generates a tool for e.g.
    `updateCompany` or `updateInvoice` -- it just has no body parameters at
    all, so calls silently no-op (200 OK, nothing changed) with no error to
    signal why. Verified by diffing every POST/PUT/PATCH operation in the
    bundled spec against whether it declares a requestBody: 40 CRUD
    operations don't, where a sibling operation on the same resource (or an
    equivalent resource, e.g. PaymentTerm/TaskStatus's own store operations)
    proves what shape the body should be. The remaining ~29 bodyless
    POST operations (refresh, webhooks, migration, self-update, invites,
    ...) are left untouched: those are genuinely parameterless actions, not
    another instance of this bug.

    Applied in-memory to the parsed spec after every load (see load_spec),
    not as an edit to the YAML file, because that file is periodically
    re-fetched from upstream and would silently drop a hand-edit on the next
    refresh. Each operationId is patched only if it's still missing a
    requestBody and its target schema still exists, so this is a no-op (not
    an error) if upstream ever documents these properly or renames a schema.
    """
    schemas = spec.get("components", {}).get("schemas", {})
    for methods in spec.get("paths", {}).values():
        if not isinstance(methods, dict):
            continue
        for op in methods.values():
            if not isinstance(op, dict):
                continue
            operation_id = op.get("operationId")
            schema_name = _MISSING_REQUEST_BODY_SCHEMAS.get(operation_id)
            if schema_name is None or "requestBody" in op:
                continue
            if schema_name not in schemas:
                print(
                    f"Warning: skipping requestBody patch for {operation_id!r} "
                    f"-- schema {schema_name!r} no longer exists in the spec.",
                    file=sys.stderr,
                )
                continue
            op["requestBody"] = {
                "required": True,
                "content": {
                    "application/json": {
                        "schema": {"$ref": f"#/components/schemas/{schema_name}"}
                    }
                },
            }


_DESIGN_PARTS = ("includes", "header", "body", "product", "task", "footer")


def _patch_design_schema(spec: dict) -> None:
    """Retype Design.design from string to the object InvoiceNinja uses.

    The spec documents it as a single HTML string, but InvoiceNinja stores
    (and getDesigns returns) an object of template parts -- includes (CSS),
    header, body, product, task, footer. With the string type,
    storeDesign/updateDesign couldn't send a working design at all.
    In-memory for the same reason as _patch_missing_request_bodies.
    """
    design = spec.get("components", {}).get("schemas", {}).get("Design")
    if design is None:
        return
    design.setdefault("properties", {})["design"] = {
        "description": "Template parts; `includes` holds the <style> block.",
        "type": "object",
        "properties": {part: {"type": "string"} for part in _DESIGN_PARTS},
    }


# Document write operations whose bodies omit design_id although the entity
# (Invoice, Quote, ...) carries it and InvoiceNinja accepts it on write.
_DESIGNABLE_WRITE_OPS = {
    f"{verb}{entity}"
    for verb in ("store", "update")
    for entity in ("Invoice", "Quote", "Credit", "RecurringInvoice",
                   "RecurringQuote", "PurchaseOrder")
}
def _patch_request_bodies(spec: dict) -> None:
    """Treat request body schemas as hints, not gates.

    The spec's `required` lists are unreliable (updateQuote demanded
    date/due_date, blocking quotes that have none), and InvoiceNinja
    validates every body itself with real error messages -- so drop them.
    Also add design_id to document write bodies, which omit it although the
    entities carry it. Fields the spec lacks entirely are what apiRequest is for.
    """
    schemas = spec.get("components", {}).get("schemas", {})
    for methods in spec.get("paths", {}).values():
        if not isinstance(methods, dict):
            continue
        for op in methods.values():
            if not isinstance(op, dict):
                continue
            body = (op.get("requestBody", {}).get("content", {})
                    .get("application/json", {}).get("schema"))
            if not isinstance(body, dict):
                continue
            ref = body.get("$ref", "")
            if ref:
                body = schemas.get(ref.rsplit("/", 1)[-1], {})
            body.pop("required", None)
            if op.get("operationId") in _DESIGNABLE_WRITE_OPS:
                body.setdefault("properties", {}).setdefault("design_id", {
                    "description": "Hashed ID of the design to render this document with.",
                    "type": "string",
                })


def parse_spec(text: str, source: str) -> dict:
    """Parse InvoiceNinja OpenAPI spec text into a patched dict.

    The spec ships as YAML; because YAML is a superset of JSON this also
    parses a JSON spec, so either format works.
    """
    if not text.strip():
        raise RuntimeError(
            f"OpenAPI spec at {source} is empty -- populate it with the "
            f"InvoiceNinja OpenAPI spec."
        )
    spec = yaml.safe_load(text)
    if not isinstance(spec, dict):
        raise RuntimeError(f"OpenAPI spec at {source} is not a valid mapping.")
    spec = _stringify_keys(spec)
    _patch_missing_request_bodies(spec)
    _patch_design_schema(spec)
    _patch_request_bodies(spec)
    return spec


def load_spec(spec_path: Path) -> dict:
    """Parse the on-disk InvoiceNinja OpenAPI spec into a dict."""
    if not spec_path.exists():
        raise RuntimeError(f"OpenAPI spec not found at {spec_path}.")
    return parse_spec(spec_path.read_text(), str(spec_path))


# InvoiceNinja publishes its spec per release tag; the file at a tag is
# byte-identical to the one baked into that version's image.
UPSTREAM_SPEC_URL = (
    "https://raw.githubusercontent.com/invoiceninja/invoiceninja/"
    "v{version}/openapi/api-docs.yaml"
)


def fetch_instance_spec(
    server_url: str,
    http: httpx2.Client,
    attempts: int = 5,
    retry_delay: float = 3,
) -> dict | None:
    """Fetch the upstream spec matching the running instance's version.

    InvoiceNinja sends `X-APP-VERSION` on every API response -- even a 403
    to an unauthenticated ping -- so no token is needed. Retries the ping a
    few times because the sidecar often starts before InvoiceNinja is up.
    Returns None (caller falls back to the bundled spec) on any failure:
    no internet, unknown version tag, instance unreachable.
    """
    version = None
    for attempt in range(attempts):
        try:
            response = http.get(
                f"{server_url}/api/v1/ping",
                headers={"X-Requested-With": "XMLHttpRequest"},
            )
            version = response.headers.get("X-APP-VERSION")
            break
        except httpx2.HTTPError as e:
            if attempt == attempts - 1:
                print(f"Warning: InvoiceNinja unreachable for version check: {e}",
                      file=sys.stderr)
                return None
            time.sleep(retry_delay)
    if not version:
        print("Warning: InvoiceNinja sent no X-APP-VERSION header.", file=sys.stderr)
        return None
    url = UPSTREAM_SPEC_URL.format(version=version)
    try:
        response = http.get(url)
        response.raise_for_status()
        spec = parse_spec(response.text, url)
    except (httpx2.HTTPError, RuntimeError, yaml.YAMLError) as e:
        print(f"Warning: could not load spec for InvoiceNinja {version}: {e}",
              file=sys.stderr)
        return None
    print(f"Using OpenAPI spec for InvoiceNinja {version} from {url}", file=sys.stderr)
    return spec


def resolve_spec(server_url: str) -> dict:
    """Pick the spec to build tools from.

    An explicit INVOICENINJA_API_SPEC file always wins (offline setups,
    pinned deployments); otherwise the spec matching the instance's version,
    falling back to the bundled one.
    """
    if os.environ.get(SPEC_ENV):
        return load_spec(Path(os.environ[SPEC_ENV]))
    with httpx2.Client(timeout=30, follow_redirects=True) as http:
        spec = fetch_instance_spec(server_url, http)
    if spec is not None:
        return spec
    print(f"Falling back to the bundled OpenAPI spec at {DEFAULT_SPEC}.",
          file=sys.stderr)
    return load_spec(DEFAULT_SPEC)


def resolve_auth_mode() -> str:
    """token / oauth / both from MCP_AUTH_MODE (sesamcp.server.resolve_auth_mode): unset means `both`
    when OAuth is configured, else `token`, so an existing deployment keeps working after an update."""
    return frame.resolve_auth_mode(os.environ)


def validate_base_url() -> str:
    """MCP_BASE_URL as an OAuth issuer: HTTPS, or plain http for localhost only."""
    return frame.validate_base_url(os.environ[BASE_URL_ENV])


def build_oauth_store() -> AsyncKeyValue:
    """Fernet-encrypted file store under OAUTH_STORE_DIR (Sesamcp's sign-in)."""
    return build_store(OAUTH_STORE_DIR, os.environ[OAUTH_SECRET_ENV], OAUTH_STORE_SALT)


def _api_client() -> httpx2.AsyncClient:
    """Unauthenticated client for the login exchange: /api/v1/login and /api/v1/tokens."""
    server_url = os.environ.get(SERVER_ENV, DEFAULT_SERVER_URL).rstrip("/")
    return httpx2.AsyncClient(
        base_url=server_url,
        headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"},
        timeout=60,
    )


LOGIN_FIELDS = [
    LoginField("email", "Email", type="email", required=True, autocomplete="username"),
    LoginField("password", "Password", type="password", required=True,
               autocomplete="current-password"),
    LoginField("one_time_password", "2FA code (only if enabled)",
               autocomplete="one-time-code", inputmode="numeric"),
]


def build_oauth_provider(
    mode: str,
    api: httpx2.AsyncClient | None = None,
    store: AsyncKeyValue | None = None,
) -> LoginOAuthProvider:
    """OAuth whose login is the InvoiceNinja email, password and 2FA code
    (Sesamcp's sign-in).

    The login mints a dedicated API token named `MCP: <client name>`, so each
    client is visible and revocable in InvoiceNinja; that token and its id are
    the grant, read by InvoiceNinjaTokenAuth. Revoking deletes the token, never
    /logout: the session token from /login is the user's shared "User Token",
    and logging out would invalidate it. In `both` mode a bearer that isn't one
    of ours is forwarded as a raw API token; InvoiceNinja judges it. `api` and
    `store` are injectable for testing.
    """
    api = api or _api_client()

    async def check_login(form, client: LoginClient) -> dict:
        # Credentials go straight to InvoiceNinja and are never stored or logged.
        credentials = {"email": form["email"], "password": form["password"]}
        if form["one_time_password"]:
            credentials["one_time_password"] = form["one_time_password"]
        login = await api.post("/api/v1/login", json=credentials)
        if not login.is_success:
            raise LoginRejected(_invoiceninja_error(login))
        try:
            data = login.json()["data"]
            entry = data[0] if isinstance(data, list) else data
            session_token = entry["token"]["token"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise LoginRejected("InvoiceNinja returned no company to log in to.") from None

        name = f"MCP: {client.client_name}"[:TOKEN_NAME_MAX]
        minted = await api.post("/api/v1/tokens", json={"name": name},
                                headers={"X-API-TOKEN": session_token})
        if not minted.is_success:
            raise LoginRejected(_invoiceninja_error(minted))
        try:
            token = minted.json()["data"]
            return {"api_token": token["token"], "token_id": token["id"]}
        except (ValueError, KeyError, TypeError):
            raise LoginRejected("InvoiceNinja did not return the new API token.") from None

    async def on_revoke(grant: dict) -> None:
        # ponytail: a client that never comes back leaves its minted token in
        # InvoiceNinja after the refresh TTL; delete it there by hand (Settings ->
        # API tokens), or add a sweeper over expired refresh entries if that grows.
        if grant.get("token_id"):
            await api.delete(f"/api/v1/tokens/{grant['token_id']}",
                             headers={"X-API-TOKEN": grant["api_token"]})

    async def verify_static(token: str) -> dict:
        return {"api_token": token, "token_id": None}

    return LoginOAuthProvider(
        base_url=validate_base_url(),
        store=store if store is not None else build_oauth_store(),
        service_name="InvoiceNinja",
        fields=LOGIN_FIELDS,
        check_login=check_login,
        on_revoke=on_revoke,
        verify_static=verify_static if mode == "both" else None,
        token_prefix=OAUTH_TOKEN_PREFIX,
    )


def _upload_entities(spec: dict) -> set[str]:
    """Entities with a `/{id}/upload` route in the spec (expenses, invoices, ...)."""
    return {
        m.group(1)
        for path in spec.get("paths", {})
        if (m := re.fullmatch(r"/api/v1/([a-z_]+)/\{id\}/upload", path))
    }


def register_upload_route(mcp: FastMCP, client: httpx2.AsyncClient, spec: dict) -> None:
    """Add `POST /upload/{entity}/{id}`: a plain multipart endpoint for attaching
    files to any InvoiceNinja entity that has a `/{id}/upload` route.

    MCP tools can only carry a file as base64 inside the model's own output,
    which is impractical for a receipt photo or PDF. This route lets a client
    send the bytes over plain HTTP instead (`curl -F documents[]=@receipt.pdf`),
    with the same `Authorization` header the MCP endpoint needs (enforced by
    TokenCaptureMiddleware). It forwards to InvoiceNinja the way uploadClient
    does: a POST carrying `_method=PUT`. Only entities whose upload route is in
    the spec are accepted.
    """
    entities = _upload_entities(spec)

    @mcp.custom_route("/upload/{entity}/{id}", methods=["POST"])
    async def upload(request: Request):
        entity, id_ = request.path_params["entity"], request.path_params["id"]
        if entity not in entities or not re.fullmatch(r"[A-Za-z0-9]+", id_):
            return JSONResponse({"error": f"cannot upload to {entity!r}/{id_!r}"}, 404)
        form = await request.form()
        files = [
            ("documents[]", (f.filename, await f.read(), f.content_type))
            for key, f in form.multi_items()
            if key in ("documents", "documents[]") and hasattr(f, "filename")
        ]
        if not files:
            return JSONResponse({"error": "send at least one file as 'documents'"}, 400)
        response = await client.post(
            f"/api/v1/{entity}/{id_}/upload",
            files=[*files, ("_method", (None, "PUT"))],
            extensions=RAW,  # InvoiceNinja's answer, 401/403 included, is this route's answer
        )
        return JSONResponse(
            response.json() if response.headers.get("content-type", "").startswith("application/json")
            else {"body": response.text},
            response.status_code,
        )


def _fetch_allowed_hosts() -> set[str]:
    raw = os.environ.get(FETCH_HOSTS_ENV, "")
    return {h.strip().lower() for h in raw.split(",") if h.strip()}


def _download_filename(response: httpx2.Response, url: str) -> str:
    disposition = response.headers.get("content-disposition", "")
    if m := re.search(r"filename\*=UTF-8''([^;]+)", disposition, re.I):
        return unquote(m.group(1))
    if m := re.search(r'filename="?([^";]+)"?', disposition, re.I):
        return m.group(1)
    return unquote(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]) or "download"


def register_attach_from_url_tool(
    mcp: FastMCP,
    client: httpx2.AsyncClient,
    spec: dict,
    fetcher: httpx2.AsyncClient | None = None,
) -> None:
    """Register attachDocumentFromUrl: the server downloads a file and uploads
    it to an entity, so the bytes never pass through the model.

    The `/upload/{entity}/{id}` route needs the caller to hold the file and the
    bearer, which a claude.ai connector session has neither of; base64 in a
    tool call costs about a token per byte. Fetching server-side fixes both,
    e.g. from a Paperless-ngx share link. Only registered when
    MCP_FETCH_ALLOWED_HOSTS is set, and only https URLs on those hosts are
    fetched, without following redirects, so the tool can't be aimed at the
    internal network. The fetcher is a separate client without
    InvoiceNinjaTokenAuth: the caller's token must never leave for the
    download host.
    """
    hosts = _fetch_allowed_hosts()
    if not hosts:
        return
    entities = _upload_entities(spec)
    fetcher = fetcher or httpx2.AsyncClient(timeout=60, follow_redirects=False)

    @mcp.tool(name="attachDocumentFromUrl")
    async def attach_document_from_url(
        entity: str, id: str, url: str, filename: str | None = None
    ) -> dict:
        """Download a file from `url` and attach it to an InvoiceNinja entity.

        `entity` is the API collection name, e.g. "expenses", "invoices",
        "vendors". `url` must be https on a host listed in
        MCP_FETCH_ALLOWED_HOSTS (e.g. a Paperless-ngx share link). `filename`
        overrides the name taken from the download; InvoiceNinja infers the
        file type from its extension. Returns {"status", "filename", "size",
        "body"} with InvoiceNinja's response.
        """
        if entity not in entities:
            raise ValueError(f"cannot upload to {entity!r}; one of {sorted(entities)}")
        if not re.fullmatch(r"[A-Za-z0-9]+", id):
            raise ValueError(f"invalid id {id!r}")
        parts = urlsplit(url)
        if parts.scheme != "https" or (parts.hostname or "").lower() not in hosts:
            raise ValueError(f"url must be https on one of {sorted(hosts)}")

        async with fetcher.stream("GET", url) as download:
            if download.status_code != 200:
                raise ValueError(f"download failed: HTTP {download.status_code}")
            content = b""
            async for chunk in download.aiter_bytes():
                content += chunk
                if len(content) > MAX_FETCH_BYTES:
                    raise ValueError(f"file is larger than {MAX_FETCH_BYTES} bytes")
            name = filename or _download_filename(download, url)
            content_type = download.headers.get("content-type", "application/octet-stream")

        response = await client.post(
            f"/api/v1/{entity}/{id}/upload",
            files=[("documents[]", (name, content, content_type)), ("_method", (None, "PUT"))],
            extensions=RAW,  # the status comes back as data
        )
        try:
            body = response.json()
        except ValueError:
            body = response.text
        return {"status": response.status_code, "filename": name, "size": len(content), "body": body}


_API_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")


def _is_binary(content_type: str) -> bool:
    """Anything that isn't JSON or text: PDFs, images, zip exports, ..."""
    return bool(content_type) and not (
        content_type.startswith("text/")
        or content_type == "application/json"
        or content_type.endswith("+json")
    )


def _binary_result(response: httpx2.Response, content_type: str) -> ToolResult:
    """Return a binary response as an embedded file instead of mangled text,
    so a client can actually open e.g. a rendered invoice PDF."""
    filename = response.headers.get("content-disposition", "")
    filename = filename.split("filename=")[-1].strip('"; ') if "filename=" in filename else "download"
    meta = {"status": response.status_code, "content_type": content_type,
            "filename": filename, "size": len(response.content)}
    return ToolResult(
        content=[
            TextContent(type="text", text=json.dumps(meta)),
            File(data=response.content, name=filename).to_resource_content(mime_type=content_type),
        ],
        structured_content=meta,
    )


def register_api_request_tool(mcp: FastMCP, client: httpx2.AsyncClient) -> None:
    """Register a raw pass-through to the InvoiceNinja API.

    The upstream spec is wrong in many places (missing fields, wrong types,
    missing bodies), and FastMCP silently drops arguments a generated tool's
    schema doesn't declare. Rather than patching each gap as it's hit, this
    gives callers an escape hatch; InvoiceNinja's own validation errors come
    back as data. Restricted to /api/v1/ on the configured instance, with the
    caller's own token -- no more access than the generated tools have.
    """

    @mcp.tool(name="apiRequest")
    async def api_request(
        method: str,
        path: str,
        query: dict | None = None,
        body: dict | list | None = None,
    ) -> dict:
        """Call any InvoiceNinja API endpoint directly.

        Use when a generated tool lacks a field or rejects valid input
        because the published API spec is wrong. `path` must start with
        /api/v1/ (e.g. "/api/v1/quotes/{id}"). Returns {"status", "body"};
        a 4xx status with InvoiceNinja's validation message is returned,
        not raised, so the request can be corrected. Binary responses (e.g.
        "/api/v1/quotes/{id}/download" PDFs) come back as an embedded file.
        """
        method = method.upper()
        if method not in _API_METHODS:
            raise ValueError(f"method must be one of {_API_METHODS}")
        if not path.startswith("/api/v1/") or ".." in path:
            raise ValueError("path must start with /api/v1/ and not contain '..'")
        response = await client.request(method, path, params=query, json=body, extensions=RAW)
        content_type = response.headers.get("content-type", "").split(";")[0].strip()
        if _is_binary(content_type):
            return _binary_result(response, content_type)
        try:
            payload = response.json()
        except ValueError:
            payload = response.text
        return {"status": response.status_code, "body": payload}


def register_upload_client_tool(mcp: FastMCP, client: httpx2.AsyncClient) -> None:
    """Register a working replacement for the generated uploadClient tool.

    The OpenAPI spec documents this as `POST /clients/{id}/upload`, but
    InvoiceNinja actually registers it (and every other `/{id}/upload` route)
    as PUT -- confirmed via `php artisan route:list` against a real instance.
    A raw PUT with a multipart/form-data body doesn't work either: PHP/Symfony
    only parse multipart bodies for POST requests, so a bare PUT upload is
    silently dropped (302, not even an error). The fix is Laravel's method-
    spoofing convention: send a POST with a `_method=PUT` field alongside the
    file. FastMCP's OpenAPI-generated tool also has no JSON-representable way
    to accept real file bytes from an MCP client, so we exclude it (see
    build_server's route_maps) and register a tool that takes base64-encoded
    file contents instead and builds the multipart request ourselves. The
    `client` carries the same per-request auth as the generated tools (see
    InvoiceNinjaTokenAuth).
    """

    @mcp.tool(name="uploadClient")
    async def upload_client(id: str, filename: str, content_base64: str) -> str:
        """Upload a document to a client.

        `content_base64` is the file's contents, base64-encoded. `filename`
        is the name to store it under; InvoiceNinja infers the file type from
        its extension.
        """
        file_bytes = base64.b64decode(content_base64)
        response = await client.post(
            f"/api/v1/clients/{id}/upload",
            files={
                "documents[]": (filename, file_bytes),
                "_method": (None, "PUT"),
            },
        )
        response.raise_for_status()
        return f"Uploaded {filename!r} to client {id!r}."


def build_server(
    client: httpx2.AsyncClient | None = None,
    spec: dict | None = None,
    auth: LoginOAuthProvider | None = None,
    fetcher: httpx2.AsyncClient | None = None,
) -> FastMCP:
    """Every documented InvoiceNinja endpoint as a tool (sesamcp.server.build_server), plus the
    hand-written ones. The token comes per request from the client (InvoiceNinjaTokenAuth).

    `client` (and `fetcher`, the download client of attachDocumentFromUrl) are injectable for testing;
    in production the client targets INVOICENINJA_SERVER_URL. `auth` enables OAuth; None keeps plain
    token pass-through."""
    if client is None:
        # No /api/v1 suffix: InvoiceNinja's spec paths already carry it ("/api/v1/clients").
        server_url = os.environ.get(SERVER_ENV, DEFAULT_SERVER_URL).rstrip("/")
        client = httpx2.AsyncClient(base_url=server_url, timeout=60)
    if spec is None:
        spec = load_spec(Path(os.environ.get(SPEC_ENV, str(DEFAULT_SPEC))))

    def extra(mcp: FastMCP, client: httpx2.AsyncClient) -> None:
        register_upload_client_tool(mcp, client)
        register_upload_route(mcp, client, spec)
        register_attach_from_url_tool(mcp, client, spec, fetcher)
        register_api_request_tool(mcp, client)

    # Never tools: login/logout manage session tokens (an MCP client already authenticates, and logout
    # would invalidate its own credential). uploadClient is replaced: FastMCP can't carry file bytes in a
    # JSON tool schema (register_upload_client_tool). validate_output stays off in Sesamcp: the spec's
    # response schemas don't match what InvoiceNinja returns (country_id typed integer, returned "276").
    return frame.build_server(
        name="InvoiceNinja MCP", service_name="InvoiceNinja", spec=spec, headers_for=headers_for,
        static_variable="api_token", client=client, auth=auth, toolsets=None,
        never_exposed=NEVER_EXPOSED, replaced=REPLACED_PATHS, extra=extra,
        permission_hint="Settings, User Management")


# Operations that never become tools, and the one replaced by a hand-written tool.
NEVER_EXPOSED = ("/api/v1/login", "/api/v1/logout")
REPLACED_PATHS = ("/api/v1/clients/{id}/upload",)


def build_error_server(error: BaseException) -> FastMCP:
    """A stand-in that reports a startup failure (a spec that won't load, an invalid auth setting)."""
    return frame.build_error_server("InvoiceNinja MCP", error)


class UploadAuthMiddleware:
    """OAuth/both modes: FastMCP custom routes (/upload/...) sit outside its
    OAuth middleware, so verify the Bearer here and expose the minted InvoiceNinja
    token via the `_incoming_auth` contextvar. Other paths pass through.
    """

    def __init__(self, app, provider) -> None:
        self.app = app
        self.provider = provider

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope.get("path", "").startswith("/upload/"):
            await self.app(scope, receive, send)
            return
        raw = dict(scope.get("headers") or []).get(b"authorization", b"").decode()
        raw = strip_scheme(raw)
        found = await self.provider.verify_token(raw) if raw else None
        if found is None:
            await JSONResponse(
                {"error": "invalid or missing bearer token"}, 401,
                headers={"WWW-Authenticate": "Bearer"},
            )(scope, receive, send)
            return
        reset = _incoming_auth.set(found.claims["grant"]["api_token"])
        try:
            await self.app(scope, receive, send)
        finally:
            _incoming_auth.reset(reset)


def wrap_app(inner, mode: str, auth=None):
    """The auth mode's gate in front of FastMCP's app, for tests that build `inner` themselves; serve()
    gets the same from sesamcp.server.build_http_app plus UploadAuthMiddleware."""
    if mode == "token":
        return TokenCaptureMiddleware(inner)
    if mode == "both":
        return BearerPrefixMiddleware(UploadAuthMiddleware(inner, auth))
    return UploadAuthMiddleware(inner, auth)


def serve(mcp: FastMCP, mode: str = "token") -> None:
    """Serve over streamable HTTP with the MCP_* environment (sesamcp.server.build_http_app), with
    UploadAuthMiddleware in front in oauth and both mode."""
    host = os.environ.get(MCP_HOST_ENV, DEFAULT_HOST)
    port = int(os.environ.get(MCP_PORT_ENV, DEFAULT_PORT))
    path = os.environ.get(MCP_PATH_ENV, DEFAULT_PATH)
    hosts = [h.strip() for h in os.environ.get(MCP_ALLOWED_HOSTS_ENV, "").split(",") if h.strip()]
    app = frame.build_http_app(mcp, mode, path=path, allowed_hosts=hosts or None)
    if mode != "token":
        app = UploadAuthMiddleware(app, mcp.auth)
    print(f"Serving InvoiceNinja MCP on http://{host}:{port}{path} (auth mode: {mode}; host protection "
          f"{'ON: ' + ', '.join(hosts) if hosts else 'OFF'})", file=sys.stderr)
    uvicorn.run(app, host=host, port=port)


def main():
    mode = "token"
    try:
        mode = resolve_auth_mode()
        auth = None if mode == "token" else build_oauth_provider(mode)
        server_url = os.environ.get(SERVER_ENV, DEFAULT_SERVER_URL).rstrip("/")
        mcp = build_server(spec=resolve_spec(server_url), auth=auth)
    except Exception as e:
        print(f"Error: failed to build InvoiceNinja MCP server: {e}",
              file=sys.stderr)
        mode = "token"
        mcp = build_error_server(e)
    serve(mcp, mode)


if __name__ == "__main__":
    main()
