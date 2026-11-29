# Configuration

All configuration is via environment variables.

| Variable | Default | Purpose |
| --- | --- | --- |
| `INVOICENINJA_SERVER_URL` | required | Base URL of the Invoice Ninja instance, used **as-is** (the spec's paths already include `/api/v1`, so no suffix is appended). |
| `MCP_HOST` | `0.0.0.0` | Interface the MCP server binds to. |
| `MCP_PORT` | `8081` | Port the MCP server listens on. |
| `MCP_ALLOWED_HOSTS` | *(unset = any)* | Comma-separated `Host` allowlist (DNS-rebinding protection). |
| `MCP_FETCH_ALLOWED_HOSTS` | *(unset = no `url`)* | Comma-separated hosts the upload tools may download a file from over https, e.g. `paperless.example.com`. |
| `MCP_FETCH_PRIVATE` | `false` | `true`: such a host may have a private address (a LAN). |
| `INVOICENINJA_SPEC_WAIT` | `60` | Seconds to wait for Invoice Ninja at startup. |
| `MCP_BASE_URL` | required | Public HTTPS URL clients use to reach the server (the OAuth issuer). `localhost` may use http. |
| `MCP_OAUTH_SECRET` | required | Any long random string. Encrypts the OAuth store at rest at `/data/oauth` (a volume writable for user 10001). Changing it logs every client out. |

## OAuth

To let app clients log in with OAuth, give the server a public HTTPS URL, a secret, and a volume for its store:

```yaml
services:
  invoiceninja-mcp:
    environment:
      MCP_BASE_URL: https://invoiceninja-mcp.example.com
      MCP_OAUTH_SECRET: <openssl rand -hex 32>
    volumes:
      - mcp-oauth:/data

volumes:
  mcp-oauth:
```

OAuth clients and raw-token clients work side by side. See [Connecting clients](connecting.md) and [Security](security.md).

## Which API spec is used

Tools are generated from the OpenAPI spec matching **your** Invoice Ninja version. At startup the server:

1. Reads `X-APP-VERSION` from an unauthenticated `/api/v1/ping` and downloads that release's spec from `raw.githubusercontent.com/invoiceninja/invoiceninja/v<version>/openapi/api-docs.yaml`.
2. On any failure (no internet, instance not up, unknown version) falls back to the bundled spec (5.12.55) and logs a warning.

`config/overlay.yaml`, an OpenAPI Overlay, then repairs what the spec gets wrong.

!!! tip "Offline setups"
    Any InvoiceNinja image contains its own spec at `/var/www/html/openapi/api-docs.yaml`; mount it at `/config/invoiceninja-api-docs.yaml`, where the fallback is.

Everything but the variables is in [`config/sesamcp.yaml`](https://github.com/Marceltov/invoiceninja-mcp/blob/main/config/sesamcp.yaml): mount your own copy, with the files it names beside it, at `/config`. [Sesamcp's documentation](https://sesamcp.marceltov.de/configuration/) explains every key.

If no spec can be loaded at all, the server still completes the MCP handshake but exposes only a `startup_error` tool describing the failure.
