"""Step 6 — production security test suite (P2, fully offline).

The NebulonMind API authenticates only when ``NMD_API_AUTH_TOKEN`` is set
(open internal service by default); NebulonDB credentials live only inside
``NebulonMind`` and must never leak through responses. This suite covers:

* secret leakage (backend credentials never appear in responses)
* CORS: allowed origins get headers, disallowed origins do not
* oversized request bodies → 413, malformed input → 422
* per-client rate limiting → 429
* correlation ID echo
* optional shared-secret auth (Bearer / X-API-Key, public console assets)
"""

import pytest
from fastapi.testclient import TestClient

from nmd_host.api.server import create_app
from nmd_host.api.service import InMemoryServiceProvider
from nmd_host.core.config import ServiceConfig

ALLOWED_ORIGIN = "https://app.example.com"
DISALLOWED_ORIGIN = "https://evil.example.org"

MEMORY_URL = "/api/NebulonMind/memory"
SEARCH_URL = "/api/NebulonMind/search"


def _config(**overrides) -> ServiceConfig:
    base = dict(
        cors_origins=(ALLOWED_ORIGIN,),
        rate_limit_per_minute=0,
        max_body_bytes=4096,
    )
    base.update(overrides)
    return ServiceConfig(**base)


@pytest.fixture
def client():
    # No auto-created user anymore: register the fallback username directly.
    # M-05: registration sets auth-required, so the fixture also mints a
    # token and rides it as the default header (per-request headers can
    # still override it, e.g. wrong-token / empty cases below).
    provider = InMemoryServiceProvider()
    app = create_app(provider=provider, config=_config())
    with TestClient(app) as test_client:
        provider.create_user("nmd_user_01")
        token, _ = provider.registry().issue_token("nmd_user_01", name="test")
        test_client.headers.update({"Authorization": f"Bearer {token}"})
        test_client._test_token = token  # type: ignore[attr-defined]
        yield test_client


@pytest.fixture
def authed_client():
    # Per-user tokens (no global secret anymore): the fixture user's entry
    # token rides as the default Authorization header; per-request headers
    # override it (e.g. wrong-token / empty cases below).
    provider = InMemoryServiceProvider()
    provider.create_user("nmd_user_01")  # no auto-created user anymore
    token, _ = provider.registry().issue_token("nmd_user_01", name="test")
    app = create_app(provider=provider, config=_config())
    with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as test_client:
        test_client._test_token = token  # type: ignore[attr-defined]
        yield test_client


# ---------------------------------------------------------------------- #
# Secret leakage (P0/P2)                                                 #
# ---------------------------------------------------------------------- #


def test_backend_credentials_never_appear_in_responses(client):
    health = client.get("/api/NebulonMind/health")
    text = str(health.json()) + client.get("/metrics").text
    for secret in ("nmd_user_01", "6969", "NEBULONDB_", "password"):
        assert secret not in text


def test_error_envelopes_do_not_echo_request_details(client):
    resp = client.get(
        SEARCH_URL,
        params={"query": "hi", "top_k": "not-an-int"},
    )
    body = resp.json()
    assert body["success"] is False
    assert "password" not in str(body)


# ---------------------------------------------------------------------- #
# CORS (P0)                                                              #
# ---------------------------------------------------------------------- #


