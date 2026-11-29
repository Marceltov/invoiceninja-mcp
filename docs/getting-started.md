# Getting started

## 1. Create an API token

In Invoice Ninja go to *Settings → Account Management → Integrations → API tokens*. A client that sends it needs nothing else: the server stores no secret for it and forwards your token to Invoice Ninja as `X-API-TOKEN`. Each client presents its own token per request.

## 2. Add the sidecar

Add one service to your Invoice Ninja instance `docker-compose.yaml`. It uses the prebuilt image, so there is nothing to clone or build.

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
      # The address clients reach this server at: https, or http for localhost.
      MCP_BASE_URL: http://localhost:8081
      # openssl rand -hex 32
      MCP_OAUTH_SECRET: <long random string>
    volumes:
      - invoiceninja-mcp:/data
    ports:
      - "8081:8081"

volumes:
  invoiceninja-mcp:
```

```bash
docker compose up -d invoiceninja-mcp
curl http://localhost:8081/health   # -> ok
```

If Invoice Ninja runs elsewhere, point `INVOICENINJA_SERVER_URL` at a URL the container can reach and attach it to the right network. The MCP endpoint is `http://localhost:8081/mcp`.

## 3. Connect a client

```bash
claude mcp add invoiceninja --scope user --transport http \
  http://localhost:8081/mcp \
  --header "Authorization: Bearer YOUR_INVOICENINJA_API_TOKEN"
```

`--scope user` registers the server across all your projects; drop it for the default local scope. Or use the repo's [`.mcp.json`](https://github.com/Marceltov/invoiceninja-mcp/blob/main/.mcp.json), filling in host and token.

## OAuth login

App clients such as claude.ai or ChatGPT connect with just the URL and log in through the browser. They need the server under a public HTTPS address, named in `MCP_BASE_URL`: see [Connecting clients](connecting.md).

## TLS / reverse proxy

The container serves plain HTTP on `:8081`; terminate TLS in front of it. Example Caddyfile:

```
your-host {
    reverse_proxy invoiceninja-mcp:8081
}
```
