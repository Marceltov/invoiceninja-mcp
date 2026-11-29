import base64
import json

import httpx2
import pytest
import yaml
from sesamcp.tools.overlay import apply_overlay
from sesamcp.tools.spec import load_spec

from tests import kit

SPEC = load_spec(kit.CONFIG / "invoiceninja-api-docs.yaml")
OVERLAY = yaml.safe_load((kit.CONFIG / "overlay.yaml").read_text())
PATCHED = apply_overlay(SPEC, OVERLAY)


async def call(tmp_path, answer, tool, _env={}, **arguments):
    seen = []
    async with kit.client(kit.app(tmp_path, lambda r: (seen.append(r), answer)[1], **_env)) as c:
        result = await c.call_tool(tool, arguments, raise_on_error=False)
    return result, seen


OK = httpx2.Response(200, json={"data": {}})


async def test_a_call_carries_the_persons_token(tmp_path):
    _, (request,) = await call(tmp_path, OK, "getClients")
    assert request.url.path == "/api/v1/clients" and request.headers["x-api-token"] == "raw-token"
    assert request.headers["x-requested-with"] == "XMLHttpRequest" and "authorization" not in request.headers


@pytest.mark.parametrize("tool,path", [("uploadClient", "clients"), ("uploadExpense", "expenses"),
                                       ("uploadProduct", "products"), ("uploadInvoiceDocument", "invoices")])
async def test_an_upload_is_a_post_that_says_put(tmp_path, tool, path):
    result, (request,) = await call(tmp_path, OK, tool, id="VolejRejNm", filename="r.pdf",
                                    content_base64=base64.b64encode(b"%PDF").decode())
    assert not result.is_error and request.method == "POST" and request.url.path == f"/api/v1/{path}/VolejRejNm/upload"
    assert b'name="documents[]"; filename="r.pdf"' in request.content and b"%PDF" in request.content
    assert b'name="_method"\r\n\r\nPUT' in request.content


@pytest.mark.parametrize("env,offered", [({}, False), ({"MCP_FETCH_ALLOWED_HOSTS": "paperless.example"}, True)])
async def test_a_url_is_offered_only_for_listed_hosts(tmp_path, env, offered):
    schema = (await kit.tools(kit.app(tmp_path, **env)))["uploadExpense"].input_schema
    assert ("url" in schema["properties"]) is offered and "_method" not in schema["properties"]


async def test_every_upload_route_is_a_tool(tmp_path):
    tools = await kit.tools(kit.app(tmp_path))
    uploads = [op["operationId"] for path, item in SPEC["paths"].items() if path.endswith("/upload")
               for op in item.values() if isinstance(op, dict)]
    assert len(uploads) >= 15
    for name in uploads:
        assert {"filename", "content_base64"} <= set(tools[name].input_schema["properties"]), name


async def test_undeclared_fields_reach_invoiceninja(tmp_path):
    _, (request,) = await call(tmp_path, OK, "updateQuote", id="q1", custom_surcharge9="5", public_notes="x")
    assert json.loads(request.content)["custom_surcharge9"] == "5"


async def test_a_pdf_comes_back_as_a_file(tmp_path):
    result, _ = await call(tmp_path, httpx2.Response(200, content=b"%PDF-1.4\xff", headers={
        "content-type": "application/pdf", "content-disposition": "inline; filename=0001.pdf"}),
        "actionQuote", id="q1", action="download")
    assert result.content[0].type == "resource" and str(result.content[0].resource.uri).endswith("0001.pdf")


async def test_invoiceninjas_validation_message_reaches_the_model(tmp_path):
    result, _ = await call(tmp_path, httpx2.Response(422, json={"message": "The client id field is required."}), "storeInvoice")
    assert result.is_error and "client id field is required" in result.content[0].text


async def test_login_logout_and_the_import_are_no_tools(tmp_path):
    names = set(await kit.tools(kit.app(tmp_path)))
    assert len(names) > 300 and not {"postLogin", "getLogout", "preimport", "apiRequest"} & names


async def test_the_persons_token_is_no_parameter(tmp_path):
    for tool in (await kit.tools(kit.app(tmp_path))).values():
        assert not {"X-API-TOKEN", "X-Requested-With"} & set(tool.input_schema.get("properties", {})), tool.name


async def test_every_parameter_name_is_one_clients_accept(tmp_path):
    import re
    for tool in (await kit.tools(kit.app(tmp_path))).values():
        for name in tool.input_schema.get("properties", {}):
            assert re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", name), (tool.name, name)


# --- the overlay ---------------------------------------------------------------------------------

def test_every_action_finds_its_target(caplog):
    apply_overlay(SPEC, OVERLAY)
    assert "matches nothing" not in caplog.text


async def test_writes_have_a_body(tmp_path):
    tools = await kit.tools(kit.app(tmp_path))
    for name in ("updateCompany", "updateInvoice", "storeWebhook", "updatePayment", "storeExpense"):
        assert len(tools[name].input_schema["properties"]) > 2, name


def test_nothing_is_required_in_a_body():
    for item in PATCHED["paths"].values():
        for op in item.values():
            schema = isinstance(op, dict) and op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
            assert not schema or "required" not in schema
    assert not [n for n, s in PATCHED["components"]["schemas"].items() if "required" in s]


async def test_a_design_is_its_parts(tmp_path):
    design = PATCHED["components"]["schemas"]["Design"]["properties"]["design"]
    assert design["type"] == "object" and set(design["properties"]) == {"includes", "header", "body", "product", "task", "footer"}
    assert "example" not in design


async def test_documents_take_a_design(tmp_path):
    tools = await kit.tools(kit.app(tmp_path))
    for entity in ("Invoice", "Quote", "Credit", "RecurringInvoice", "RecurringQuote", "PurchaseOrder"):
        for verb in ("store", "update"):
            assert "design_id" in tools[verb + entity].input_schema["properties"], verb + entity


# --- the spec ------------------------------------------------------------------------------------

@pytest.mark.parametrize("web,said", [(kit.spec_web("5.13.1"), "/v5.13.1/openapi/api-docs.yaml"),
                                      (kit.spec_web(None), "bundled"), (kit.spec_web("9.9.9", found=False), "bundled")])
async def test_the_spec_is_the_running_releases_or_the_bundled_one(tmp_path, capsys, web, said):
    assert "getClients" in await kit.tools(kit.app(tmp_path, spec=web))
    assert said in capsys.readouterr().err
