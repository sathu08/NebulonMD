"""Per-user multi-token tests (offline, InMemory provider, no DB)."""

from fastapi.testclient import TestClient

from nmd_host.api.server import create_app
from nmd_host.api.service import InMemoryServiceProvider
from nmd_host.core.config import ServiceConfig

USER_URL = "/api/NebulonMind/user/create_user"
TOKENS_URL = "/api/NebulonMind/user/tokens"
MEMORY_URL = "/api/NebulonMind/memory"
SEARCH_URL = "/api/NebulonMind/search"


def _client(**overrides):
    cfg = ServiceConfig(rate_limit_per_minute=0, max_body_bytes=1_048_576, **overrides)
    app = create_app(provider=InMemoryServiceProvider(), config=cfg)
    return TestClient(app)


def test_create_user_issues_entry_token_once():
    with _client() as c:
        r = c.post(USER_URL, json={"username": "alice"})
        assert r.status_code == 201
        data = r.json()["data"]
        assert data["created"] is True
        assert data["token"].startswith("nmd_")
        assert data["save_required"] is True
        # re-register needs the admin token now; returns no new token
        h = {"Authorization": f"Bearer {data['token']}"}
        r2 = c.post(USER_URL, json={"username": "alice"}, headers=h)
        assert r2.status_code == 201
        assert r2.json()["data"]["created"] is False
        assert r2.json()["data"].get("token") in (None, "")


def test_protected_routes_require_token_once_issued():
    with _client() as c:
        tok = c.post(USER_URL, json={"username": "alice"}).json()["data"]["token"]
        # no token -> 401
        assert c.get(TOKENS_URL, params={"user_id": "alice"}).status_code == 401
        assert (
            c.post(
                MEMORY_URL, params={"user_id": "alice"}, json={"user_id": "alice", "content": {"text": "hi"}}
            ).status_code
            == 401
        )
        # with token -> ok, and list never leaks hash/plaintext
        h = {"Authorization": f"Bearer {tok}"}
        r = c.get(TOKENS_URL, params={"user_id": "alice"}, headers=h)
        assert r.status_code == 200
        body = r.text
        assert "token_hash" not in body
        assert tok not in body
        assert (
            c.post(
                MEMORY_URL, params={"user_id": "alice"}, json={"user_id": "alice", "content": {"text": "hi"}}, headers=h
            ).status_code
            == 201
        )


def test_cross_user_forbidden_and_revoke():
    with _client() as c:
        ta = c.post(USER_URL, json={"username": "alice"}).json()["data"]["token"]
        ha = {"Authorization": f"Bearer {ta}"}
        # M-01: after the first user, registration needs an admin token.
        tb = c.post(USER_URL, json={"username": "bob"}, headers=ha).json()["data"]["token"]
        hb = {"Authorization": f"Bearer {tb}"}
        # cross-user -> 403
        assert c.get(TOKENS_URL, params={"user_id": "bob"}, headers=ha).status_code == 403
        # second token works, revoke kills only it
        r = c.post(TOKENS_URL, params={"user_id": "alice"}, json={"name": "laptop"}, headers=ha)
        assert r.status_code == 200
        tid, tok2 = r.json()["data"]["token_id"], r.json()["data"]["token"]
        h2 = {"Authorization": f"Bearer {tok2}"}
        assert c.get(TOKENS_URL, params={"user_id": "alice"}, headers=h2).status_code == 200
        assert c.delete(f"{TOKENS_URL}/{tid}", params={"user_id": "alice"}, headers=ha).status_code == 200
        assert c.get(TOKENS_URL, params={"user_id": "alice"}, headers=h2).status_code == 401
        assert c.get(TOKENS_URL, params={"user_id": "alice"}, headers=ha).status_code == 200
        # duplicate name / limit
        assert c.post(TOKENS_URL, params={"user_id": "bob"}, json={"name": "initial"}, headers=hb).status_code == 409


def test_verify_stamps_last_used_at():
    from nmd_host.core.registry import InMemoryUserRegistry

    reg = InMemoryUserRegistry()
    reg.create_user("alice")
    tok, public = reg.issue_token("alice", name="a")
    assert public["last_used_at"] is None
    assert reg.verify_token(tok) is not None
    assert reg.list_tokens("alice")[0]["last_used_at"] is not None


def test_expired_token_rejected():
    from nmd_host.core.registry import InMemoryUserRegistry

    reg = InMemoryUserRegistry()
    reg.create_user("alice")
    tok, _ = reg.issue_token("alice", name="old", expires_at="2000-01-01T00:00:00+00:00")
    assert reg.verify_token(tok) is None
    # expired token still lists (revoked=False) but never authenticates
    assert reg.list_tokens("alice")[0]["revoked"] is False


def test_unknown_token_rejected_everywhere():
    # No shared secret exists anymore: an unknown nmd_ token 401s even on
    # user management routes; garbage tokens 401s via the middleware.
    with _client() as c:
        assert c.post(USER_URL, json={"username": "alice"}).status_code == 201
        assert (
            c.get(TOKENS_URL, params={"user_id": "alice"}, headers={"Authorization": "Bearer nmd_wrong"}).status_code
            == 401
        )
        assert (
            c.get(TOKENS_URL, params={"user_id": "alice"}, headers={"Authorization": "Bearer wrong-token"}).status_code
            == 401
        )
