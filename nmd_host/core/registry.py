"""Username → user_id registry (explicit registration, no auto-register).

NebulonMind's identity layer lives in a dedicated ``nmd_Secrets``
(COSMOS) corpus under the ``Authentication`` segment, holding rows of
``{username, unique_id}``. Only this segment is identity-only; memory data
stays in ``mind_truth`` / ``mind_semantic`` under ``user_{unique_id}``.

Registration is explicit: a client calls ``/user/create_user`` first (or
``UserRegistry.create_user`` directly) and the system generates the opaque
``unique_id`` (``user_<hex>``). No code path auto-registers a username —
an unregistered username is rejected everywhere (the registry raises
``UserNotFoundError``, surfaced as HTTP 401/403 by the API gate).

Two implementations ship:

* ``NebulonDBUserRegistry`` — persistence over the NebulonDB REST API
  (COSMOS ``nmd_Secrets`` / ``Authentication``), used by the production
  ``DefaultServiceProvider``.
* ``InMemoryUserRegistry`` — a dict-backed fake for offline tests so no
  NebulonDB is required (mirrors the ``InMemoryServiceProvider``).
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Dict, List, Optional, Tuple

if TYPE_CHECKING:
    from ..api import NebulonDBClient

logger = logging.getLogger("nmd_host.core.registry")

# M-19: serialize check-then-insert registration (TOCTOU guard).
_registry_lock = threading.Lock()


class UserNotFoundError(RuntimeError):
    """Raised when a username is used without having been registered.

    Registration is explicit via ``create_user``; there is no auto-register,
    so an unknown username is always an error (surfaced as HTTP 401/403).
    """

    def __init__(self, username: str) -> None:
        super().__init__(f"username {username!r} not registered; call /user/create_user")
        self.username = username


def _random_user_id() -> str:
    return f"user_{uuid.uuid4().hex[:8]}"


# ---------------------------------------------------------------------- #
# Per-user API tokens (multi-token, GitHub-PAT style)                    #
# ---------------------------------------------------------------------- #

TOKEN_PREFIX = "nmd_"
MAX_TOKENS_PER_USER = 10


def _new_token_plaintext() -> str:
    import secrets as _secrets

    return f"{TOKEN_PREFIX}{_secrets.token_urlsafe(32)}"


def _parse_expiry(value: object) -> Optional["datetime.datetime"]:
    """Parse an ISO-8601 expiry to an aware datetime (M-20).

    String comparison breaks across timezone offsets (``+00:00`` vs ``Z``
    vs naive), so parse and compare real timestamps; unparseable values
    mean "no usable expiry" rather than a wrong verdict.
    """
    import datetime as _dt

    if not value:
        return None
    try:
        parsed = _dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_dt.timezone.utc)
    return parsed


def _is_expired(value: object, now: Optional["datetime.datetime"] = None) -> bool:
    """True when an ISO-8601 expiry is in the past (M-20: parsed, not string-compared)."""
    import datetime as _dt

    expires_at = _parse_expiry(value)
    if expires_at is None:
        return False
    moment = now or _dt.datetime.now(_dt.timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=_dt.timezone.utc)
    return moment >= expires_at


def _new_token_id() -> str:
    return f"tok_{uuid.uuid4().hex[:8]}"


def _hash_token(plaintext: str) -> str:
    import hashlib as _hashlib

    return _hashlib.sha256((plaintext or "").encode("utf-8")).hexdigest()


def _token_prefix(plaintext: str) -> str:
    core = plaintext or ""
    if core.startswith(TOKEN_PREFIX):
        core = core[len(TOKEN_PREFIX) :]
    return core[:8]


def _stale_last_used(last_used_at, now_iso: str, max_age_seconds: int = 3600) -> bool:
    """True when a token's ``last_used_at`` needs rewriting.

    Throttles writes: at most one stamp per token per hour so verification
    (which runs on every authenticated request) stays a cheap read.
    """
    if not last_used_at:
        return True
    try:
        from datetime import datetime, timezone as _tz

        prev = datetime.fromisoformat(str(last_used_at))
        now = datetime.fromisoformat(now_iso)
        if prev.tzinfo is None:
            prev = prev.replace(tzinfo=_tz.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=_tz.utc)
        return (now - prev).total_seconds() >= max_age_seconds
    except Exception:
        return True


def _public_token(doc: Dict) -> Dict:
    """Strip secrets for API responses (never leak hash/plaintext)."""
    return {
        "token_id": doc.get("token_id", ""),
        "name": doc.get("name", ""),
        "prefix": doc.get("prefix", ""),
        "scopes": list(doc.get("scopes") or []),
        "created_at": doc.get("created_at", ""),
        "expires_at": doc.get("expires_at"),
        "last_used_at": doc.get("last_used_at"),
        "revoked": bool(doc.get("revoked", False)),
    }


class UserRegistry(ABC):
    """Identity contract: bootstrap / create_user / resolve / verify."""

    def __init__(self, corpus: str = "nmd_Secrets", segment: str = "Authentication") -> None:
        self.corpus = corpus
        self.segment = segment

    @abstractmethod
    def bootstrap(self) -> None:
        """Ensure the identity corpus + segment exist (idempotent)."""

    @abstractmethod
    def create_user(self, username: str) -> Tuple[str, bool]:
        """Register a user, returning ``(unique_id, created)``.

        Idempotent: re-calling with an already-registered username returns
        the stored id with ``created=False``.
        """

    @abstractmethod
    def resolve(self, username: str) -> str:
        """Map a registered username to its ``unique_id``.

        Raises ``UserNotFoundError`` when the username is unregistered.
        """

    def verify(self, username: str) -> str:
        """Gate for every operation: resolve (raise on unregistered)."""
        return self.resolve(username)

    # -- per-user tokens (multi-token) ---------------------------------- #
    def issue_token(
        self,
        username: str,
        name: str = "initial",
        scopes: Optional[List[str]] = None,
        expires_at: Optional[str] = None,
    ) -> Tuple[str, Dict]:
        """Create a new token for a registered user, returning (plaintext, public)."""
        raise NotImplementedError

    def list_tokens(self, username: str) -> List[Dict]:
        """Public token metadata for a user (never hashes/plaintext)."""
        raise NotImplementedError

    def revoke_token(self, username: str, token_id: str) -> bool:
        """Mark a token revoked; True when found."""
        raise NotImplementedError

    def verify_token(self, plaintext: str) -> Optional[Dict]:
        """Validate a presented token -> {username, unique_id, token_id, scopes} or None."""
        raise NotImplementedError

    def user_has_tokens(self, username: str) -> bool:
        """True when the user owns at least one non-revoked token."""
        try:
            return any(not t.get("revoked") for t in self.list_tokens(username))
        except Exception:
            return False

    def auth_required(self, username: str) -> bool:
        """True when the user must always present a token (M-05).

        Set at registration and never cleared by revocation, so revoking
        the last token cannot turn the account open.
        """
        return True

    def user_count(self) -> int:
        """Number of registered usernames (M-01 bootstrap gate)."""
        raise NotImplementedError


class NebulonDBUserRegistry(UserRegistry):
    """Production registry persisted via the NebulonDB REST API."""

    def __init__(
        self,
        client: NebulonDBClient,
        corpus: str = "nmd_Secrets",
        segment: str = "Authentication",
    ) -> None:
        super().__init__(corpus=corpus, segment=segment)
        self._api = client

    def bootstrap(self) -> None:
        self._api.ensure_segment(self.corpus, self.segment, "cosmos", set_columns=["text"])

    def _raw_rows(self) -> List[Dict]:
        """All decoded rows plus backend ``_id`` (for delete/revoke)."""
        rows: List[Dict] = []
        for record in self._api.get_data(self.corpus, self.segment, "cosmos"):
            try:
                doc = json.loads(record.get("text") or "")
            except (TypeError, ValueError):
                continue
            if isinstance(doc, dict):
                doc = dict(doc)
                doc["_backend_id"] = record.get("_id")
                rows.append(doc)
        return rows

    def _records(self) -> List[Dict]:
        """Decode the identity rows stored in the COSMOS `text` column.

        The COSMOS engine persists a single ``text`` column per record (plus
        a few metadata fields and the backend-assigned ``_id``), so each
        identity ``{username, unique_id}`` pair is JSON-encoded into ``text``
        exactly like ``TruthStore`` does for memory documents. Rows that are
        not valid JSON objects (e.g. a seeded placeholder or legacy flat
        rows) are skipped. Token rows (``kind=="token"``) are excluded here.
        """
        rows: List[Dict] = []
        for doc in self._raw_rows():
            if doc.get("kind") == "token":
                continue
            if "username" in doc and "unique_id" in doc:
                rows.append(doc)
        return rows

    def _token_docs(self) -> List[Dict]:
        docs: List[Dict] = []
        for doc in self._raw_rows():
            if doc.get("kind") == "token" and doc.get("token_hash"):
                docs.append(doc)
        return docs

    def issue_token(
        self,
        username: str,
        name: str = "initial",
        scopes: Optional[List[str]] = None,
        expires_at: Optional[str] = None,
    ) -> Tuple[str, Dict]:
        from datetime import datetime, timezone as _tz

        username = (username or "").strip()
        unique_id = self.resolve(username)  # raises when unregistered
        name = (name or "initial").strip() or "initial"
        existing = [d for d in self._token_docs() if d.get("username") == username and not d.get("revoked")]
        if len(existing) >= MAX_TOKENS_PER_USER:
            raise ValueError(f"token limit reached ({MAX_TOKENS_PER_USER}/user)")
        if any(d.get("name") == name and not d.get("revoked") for d in existing):
            raise ValueError(f"token name {name!r} already exists")
        plaintext = _new_token_plaintext()
        now = datetime.now(_tz.utc).isoformat()
        doc = {
            "kind": "token",
            "token_id": _new_token_id(),
            "username": username,
            "unique_id": unique_id,
            "name": name,
            "token_hash": _hash_token(plaintext),
            "prefix": _token_prefix(plaintext),
            "scopes": list(scopes or []),
            "created_at": now,
            "expires_at": expires_at,
            "last_used_at": None,
            "revoked": False,
        }
        self._api.load_segment(
            self.corpus,
            self.segment,
            "cosmos",
            records=[{"text": json.dumps(doc)}],
            set_columns=["text"],
        )
        return plaintext, _public_token(doc)

    def list_tokens(self, username: str) -> List[Dict]:
        username = (username or "").strip()
        self.resolve(username)  # raises when unregistered
        return [_public_token(d) for d in self._token_docs() if d.get("username") == username]

    def revoke_token(self, username: str, token_id: str) -> bool:
        username = (username or "").strip()
        self.resolve(username)
        matches = [
            doc for doc in self._token_docs()
            if doc.get("username") == username and doc.get("token_id") == token_id
        ]
        if not matches:
            return False
        if all(d.get("revoked") for d in matches):
            return True  # already revoked
        # M-08: write the revoked copy FIRST, then delete the originals.
        # verify_token treats any token_id with a revoked copy as dead, so
        # even a failed delete cannot resurrect the token.
        for doc in matches:
            if doc.get("revoked"):
                continue
            revoked_doc = {k: v for k, v in doc.items() if k != "_backend_id"}
            revoked_doc["revoked"] = True
            try:
                self._api.load_segment(
                    self.corpus,
                    self.segment,
                    "cosmos",
                    records=[{"text": json.dumps(revoked_doc)}],
                    set_columns=["text"],
                )
            except Exception as exc:
                logger.error("revoke_token: failed to write revoked copy for %s: %s", token_id, exc)
                return False
        for doc in matches:
            if doc.get("revoked"):
                continue
            backend_id = doc.pop("_backend_id", None)
            if backend_id is not None:
                try:
                    self._api.delete_record(self.corpus, self.segment, "cosmos", backend_id)
                except Exception as exc:
                    # Token is already dead (revoked copy written above);
                    # the stale original is neutralized by verify_token.
                    logger.warning("revoke_token: original delete failed for %s (neutralized): %s", token_id, exc)
        return True

    def verify_token(self, plaintext: str) -> Optional[Dict]:
        if not plaintext or not str(plaintext).startswith(TOKEN_PREFIX):
            return None
        want = _hash_token(str(plaintext))
        from datetime import datetime, timezone as _tz

        now_iso = datetime.now(_tz.utc).isoformat()
        docs = self._token_docs()
        # M-08: a revoked copy neutralizes stale originals (e.g. a delete
        # that failed after the revoked copy was written). Collect the
        # revoked token_ids first, then never match them.
        revoked_ids = {str(d.get("token_id")) for d in docs if d.get("revoked")}
        for doc in docs:
            if doc.get("revoked") or str(doc.get("token_id")) in revoked_ids:
                continue
            import hmac as _hmac

            if not _hmac.compare_digest(str(doc.get("token_hash", "")), want):
                continue
            expires_at = doc.get("expires_at")
            if expires_at and _is_expired(expires_at):
                continue
            # Stamp last use (throttled, best-effort — auth never fails here).
            if _stale_last_used(doc.get("last_used_at"), now_iso):
                backend_id = doc.get("_backend_id")
                try:
                    # M-24: write the stamped copy FIRST, then delete the
                    # original. A failure between the two must leave the
                    # token usable (stale timestamp), never deleted.
                    stamped = {k: v for k, v in doc.items() if k != "_backend_id"}
                    stamped["last_used_at"] = now_iso
                    self._api.load_segment(
                        self.corpus,
                        self.segment,
                        "cosmos",
                        records=[{"text": json.dumps(stamped)}],
                        set_columns=["text"],
                    )
                    doc["last_used_at"] = now_iso
                    doc.pop("_backend_id", None)
                    if backend_id is not None:
                        try:
                            self._api.delete_record(self.corpus, self.segment, "cosmos", backend_id)
                        except Exception as exc:
                            logger.debug("last_used_at: original delete failed (stale copy remains): %s", exc)
                except Exception as exc:
                    logger.debug("last_used_at stamp failed, keeping old value: %s", exc)
                    pass
            return {
                "username": doc.get("username", ""),
                "unique_id": doc.get("unique_id", ""),
                "token_id": doc.get("token_id", ""),
                "scopes": list(doc.get("scopes") or []),
            }
        return None

    def create_user(self, username: str) -> Tuple[str, bool]:
        username = (username or "").strip()
        with _registry_lock:
            existing = self._lookup(username)
            if existing is not None:
                return existing, False
            unique_id = _random_user_id()
            self._api.load_segment(
                self.corpus,
                self.segment,
                "cosmos",
                records=[{"text": json.dumps({"username": username, "unique_id": unique_id, "auth_required": True})}],
                set_columns=["text"],
            )
            return unique_id, True

    def resolve(self, username: str) -> str:
        existing = self._lookup((username or "").strip())
        if existing is None:
            raise UserNotFoundError(username)
        return existing

    def _lookup(self, username: str) -> Optional[str]:
        if not username:
            raise UserNotFoundError(username)
        for record in self._records():
            if record.get("username") == username:
                unique_id = record.get("unique_id")
                if unique_id:
                    return unique_id
        return None

    def auth_required(self, username: str) -> bool:
        """M-05: registration sets the flag; revocation never clears it.

        Unknown users raise (callers check existence first); existing
        records without the flag default to True (fail closed, M-07).
        """
        for record in self._records():
            if record.get("username") == (username or "").strip():
                return bool(record.get("auth_required", True))
        raise UserNotFoundError(username)

    def user_count(self) -> int:
        """Number of registered usernames (M-01 bootstrap gate)."""
        return len(self._records())


class InMemoryUserRegistry(UserRegistry):
    """Dict-backed registry for offline tests (no NebulonDB)."""

    def __init__(self, corpus: str = "nmd_Secrets", segment: str = "Authentication") -> None:
        super().__init__(corpus=corpus, segment=segment)
        self._users: Dict[str, str] = {}
        self._auth_required: set = set()
        self._tokens: Dict[str, Dict] = {}  # token_hash -> full doc
        self._by_id: Dict[str, str] = {}  # token_id -> token_hash

    def bootstrap(self) -> None:
        # No-op: identity state is held in memory.
        pass

    def create_user(self, username: str) -> Tuple[str, bool]:
        username = (username or "").strip()
        with _registry_lock:
            existing = self._users.get(username)
            if existing is not None:
                return existing, False
            unique_id = _random_user_id()
            self._users[username] = unique_id
            self._auth_required.add(username)
            return unique_id, True

    def resolve(self, username: str) -> str:
        username = (username or "").strip()
        unique_id = self._users.get(username)
        if unique_id is None:
            raise UserNotFoundError(username)
        return unique_id

    def auth_required(self, username: str) -> bool:
        """M-05: always True — set at registration, never cleared."""
        self.resolve(username)  # raises when unregistered
        return True

    def user_count(self) -> int:
        """Number of registered usernames (M-01 bootstrap gate)."""
        return len(self._users)

    def issue_token(
        self,
        username: str,
        name: str = "initial",
        scopes: Optional[List[str]] = None,
        expires_at: Optional[str] = None,
    ) -> Tuple[str, Dict]:
        from datetime import datetime, timezone as _tz

        username = (username or "").strip()
        unique_id = self.resolve(username)
        name = (name or "initial").strip() or "initial"
        live = [d for d in self._tokens.values() if d.get("username") == username and not d.get("revoked")]
        if len(live) >= MAX_TOKENS_PER_USER:
            raise ValueError(f"token limit reached ({MAX_TOKENS_PER_USER}/user)")
        if any(d.get("name") == name for d in live):
            raise ValueError(f"token name {name!r} already exists")
        plaintext = _new_token_plaintext()
        doc = {
            "kind": "token",
            "token_id": _new_token_id(),
            "username": username,
            "unique_id": unique_id,
            "name": name,
            "token_hash": _hash_token(plaintext),
            "prefix": _token_prefix(plaintext),
            "scopes": list(scopes or []),
            "created_at": datetime.now(_tz.utc).isoformat(),
            "expires_at": expires_at,
            "last_used_at": None,
            "revoked": False,
        }
        self._tokens[doc["token_hash"]] = doc
        self._by_id[doc["token_id"]] = doc["token_hash"]
        return plaintext, _public_token(doc)

    def list_tokens(self, username: str) -> List[Dict]:
        username = (username or "").strip()
        self.resolve(username)
        return [_public_token(d) for d in self._tokens.values() if d.get("username") == username]

    def revoke_token(self, username: str, token_id: str) -> bool:
        username = (username or "").strip()
        self.resolve(username)
        token_hash = self._by_id.get(token_id)
        if token_hash is None:
            return False
        doc = self._tokens.get(token_hash)
        if doc is None or doc.get("username") != username:
            return False
        doc["revoked"] = True
        return True

    def verify_token(self, plaintext: str) -> Optional[Dict]:
        if not plaintext or not str(plaintext).startswith(TOKEN_PREFIX):
            return None
        doc = self._tokens.get(_hash_token(str(plaintext)))
        if doc is None or doc.get("revoked"):
            return None
        from datetime import datetime, timezone as _tz

        if _is_expired(doc.get("expires_at")):
            return None
        doc["last_used_at"] = datetime.now(_tz.utc).isoformat()
        return {
            "username": doc.get("username", ""),
            "unique_id": doc.get("unique_id", ""),
            "token_id": doc.get("token_id", ""),
            "scopes": list(doc.get("scopes") or []),
        }

    @property
    def users(self) -> Dict[str, str]:
        """Registered username → unique_id mapping (test introspection)."""
        return dict(self._users)


__all__ = [
    "InMemoryUserRegistry",
    "MAX_TOKENS_PER_USER",
    "NebulonDBUserRegistry",
    "TOKEN_PREFIX",
    "UserNotFoundError",
    "UserRegistry",
]
