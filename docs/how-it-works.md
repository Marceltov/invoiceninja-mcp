# How it works

This server has no code of its own: its image is [Sesamcp](https://sesamcp.marceltov.de) with `config/` in it.

## Startup

Sesamcp picks the spec (see [Configuration](configuration.md#which-api-spec-is-used)), applies `overlay.yaml`, and makes one tool per operation. A missing variable or a wrong config stops the container with the reason in its log; when no spec can be loaded, a lone `startup_error` tool says so.

## API token

A client that sends an Invoice Ninja API token as `Authorization: Bearer` has it passed on as `X-API-TOKEN`, with the `X-Requested-With` header Invoice Ninja's docs require. Nothing is stored.

## OAuth

The server is also an authorization server, with an encrypted file store under `/data/oauth`. The config describes the login and the token clean-up; Sesamcp does the rest, including revocation for public clients such as claude.ai, a short delay after each failed login and login links that end after 5 failures.

```mermaid
sequenceDiagram
    participant C as MCP client
    participant M as invoiceninja-mcp
    participant U as User browser
    participant I as InvoiceNinja
    C->>M: request without token
    M-->>C: 401 + resource_metadata
    C->>M: discovery and POST /register
    C->>U: open /authorize
    U->>M: /authorize then login form
    U->>M: email, password, optional 2FA
    M->>I: POST /api/v1/login
    I-->>M: session token
    M->>I: POST /api/v1/tokens named MCP client
    I-->>M: minted token
    M-->>U: redirect with code and iss
    U->>C: code
    C->>M: POST /token with PKCE
    M-->>C: sesamcp_ access token
    C->>M: tool call
    M->>I: X-API-TOKEN minted token
```

1. An unauthenticated request gets `401` with a `resource_metadata` pointer. The client discovers the endpoints and registers itself (Dynamic Client Registration).
2. `/authorize` hands the user to `/login`, where Invoice Ninja checks the credentials. The server mints a per-client token with the session token and never calls `/logout`.
3. The redirect carries the authorization code and `iss`. The client exchanges the code (PKCE) for an `sesamcp_` access token and a refresh token.
4. On a tool call the server maps the access token to the minted Invoice Ninja token and sends it as `X-API-TOKEN`.

The plain-HTTP `/upload/…` route is behind the same sign-in.
