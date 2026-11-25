"""Per-user chat transcript API tests (fully offline)."""

import pytest
from fastapi.testclient import TestClient

from nmd_host.api.server import create_app
from nmd_host.api.service import InMemoryServiceProvider
from nmd_host.core.config import ServiceConfig


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("NEBULONMD_HOME", str(tmp_path))
    provider = InMemoryServiceProvider()
    provider.create_user("user_001")
    token, _ = provider.registry().issue_token("user_001", name="test")
    app = create_app(provider=provider, config=ServiceConfig())
    with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as c:
        yield c


def _chat(_id="c1", title="Hello", messages=None):
    return {
        "id": _id,
        "title": title,
        "messages": messages
        or [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ],
    }


def test_save_and_list_chats(client):
    resp = client.post(
        "/api/NebulonMind/chats",
        json={"user_id": "user_001", "chat": _chat()},
    )
    assert resp.status_code == 201
    assert resp.json()["success"] is True

    resp = client.get("/api/NebulonMind/chats", params={"user_id": "user_001"})
    assert resp.status_code == 200
    chats = resp.json()["data"]["chats"]
    assert len(chats) == 1
    assert chats[0]["id"] == "c1"
    assert chats[0]["title"] == "Hello"
    assert chats[0]["messages"][0]["content"] == "hi"


def test_history_is_per_user(client):
    client.post("/api/NebulonMind/chats", json={"user_id": "user_001", "chat": _chat()})
    # Unregistered usernames are rejected (never auto-registered).
    other = client.get("/api/NebulonMind/chats", params={"user_id": "someone_else"})
    assert other.status_code == 403


def test_get_and_delete_chat(client):
    client.post("/api/NebulonMind/chats", json={"user_id": "user_001", "chat": _chat()})

    resp = client.get("/api/NebulonMind/chats/c1", params={"user_id": "user_001"})
    assert resp.status_code == 200
    assert resp.json()["data"]["chat"]["id"] == "c1"

    resp = client.get("/api/NebulonMind/chats/missing", params={"user_id": "user_001"})
    assert resp.status_code == 404

    resp = client.delete("/api/NebulonMind/chats/c1", params={"user_id": "user_001"})
    assert resp.status_code == 200
    assert resp.json()["data"]["deleted"] is True
    assert client.get("/api/NebulonMind/chats", params={"user_id": "user_001"}).json()["data"]["chats"] == []


def test_upsert_overwrites_chat(client):
    client.post(
        "/api/NebulonMind/chats",
        json={"user_id": "user_001", "chat": _chat(messages=[{"role": "user", "content": "v1"}])},
    )
    client.post(
        "/api/NebulonMind/chats",
        json={"user_id": "user_001", "chat": _chat(messages=[{"role": "user", "content": "v2"}])},
    )
    chats = client.get("/api/NebulonMind/chats", params={"user_id": "user_001"}).json()["data"]["chats"]
    assert len(chats) == 1
    assert chats[0]["messages"][0]["content"] == "v2"


def test_invalid_user_id_rejected(client):
    for path in ("/api/NebulonMind/chats", "/api/NebulonMind/chats/c1"):
        resp = client.get(path, params={"user_id": "/create"})
        assert resp.status_code == 400


def test_transcript_to_chat_keeps_user_assistant_only():
    from nmd_host.agent.schemas import AgentMessage
    from nmd_host.stores.chat_history_store import transcript_to_chat

    chat = transcript_to_chat(
        "sess_1",
        "user_001",
        [
            AgentMessage(role="user", content="My name is Sathya, I work with Python"),
            AgentMessage(role="tool", content="remembered 1 memory"),
            AgentMessage(role="assistant", content="Noted!"),
        ],
    )
    assert chat["id"] == "sess_1"
    assert chat["title"].startswith("My name is Sathya")
    assert [m["role"] for m in chat["messages"]] == ["user", "assistant"]


def test_history_store_for_unknown_user_is_lenient():
    from nmd_host.stores.chat_history_store import InMemoryChatHistoryStore, history_store_for

    provider = InMemoryServiceProvider()
    store = history_store_for(provider, "ghost_user")
    assert isinstance(store, InMemoryChatHistoryStore)
    record = store.save({"id": "g1", "messages": [{"role": "user", "content": "hi"}]})
    assert record["id"] == "g1"
    # same provider + name resolves to the same store (upsert, not duplicate)
    assert history_store_for(provider, "ghost_user").list() == [record]


def test_exact_duplicate_messages_combine_into_one():
    from nmd_host.stores.chat_history_store import (
        InMemoryChatHistoryStore,
        _dedupe_messages,
        _message_key,
    )

    assert _dedupe_messages(
        [
            {"role": "user", "content": "hi"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
            {"role": "user", "content": "hi"},
        ]
    ) == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
    ]
    # key is chat-scoped: same text in another chat is a different message.
    assert _message_key("c1", "user", "hi") == _message_key("c1", "user", "hi")
    assert _message_key("c1", "user", "hi") != _message_key("c2", "user", "hi")
    assert _message_key("c1", "user", "hi") != _message_key("c1", "assistant", "hi")

    store = InMemoryChatHistoryStore("u")
    store.save(
        {
            "id": "c",
            "messages": [
                {"role": "user", "content": "hi"},
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "yo"},
            ],
        }
    )
    assert [m["content"] for m in store.get("c")["messages"]] == ["hi", "yo"]


def test_resave_grows_transcript_without_duplicates():
    from nmd_host.stores.chat_history_store import InMemoryChatHistoryStore

    store = InMemoryChatHistoryStore("u")
    store.save(
        {
            "id": "c",
            "messages": [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "hello"},
            ],
        }
    )
    store.save(
        {
            "id": "c",
            "messages": [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "hello"},
                {"role": "user", "content": "bye"},
            ],
        }
    )
    assert [m["content"] for m in store.get("c")["messages"]] == [
        "hi",
        "hello",
        "bye",
    ]


def test_legacy_user_field_is_normalized_to_requested_username():
    import json

    from nmd_host.stores.chat_history_store import ChatHistoryStore

    class _Client:
        def __init__(self):
            self.payloads = []

        def get_data(self, *args, **kwargs):
            return []

        def ensure_corpus(self, *args, **kwargs):
            return None

        def load_segment(self, corpus, segment, ndb_type, records=None, **kwargs):
            self.payloads.append(records)
            return {}

    client = _Client()
    store = ChatHistoryStore(client, "partition_1", "alice")
    store.save(
        {
            "id": "c1",
            "user": "legacy_alice",
            "title": "legacy",
            "messages": [{"role": "user", "content": "hi"}],
        }
    )
    stored = json.loads(client.payloads[0][0]["text"])
    assert stored["user"] == "alice"

    headers = {
        "c2": {
            "kind": "chat",
            "id": "c2",
            "user": "legacy_alice",
            "title": "old",
            "messages": [],
        }
    }
    chats = store._assemble(headers, {}, {})
    assert chats[0]["user"] == "alice"


def test_in_memory_store_normalizes_legacy_user():
    from nmd_host.stores.chat_history_store import InMemoryChatHistoryStore

    store = InMemoryChatHistoryStore("alice")
    saved = store.save(
        {
            "id": "c1",
            "user": "legacy_alice",
            "messages": [{"role": "user", "content": "hi"}],
        }
    )
    assert saved["user"] == "alice"
    assert store.list()[0]["user"] == "alice"
    assert store.get("c1")["user"] == "alice"
