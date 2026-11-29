# Tools

## Generated tools

Each documented API operation becomes a tool named after its `operationId`: `getClients`, `storeClient`, `showInvoice`, `updateQuote`, `deleteExpense`, `getARSummaryReport`, and so on. Only `login` and `logout`, and the file import (`preimport`), are excluded: the first two manage session tokens, and an MCP client already authenticates via the header (logout would invalidate its own credential).

Invoice Ninja's published spec is inaccurate in places, so it is treated as a **hint**: request bodies require nothing up front and responses aren't validated. Invoice Ninja's own validation errors come back instead. See [ADR 0002](adr/0002-treat-openapi-spec-as-hints.md).

## Fields the spec leaves out

A generated tool takes any further field and passes it on in the JSON body, so a field the spec forgot (`po_number` on a quote, `footer`, …) is simply sent by its Invoice Ninja name. Invoice Ninja's validation message comes back when it refuses one.

A PDF or another file comes back as a file: `actionQuote` or `actionInvoice` with `action=download`, up to 10 MB.

## Uploads

Every `/{id}/upload` operation is a tool (`uploadClient`, `uploadExpense`, `uploadInvoiceDocument`, …). It attaches one file to the entity:

| Argument | Description |
| --- | --- |
| `id` | The entity's id. |
| `content_base64` | The file's contents, base64-encoded, with `filename`; the type is inferred from the extension. |
| `url` | Or an `https` URL on a host in `MCP_FETCH_ALLOWED_HOSTS`, such as a Paperless-ngx share link: the server downloads it, so the bytes never pass through the model. Redirects are not followed. |

A file on your disk goes over plain HTTP, with the same `Authorization` header as the MCP endpoint and the tool's name in the path:

```bash
curl -X POST "http://localhost:8081/upload/uploadExpense?id=EXPENSE_ID" \
  -H "Authorization: Bearer YOUR_INVOICENINJA_API_TOKEN" \
  -F "file=@receipt.pdf"
```

Several files attach together. Files over 50 MB are refused. The answer is Invoice Ninja's; an unknown tool answers `404`, no file `400`, a missing header `401`.