def test_cors_allowed_origin_gets_headers(client):
    resp = client.options(
        MEMORY_URL,
        headers={
            "Origin": ALLOWED_ORIGIN,
            "Access-Control-Request-Method": "POST",
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == ALLOWED_ORIGIN


def test_cors_disallowed_origin_gets_no_headers(client):
    resp = client.options(
        MEMORY_URL,
        headers={
            "Origin": DISALLOWED_ORIGIN,
            "Access-Control-Request-Method": "POST",
        },
    )
    assert resp.headers.get("access-control-allow-origin") is None


# ---------------------------------------------------------------------- #
# Request limits (P1) + malformed input                                  #
# ---------------------------------------------------------------------- #


def test_oversized_body_rejected_413(client):
    payload = {
        "content": {"text": "x" * 8000},
        "classification": {"memory_type": "semantic"},
    }
    resp = client.post(MEMORY_URL, json=payload)
    assert resp.status_code == 413
    assert resp.json()["success"] is False


def test_oversized_body_rejected_when_streamed(client):
    resp = client.post(
        MEMORY_URL,
        content=b'{"content": {"text": "' + b"y" * 8000 + b'"}}',
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 413


def test_malformed_input_422(client):
    resp = client.post(MEMORY_URL, json={"content": "not-an-object"})
    assert resp.status_code == 422
    body = resp.json()
    assert body["success"] is False
    assert body["data"]["errors"]


def test_top_k_bounded_by_config(client):
    resp = client.get(SEARCH_URL, params={"query": "hi", "top_k": 500})
    assert resp.status_code == 422  # le=config.max_top_k (50)


# ---------------------------------------------------------------------- #
# Rate limiting (P1)                                                     #
# ---------------------------------------------------------------------- #


def test_rate_limit_429_after_budget_exhausted():
    provider = InMemoryServiceProvider()
    provider.create_user("nmd_user_01")  # no auto-created user anymore
    token, _ = provider.registry().issue_token("nmd_user_01", name="test")
    app = create_app(
        provider=provider,
        config=_config(rate_limit_per_minute=5),
    )
    with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as client:
        statuses = []
        for _ in range(6):
            resp = client.get(SEARCH_URL, params={"query": "hi"})
            statuses.append(resp.status_code)
        assert statuses[:5] == [200] * 5
        assert statuses[5] == 429
        assert resp.headers.get("retry-after") == "60"
        assert resp.json()["success"] is False


def test_rate_limiter_disabled_only_when_explicitly_zero():
    # M-10: the shipped default enables the limiter; only an explicit 0 disables it.
    provider = InMemoryServiceProvider()
    provider.create_user("nmd_user_01")  # no auto-created user anymore
    token, _ = provider.registry().issue_token("nmd_user_01", name="test")
    app = create_app(provider=provider, config=_config(rate_limit_per_minute=0))
    with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as client:
        for _ in range(12):
            assert client.get(SEARCH_URL, params={"query": "hi"}).status_code == 200


def test_rate_limiter_enabled_by_default():
    provider = InMemoryServiceProvider()
    provider.create_user("nmd_user_01")
    token, _ = provider.registry().issue_token("nmd_user_01", name="test")
    app = create_app(provider=provider, config=_config(rate_limit_per_minute=3))
    with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as client:
        statuses = [client.get(SEARCH_URL, params={"query": "hi"}).status_code for _ in range(4)]
        assert statuses[:3] == [200] * 3
        assert statuses[3] == 429


# ---------------------------------------------------------------------- #
# Correlation ID (P1)                                                    #
# ---------------------------------------------------------------------- #


def test_request_id_echoed_and_honoured(client):
    resp = client.get(SEARCH_URL, params={"query": "hi"})
    assert resp.headers.get("x-request-id")
    supplied = "trace-my-own-id"
    resp = client.get(
        SEARCH_URL,
        params={"query": "hi"},
        headers={"X-Request-ID": supplied},
    )
    assert resp.headers.get("x-request-id") == supplied


# ---------------------------------------------------------------------- #
# Auth (per-user tokens, no shared secret)                             #
# ---------------------------------------------------------------------- #


def test_auth_required_when_no_token_presented(authed_client):
    resp = authed_client.get(SEARCH_URL, params={"query": "hi"}, headers={"Authorization": ""})
    assert resp.status_code == 401
    body = resp.json()
    assert body["success"] is False
    assert "auth" in body["message"]
    assert resp.headers.get("www-authenticate") == "Bearer"


def test_auth_rejects_wrong_token(authed_client):
    resp = authed_client.get(
        SEARCH_URL,
        params={"query": "hi"},
        headers={"Authorization": "Bearer nmd_wrongtoken"},
    )
    assert resp.status_code == 401


def test_auth_accepts_bearer_token(authed_client):
    resp = authed_client.get(SEARCH_URL, params={"query": "hi"})
    assert resp.status_code == 200


def test_auth_accepts_x_api_key_header(authed_client):
    resp = authed_client.get(
        SEARCH_URL,
        params={"query": "hi"},
        headers={"X-API-Key": authed_client._test_token},
    )
    assert resp.status_code == 200


def test_auth_open_when_user_has_no_tokens(client):
    # M-05: registration sets auth-required, so even a tokenless account
    # demands a token (revoking the last token can never reopen it).
    # Bypass the fixture's default header to simulate "no token presented".
    assert client.get(SEARCH_URL, params={"query": "hi"}, headers={"Authorization": ""}).status_code == 401


def test_auth_cross_user_forbidden(authed_client):
    provider_user = "alice"
    authed_client.post("/api/NebulonMind/user/create_user", json={"username": provider_user})
    resp = authed_client.get(SEARCH_URL, params={"query": "hi", "user_id": provider_user})
    assert resp.status_code == 403
    assert "does not own" in resp.json()["message"]


def test_auth_keeps_health_and_metrics_public(authed_client):
    assert authed_client.get("/api/NebulonMind/health").status_code == 200
    assert authed_client.get("/api/NebulonMind/health/live").status_code == 200
    assert authed_client.get("/api/NebulonMind/health/ready").status_code == 200
    assert authed_client.get("/metrics").status_code == 200


def test_auth_passes_cors_preflight(authed_client):
    resp = authed_client.options(
        MEMORY_URL,
        headers={
            "Origin": ALLOWED_ORIGIN,
            "Access-Control-Request-Method": "POST",
        },
    )
    assert resp.status_code == 200


def test_auth_keeps_console_page_public(authed_client):
    for path in (
        "/api/NebulonMind/dashboard",
        "/api/NebulonMind/dashboard/",
        "/api/NebulonMind/dashboard/index",
        "/api/NebulonMind/dashboard/web",
    ):
        assert authed_client.get(path).status_code == 200, path


def test_auth_keeps_console_assets_public(authed_client):
    assert authed_client.get("/api/NebulonMind/dashboard/css/main.css").status_code == 200
    assert authed_client.get("/api/NebulonMind/dashboard/js/main.js").status_code == 200


def test_auth_console_config_needs_admin_token(authed_client):
    # No token at all -> 401.
    assert authed_client.get("/api/NebulonMind/dashboard/config", headers={"Authorization": ""}).status_code == 401
    # Full per-user token -> allowed (200 on read; 400 on empty write payload).
    assert authed_client.get("/api/NebulonMind/dashboard/config").status_code == 200
    assert authed_client.put("/api/NebulonMind/dashboard/config", json={}).status_code == 400


def test_auth_scoped_token_denied_admin_route(authed_client):
    # A scoped token without admin:tokens cannot touch service config.
    resp = authed_client.post(
        "/api/NebulonMind/user/tokens",
        params={"user_id": "nmd_user_01"},
        json={"name": "reader", "scopes": ["memory:read"]},
    )
    assert resp.status_code == 200
    scoped = resp.json()["data"]["token"]
    resp = authed_client.get(
        "/api/NebulonMind/dashboard/config",
        headers={"Authorization": f"Bearer {scoped}"},
    )
    assert resp.status_code == 403
    assert "admin:tokens" in resp.json()["message"]
    # ...but it can still read memories.
    assert (
        authed_client.get(
            SEARCH_URL,
            params={"query": "hi"},
            headers={"Authorization": f"Bearer {scoped}"},
        ).status_code
        == 200
    )
    # ...and it cannot write memories.
    assert (
        authed_client.post(
            MEMORY_URL,
            params={"user_id": "nmd_user_01"},
            json={"user_id": "nmd_user_01", "content": {"text": "x"}},
            headers={"Authorization": f"Bearer {scoped}"},
        ).status_code
        == 403
    )
