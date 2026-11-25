"""System db_connection route: scoped credential issuance (offline).

The ONLY route that returns backend credentials. Covered here:

* requires a per-user token (401 without one);
* requires the ``admin:db`` scope — full-access tokens pass, least-privilege
  tokens without it get 403;
* issues {base_url, username, password} to an authorized caller;
* refuses (503) when backend credentials are unconfigured;
* never logs the password.
"""

from __future__ import annotations

import logging

from fastapi.testclient import TestClient

import nmd_host.api.routes.system as system_route
from nmd_host.api.server import create_app
from nmd_host.api.service import InMemoryServiceProvider
from nmd_host.core.config import ServiceConfig

URL = "/api/NebulonMind/system/db_connection"
STUB_USER = "ndb_admin"
STUB_PASSWORD = "ndb-s3cret-value"


class _StubDBConfig:
    def __init__(self, username=STUB_USER, password=STUB_PASSWORD):
        self._username = username
        self._password = password

    @property
    def base_url(self):
        return "http://localhost:6969/api/NebulonDB"

    @property
    def username(self):
        return self._username

    @property
    def password(self):
        return self._password

    @classmethod
    def from_env(cls):
        raise AssertionError("stubbed per test")


def _stub_config(monkeypatch, username=STUB_USER, password=STUB_PASSWORD):
    stub = _StubDBConfig(username, password)
    monkeypatch.setattr(
        system_route,
        "NebulonDBConfig",
        type("StubNebulonDBConfig", (), {"from_env": staticmethod(lambda: stub)}),
    )


def _app_with_user(username="alice", scopes=None):
    provider = InMemoryServiceProvider()
    provider.create_user(username)
    token, _ = provider.registry().issue_token(username, name="t", scopes=scopes)
    app = create_app(provider=provider, config=ServiceConfig())
    return app, token


def test_requires_bearer_token(monkeypatch):
    _stub_config(monkeypatch)
    app, _ = _app_with_user()
    with TestClient(app) as client:
        assert client.get(URL).status_code == 401
        assert client.get(URL, headers={"Authorization": "Bearer nmd_wrong"}).status_code == 401


def test_issues_credentials_with_explicit_admin_db_scope(monkeypatch):
    _stub_config(monkeypatch)
    app, token = _app_with_user(scopes=["admin:db"])
    with TestClient(app) as client:
        resp = client.get(URL, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["data"] == {
        "base_url": "http://localhost:6969/api/NebulonDB",
        "username": STUB_USER,
        "password": STUB_PASSWORD,
    }


def test_full_access_token_refused_for_credentials(monkeypatch):
    # M-02: full-access (empty-scope) tokens do not qualify for issuance.
    _stub_config(monkeypatch)
    app, token = _app_with_user()
    with TestClient(app) as client:
        resp = client.get(URL, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 403


def test_scoped_admin_db_token_passes(monkeypatch):
    _stub_config(monkeypatch)
    app, token = _app_with_user(scopes=["admin:db"])
    with TestClient(app) as client:
        assert client.get(URL, headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_scoped_token_without_admin_db_denied(monkeypatch):
    _stub_config(monkeypatch)
    app, token = _app_with_user(scopes=["memory:read"])
    with TestClient(app) as client:
        resp = client.get(URL, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 403
    assert "admin:db" in resp.json()["message"]


def test_not_user_bound_but_still_scoped(monkeypatch):
    # db_connection is service-level (no user_id): any verified token with
    # an explicitly granted admin:db scope passes, regardless of owner.
    _stub_config(monkeypatch)
    app, token = _app_with_user(username="alice", scopes=["admin:db"])
    provider = app.state.provider
    provider.create_user("bob")
    with TestClient(app) as client:
        assert client.get(URL, headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_refuses_when_backend_unconfigured(monkeypatch):
    _stub_config(monkeypatch, username="", password="")
    app, token = _app_with_user(scopes=["admin:db"])
    with TestClient(app) as client:
        resp = client.get(URL, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 503
    assert resp.json()["success"] is False


def test_password_never_logged(monkeypatch, caplog):
    _stub_config(monkeypatch)
    app, token = _app_with_user(scopes=["admin:db"])
    with caplog.at_level(logging.INFO, logger="nmd_host.api.routes.system"), TestClient(app) as client:
        assert client.get(URL, headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert STUB_PASSWORD not in caplog.text
