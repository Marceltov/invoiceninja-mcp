"""What apiRequest was for: fields the spec doesn't declare, and PDFs; and every entity's upload."""

import base64

import httpx

from tests.live._client import MCP_URL, TOKEN, client, run_async


# Plain fields of a quote that QuoteRequest leaves out.
UNDECLARED = {"po_number": "itest-po-7", "footer": "itest footer"}


async def _client_id(c) -> str:
    made = await c.call_tool("storeClient", {"name": "itest-documents", "country_id": "840",
                                             "contacts": [{"first_name": "I", "email": "itest-doc@example.com"}]})
    return made.structured_content["data"]["id"]


def test_a_field_the_spec_does_not_declare_is_stored():
    async def run():
        async with client() as c:
            tools = {t.name: t for t in await c.list_tools()}
            declared = set(tools["updateQuote"].input_schema["properties"])
            quote = (await c.call_tool("storeQuote", {"client_id": await _client_id(c)})).structured_content["data"]
            await c.call_tool("updateQuote", {"id": quote["id"], **UNDECLARED})
            return declared, (await c.call_tool("showQuote", {"id": quote["id"]})).structured_content["data"]
    declared, quote = run_async(run())
    assert not declared & set(UNDECLARED), "the spec declares one now: pick another field"
    assert {k: quote[k] for k in UNDECLARED} == UNDECLARED


def test_a_pdf_is_a_file():
    async def run():
        async with client() as c:
            quote = (await c.call_tool("storeQuote", {"client_id": await _client_id(c)})).structured_content["data"]
            return await c.call_tool("actionQuote", {"id": quote["id"], "action": "download"})
    assert base64.b64decode(run_async(run()).content[0].resource.blob).startswith(b"%PDF")


def test_an_expense_takes_a_document_by_tool_and_by_route():
    async def run():
        async with client() as c:
            expense = (await c.call_tool("storeExpense", {"amount": 5})).structured_content["data"]
            await c.call_tool("uploadExpense", {"id": expense["id"], "filename": "tool.txt",
                                                "content_base64": base64.b64encode(b"by tool").decode()})
            async with httpx.AsyncClient() as http:
                r = await http.post(MCP_URL.replace("/mcp", "/upload/uploadExpense"), params={"id": expense["id"]},
                                    files={"file": ("route.txt", b"by route", "text/plain")},
                                    headers={"Authorization": f"Bearer {TOKEN}"})
            assert r.is_success, r.text
            return (await c.call_tool("showExpense", {"id": expense["id"], "include": "documents"})).structured_content["data"]
    expense = run_async(run())
    assert {d["name"] for d in expense["documents"]} == {"tool.txt", "route.txt"}
