"""System db_connection route: gated credential issuance (offline).

The ONLY route that returns backend credentials. Covered here:

* refuses (503) when API auth is disabled — even with a token presented;
* requires the bearer token when auth is enabled (401 otherwise);
* issues {base_url, username, password} to a bearer-authenticated caller;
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
TOKEN = "sekret-token"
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
        system_route, "NebulonDBConfig",
        type("StubNebulonDBConfig", (), {"from_env": staticmethod(lambda: stub)}),
    )


def _app(auth_token=""):
    return create_app(
        provider=InMemoryServiceProvider(),
        config=ServiceConfig(auth_token=auth_token),
    )


def _auth_headers(token=TOKEN):
    return {"Authorization": f"Bearer {token}"}


def test_refuses_when_auth_disabled(monkeypatch):
    _stub_config(monkeypatch)
    with TestClient(_app()) as client:
        resp = client.get(URL, headers=_auth_headers())
    assert resp.status_code == 503
    assert resp.json()["success"] is False
    assert "auth is disabled" in resp.json()["message"]


def test_requires_bearer_when_auth_enabled(monkeypatch):
    _stub_config(monkeypatch)
    with TestClient(_app(auth_token=TOKEN)) as client:
        assert client.get(URL).status_code == 401
        assert client.get(URL, headers=_auth_headers("wrong")).status_code == 401


def test_issues_credentials_with_bearer(monkeypatch):
    _stub_config(monkeypatch)
    with TestClient(_app(auth_token=TOKEN)) as client:
        resp = client.get(URL, headers=_auth_headers())
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["data"] == {
        "base_url": "http://localhost:6969/api/NebulonDB",
        "username": STUB_USER,
        "password": STUB_PASSWORD,
    }


def test_refuses_when_backend_unconfigured(monkeypatch):
    _stub_config(monkeypatch, username="", password="")
    with TestClient(_app(auth_token=TOKEN)) as client:
        resp = client.get(URL, headers=_auth_headers())
    assert resp.status_code == 503
    assert resp.json()["success"] is False


def test_password_never_logged(monkeypatch, caplog):
    _stub_config(monkeypatch)
    with caplog.at_level(logging.INFO, logger="nmd_host.api.routes.system"), \
            TestClient(_app(auth_token=TOKEN)) as client:
        assert client.get(URL, headers=_auth_headers()).status_code == 200
    assert STUB_PASSWORD not in caplog.text
