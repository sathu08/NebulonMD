"""Headless CLI tests: process helpers and the server_ops wrappers.

These exercise the start/stop lifecycle helpers without touching a real
terminal or starting a service. Textual UI tests were removed with the TUI.
"""

from __future__ import annotations

from nmd_host.cli import commands, server_ops
from nmd_host.cli.context import _probe_host


# ---------------------------------------------------------------------- #
# server_ops                                                             #
# ---------------------------------------------------------------------- #


def test_probe_host_rewrites_bind_targets():
    assert _probe_host("0.0.0.0") == "127.0.0.1"
    assert _probe_host("::") == "127.0.0.1"
    assert _probe_host("") == "127.0.0.1"
    assert _probe_host("localhost") == "localhost"
    assert _probe_host("192.168.1.5") == "192.168.1.5"


def test_server_status_returns_tuple(monkeypatch):
    monkeypatch.setattr(server_ops, "is_port_open", lambda host, port: False)
    running, starting, pid_label = server_ops.server_status()
    assert running is False
    assert isinstance(starting, bool)
    assert pid_label in ("Present", "Not Found")


def test_backend_status_reports_unreachable(monkeypatch):
    monkeypatch.setattr(server_ops, "is_port_open", lambda host, port: False)
    reachable, addr = server_ops.backend_status()
    assert reachable is False
    assert ":" in addr


def test_is_startable_blocks_when_backend_down(monkeypatch):
    monkeypatch.setattr(commands, "SKIP_BACKEND_CHECK", False)
    monkeypatch.setattr(commands, "is_server_running", lambda host, port: False)
    monkeypatch.setattr(server_ops, "is_port_open", lambda host, port: False)
    ok, reason = server_ops.is_startable()
    assert ok is False
    assert "backend" in reason.lower()


def test_save_credentials_rejects_empty():
    ok, message = server_ops.save_credentials("", "")
    assert ok is False
    assert "empty" in message.lower()
