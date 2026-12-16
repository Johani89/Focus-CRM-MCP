import json
from time import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

ISSUER = "https://tenant.example/"
RESOURCE = "https://dealeros.example/mcp"
SUBJECT = "auth0|approved-user"
API_KEY = "test-only-key-not-for-production-123456789"
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


@pytest.fixture(scope="module")
def oauth_transport():
    with pytest.MonkeyPatch.context() as monkeypatch:
        yield from _start_oauth_transport(monkeypatch)


def _start_oauth_transport(monkeypatch):
    monkeypatch.setenv("AUTH0_ISSUER", ISSUER)
    monkeypatch.setenv("AUTH0_AUDIENCE", RESOURCE)
    monkeypatch.setenv("AUTH0_ALLOWED_SUBJECTS", SUBJECT)
    monkeypatch.setenv("DEALEROS_API_KEY", API_KEY)
    import crm_app
    from mcp_oauth import oauth_config

    oauth_config.cache_clear()
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(
        oauth_config().jwks, "get_signing_key_from_jwt",
        lambda token: SimpleNamespace(key=private_key.public_key()),
    )
    def mint(**overrides):
        claims = dict(iss=ISSUER, aud=RESOURCE, sub=SUBJECT,
                      iat=int(time()), exp=int(time()) + 60, scope="dealeros:read")
        return jwt.encode(claims | overrides, private_key, algorithm="RS256", headers={"kid": "test"})

    def mcp_only_lifespan(app):
        return crm_app.mcp.session_manager.run()

    monkeypatch.setattr(crm_app.app.router, "lifespan_context", mcp_only_lifespan)
    try:
        with TestClient(crm_app.app) as client:
            yield client, mint
    finally:
        oauth_config.cache_clear()


@pytest.fixture
def oauth_client(oauth_transport, monkeypatch):
    import crm_app

    client, mint = oauth_transport
    execute = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(crm_app, "execute", execute)
    return client, mint, execute


def test_discovery_token_validation_and_scoped_execution(oauth_client):
    client, mint, execute = oauth_client

    def rpc(method, params=None, token=None):
        headers = MCP_HEADERS.copy()
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        body = {"jsonrpc": "2.0", "id": 1, "method": method}
        if params is not None:
            body["params"] = params
        return client.post("/mcp", headers=headers, json=body)

    metadata = client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert metadata["resource"] == RESOURCE
    assert metadata["authorization_servers"] == [ISSUER]
    challenge = client.get("/mcp")
    assert challenge.status_code == 401
    assert "/.well-known/oauth-protected-resource/mcp" in challenge.headers["www-authenticate"]
    tools = rpc("tools/list").json()["result"]["tools"]
    assert next(t for t in tools if t["name"] == "overview")["_meta"]["securitySchemes"] == [
        {"type": "oauth2", "scopes": ["dealeros:read"]}
    ]

    read = {"name": "overview", "arguments": {"input": {}}}
    write = {"name": "create_lead", "arguments": {"input": {"name": "Test"}}}
    denied = rpc("tools/call", read).json()["result"]
    assert denied["isError"]
    assert "mcp/www_authenticate" in denied["_meta"]
    assert rpc("tools/call", read, mint(aud="https://wrong.example")).status_code == 401
    assert rpc("tools/call", read, mint(sub="auth0|unapproved")).status_code == 401
    assert rpc("tools/call", read, mint(exp=int(time()) - 1)).status_code == 401
    assert rpc("tools/call", write, mint()).json()["result"]["isError"]
    execute.assert_not_awaited()

    assert json.loads(rpc("tools/call", read, mint()).json()["result"]["content"][0]["text"]) == {"ok": True}
    assert not rpc("tools/call", write, mint(scope="dealeros:write")).json()["result"].get("isError")
    assert not rpc("tools/call", read, API_KEY).json()["result"].get("isError")
    assert client.get("/v1/commands", headers={"Authorization": "Bearer " + mint()}).status_code == 401
    assert client.get("/v1/commands", headers={"Authorization": "Bearer " + API_KEY}).status_code == 200


def test_non_json_probe_requires_auth_before_transport(oauth_client):
    client, mint, execute = oauth_client
    headers = MCP_HEADERS | {"Content-Type": "application/octet-stream"}
    result = client.post("/mcp", headers=headers, content=b"")
    assert result.status_code == 401
    assert "/.well-known/oauth-protected-resource/mcp" in result.headers["www-authenticate"]
    # Authenticated malformed requests must still be rejected by the MCP SDK.
    result = client.post("/mcp", headers=headers | {"Authorization": "Bearer " + mint()}, content=b"")
    assert result.status_code == 400
    execute.assert_not_awaited()
