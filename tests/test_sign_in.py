import json

import httpx
import pytest
from sesamcp.signin import LoginClient, LoginRejected

from tests import kit

EMPTY = {"email": "", "password": "", "one_time_password": ""}
LOGIN = httpx.Response(200, json={"data": [{"token": {"token": "session"}}]})
MINTED = httpx.Response(200, json={"data": {"id": "t7", "token": "minted"}})


async def login(*answers, client="Claude", **form):
    seen, left = [], list(answers)
    hooks = kit.hooks(lambda r: (seen.append(r), left.pop(0))[1])
    grant = await hooks.check_login({**EMPTY, "email": "a@b.c", "password": "p w ", **form},
                                    LoginClient(client_id="c", client_name=client, redirect_uri="https://x/cb"))
    return grant, seen


@pytest.mark.parametrize("otp", ["", "123456"])
async def test_the_login_mints_a_token_named_after_the_app(otp):
    grant, (first, second) = await login(LOGIN, MINTED, one_time_password=otp)
    assert grant == {"api_token": "minted", "token_id": "t7"}  # not the shared session token
    assert json.loads(first.content) == {"email": "a@b.c", "password": "p w ",
                                         **({"one_time_password": otp} if otp else {})}
    assert (first.url.path, second.url.path) == ("/api/v1/login", "/api/v1/tokens")
    assert second.headers["x-api-token"] == "session" and json.loads(second.content) == {"name": "MCP: Claude"}


async def test_the_name_fits_invoiceninjas_100_characters():
    _, (_, minting) = await login(LOGIN, MINTED, client="n" * 300)
    assert len(json.loads(minting.content)["name"]) <= 100


@pytest.mark.parametrize("answers,said", [
    ([httpx.Response(401, json={"message": "These credentials do not match our records."})], "^InvoiceNinja: These credentials"),
    ([httpx.Response(500, text="<html>")], "HTTP 500"), ([httpx.Response(200, json={"data": []})], "holds no"),
    ([LOGIN, httpx.Response(403, json={"message": "no rights"})], "no rights"),
    ([LOGIN, httpx.Response(200, json={})], "holds no")])
async def test_a_refusal_is_explained(answers, said):
    with pytest.raises(LoginRejected, match=said):
        await login(*answers)


async def test_disconnecting_deletes_the_minted_token_and_never_logs_out():
    seen = []
    await kit.hooks(lambda r: (seen.append(r), httpx.Response(200, json={}))[1]).on_revoke(
        {"api_token": "minted", "token_id": "t7"})
    assert [(r.method, r.url.path, r.headers["x-api-token"]) for r in seen] == [("DELETE", "/api/v1/tokens/t7", "minted")]


async def test_a_raw_token_is_not_revoked():
    seen = []
    await kit.hooks(lambda r: (seen.append(r), httpx.Response(200, json={}))[1]).on_revoke({"api_token": "raw"})
    assert not seen
