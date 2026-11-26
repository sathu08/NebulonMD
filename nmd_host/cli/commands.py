"""Server lifecycle commands for the NebulonMind CLI.

``start_server`` / ``stop_server`` / ``restart_server`` manage the
NebulonMind API service as a background uvicorn subprocess, using the
process helpers from :mod:`nmd_host.cli.helpers`. ``start_server`` refuses
to boot when the NebulonDB backend is unreachable and verifies backend
credentials are present in ``.env`` (prompting to create them when missing).
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
import time

import platform
import subprocess

from getpass import getpass

from nmd_host.core.config import _load_cfg, _nmd_home
from nmd_host.utils.constants import (
    API_HOST_DEFAULT,
    API_PORT_DEFAULT,
    APP_NAME,
    NEBULONDB_API_HOST_DEFAULT,
    NEBULONDB_API_PORT_DEFAULT,
    NEBULONMIND_BANNER,
    SERVER_GETTING_READY_MESSAGE,
)
from .helpers import (
    find_pid_on_port,
    is_pid_alive,
    is_port_open,
    kill_process,
    kill_process_tree,
)


NMD_HOME = _nmd_home()

_load_cfg()

HOST = os.environ.get("NMD_API_HOST", os.environ.get("NEBULONDMIND_API_HOST", API_HOST_DEFAULT))
PORT = int(
    os.environ.get(
        "NMD_API_PORT",
        os.environ.get("NEBULONDMIND_API_PORT", str(API_PORT_DEFAULT)),
    )
)

LOG_DIR = NMD_HOME / "logs"
PID_FILE = NMD_HOME / "nebulonmind.pid"
SERVER_MODULE = "nmd_host.cli.serve"

ENV_FILE = NMD_HOME / ".env"

NEBULONDB_API_HOST = os.environ.get(
    "NDB_API_HOST",
    os.environ.get("NEBULONDB_API_HOST", NEBULONDB_API_HOST_DEFAULT),
)
NEBULONDB_API_PORT = int(
    os.environ.get(
        "NDB_API_PORT",
        os.environ.get("NEBULONDB_API_PORT", str(NEBULONDB_API_PORT_DEFAULT)),
    )
)
SKIP_BACKEND_CHECK = os.environ.get("NMD_SKIP_BACKEND_CHECK", "false").lower() in (
    "true",
    "1",
    "yes",
)

# Directory names never descended into while clearing ``__pycache__`` —
# virtualenvs / tool caches hold thousands of bytecode dirs that are not ours.
PYCACHE_PRUNE_DIRS = {".git", ".venv", "venv", "node_modules", ".mypy_cache"}


logger = logging.getLogger("nmd_host.cli.commands")


def _out(message: str) -> None:
    """Write to the console only when not inside the Textual TUI.

    The TUI renders its own status/notifications; raw prints would corrupt
    the screen. The CLI path keeps the existing ``print`` behaviour.
    """
    if not _in_tui():
        print(message)


def _in_tui() -> bool:
    try:
        from .context import tui_mode

        return tui_mode()
    except Exception:
        return False


def _clear_pycache() -> int:
    """Delete every ``__pycache__`` directory under ``NMD_HOME``.

    Keeps stale bytecode from shadowing freshly edited sources between
    restarts. Hidden/foreign trees (git, virtualenvs, node_modules) are
    pruned so only NebulonMind's own caches are touched. Returns the
    number of directories removed.
    """
    removed = 0
    for dirpath, dirnames, _files in os.walk(NMD_HOME, topdown=True):
        dirnames[:] = [d for d in dirnames if d not in PYCACHE_PRUNE_DIRS]
        for name in list(dirnames):
            if name == "__pycache__":
                shutil.rmtree(os.path.join(dirpath, name), ignore_errors=True)
                dirnames.remove(name)
                removed += 1
    return removed


def is_server_running(host: str, port: int) -> bool:
    """Return True if a server is already listening on ``host:port``."""
    return is_port_open(host, port)


def is_nebulondb_reachable() -> bool:
    """Return True if the NebulonDB backend is reachable on its configured address:port."""
    return is_port_open(NEBULONDB_API_HOST, NEBULONDB_API_PORT)


def _harden_secret_file(path) -> None:
    """Best-effort owner-only permissions on a secret-bearing file (M-12)."""
    try:
        os.chmod(path, 0o600)
    except OSError as exc:
        logger.warning("could not chmod 600 %s: %s", path, exc)


def _warn_loose_secret_file(path) -> None:
    """Warn when an existing secret file is group/other-readable (M-12)."""
    try:
        if path.exists() and path.stat().st_mode & 0o077:
            logger.warning(
                "insecure permissions on %s (%o): run 'chmod 600 %s'",
                path, path.stat().st_mode & 0o777, path,
            )
    except OSError:
        pass


def _read_env() -> dict:
    """Return ``{KEY: value}`` entries currently stored in ``.env``."""
    _warn_loose_secret_file(ENV_FILE)
    entries: dict = {}
    if not ENV_FILE.exists():
        return entries
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        entries[key.strip()] = value.strip().strip('"').strip("'")
    return entries


def _write_env_key(key: str, value: str) -> None:
    """Write (or update) a single ``KEY=value`` in ``.env``, preserving comments."""
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else []
    replaced = False
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, _, _ = stripped.partition("=")
        if k.strip() == key:
            lines[i] = f"{key}={value}"
            replaced = True
            break
    if not replaced:
        lines.append(f"{key}={value}")
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _harden_secret_file(ENV_FILE)


def backend_credentials_present() -> bool:
    """Return True when ``.env`` holds non-empty NEBULONDB_USERNAME/PASSWORD."""
    if not ENV_FILE.exists():
        return False
    entries = _read_env()
    return bool(entries.get("NEBULONDB_USERNAME", "").strip() and entries.get("NEBULONDB_PASSWORD", "").strip())


def _valid_startup_username(name: str) -> bool:
    """Usernames are non-empty and never look like a slash command."""
    name = (name or "").strip()
    return bool(name) and not name.startswith("/") and len(name) <= 64


def ensure_startup_user() -> str:
    """Ensure a startup username is configured, returning it (or ``""``).

    Precedence: ``NMD_BACKGROUND_USER`` env/cfg first (no prompt). Otherwise,
    in an interactive CLI, prompt once and persist the answer to ``.env``
    (``NMD_BACKGROUND_USER``) plus ``nebulonmd.cfg`` (``[background]``) so
    restarts and the daemon child see it. Non-interactive (daemon spawn,
    TUI, piped stdin) returns ``""`` — the server then starts with no
    default user and every username registers via ``POST /user/create_user``.
    """
    existing = (os.environ.get("NMD_BACKGROUND_USER", "") or "").strip()
    if not _valid_startup_username(existing):
        # The CLI process never sources `.env` — check the file directly.
        existing = (_read_env().get("NMD_BACKGROUND_USER", "") or "").strip()
    if _valid_startup_username(existing):
        os.environ["NMD_BACKGROUND_USER"] = existing
        return existing
    if _in_tui():
        return ""
    try:
        interactive = sys.stdin.isatty()
    except Exception:
        interactive = False
    if not interactive:
        return ""
    try:
        answer = input("Mind username (created on start, empty to skip) [none]: ").strip()
    except (EOFError, KeyboardInterrupt):
        _out("")
        return ""
    if not answer:
        return ""
    if not _valid_startup_username(answer):
        _out("Invalid username (must not start with '/'). Skipping default user.")
        return ""
    _write_env_key("NMD_BACKGROUND_USER", answer)
    os.environ["NMD_BACKGROUND_USER"] = answer
    try:
        from nmd_host.core.config.nmd_config import NMDConfig

        NMDConfig().set_background_user(answer)
    except Exception:
        pass
    _out(f"Startup username '{answer}' saved (NMD_BACKGROUND_USER).")
    return answer


def ensure_backend_credentials() -> bool:
    """Ensure ``.env`` exists and holds ``NEBULONDB_USERNAME``/``NEBULONDB_PASSWORD``.

    In the CLI, missing credentials prompt the user interactively and save
    them to ``.env`` (returns False when declined). In the TUI the prompt is
    handled by a modal screen, so here we only report availability.
    """
    if backend_credentials_present():
        _out(f"Backend credentials found in {ENV_FILE.name}.")
        return True
    if _in_tui():
        return False
    if not ENV_FILE.exists():
        _out(f".env file not found at: {ENV_FILE}")
        _out("NebulonMind needs NEBULONDB_USERNAME and NEBULONDB_PASSWORD to connect.")
    else:
        _out(".env exists but NEBULONDB_USERNAME / NEBULONDB_PASSWORD are missing.")

    choice = (
        input("Enter credentials now (saved to .env) or create them manually? [enter to type them / 'skip']: ")
        .strip()
        .lower()
    )

    if choice == "skip":
        _out(
            "Please add NEBULONDB_USERNAME and NEBULONDB_PASSWORD to .env "
            "and re-run. NebulonMind will not start without them."
        )
        return False

    username = input("NEBULONDB_USERNAME: ").strip()
    if sys.stdin.isatty():
        password = getpass("NEBULONDB_PASSWORD: ")
    else:
        password = input("NEBULONDB_PASSWORD: ")
    if not username or not password:
        _out("ERROR: username and password cannot be empty.")
        return False

    return save_backend_credentials(username, password)


def save_backend_credentials(username: str, password: str) -> bool:
    """Persist backend credentials to ``.env``; returns True on success."""
    if not username or not password:
        return False
    if not ENV_FILE.exists():
        ENV_FILE.write_text("", encoding="utf-8")
    _write_env_key("NEBULONDB_USERNAME", username)
    _write_env_key("NEBULONDB_PASSWORD", password)
    _out(f"Credentials saved to {ENV_FILE.name}.")
    return True


def audit_users() -> bool:
    """List registered users with token counts and auth flags (M-07).

    Helps operators find tokenless or legacy accounts. Read-only; needs
    the backend reachable and ``.env`` backend credentials.
    Returns True on success.
    """
    from nmd_host.api.client import NebulonDBClient
    from nmd_host.core.config import NebulonDBConfig

    if not backend_credentials_present():
        _out("Backend credentials missing in .env — run `nebulonmind start` first.")
        return False
    if not is_nebulondb_reachable():
        _out("NebulonDB is not reachable — start it first.")
        return False
    try:
        client = NebulonDBClient(NebulonDBConfig.from_env())
        from nmd_host.core.registry import NebulonDBUserRegistry

        registry = NebulonDBUserRegistry(client)
        users = sorted({d.get("username", "") for d in registry._records()} | {
            d.get("username", "") for d in registry._token_docs()
        } - {""})
        if not users:
            _out("No registered users.")
            return True
        _out(f"{'username':<32} {'tokens':<7} auth_required")
        for name in users:
            try:
                live = [d for d in registry._token_docs()
                        if d.get("username") == name and not d.get("revoked")]
                flag = registry.auth_required(name)
            except Exception as exc:
                _out(f"{name:<32} {'?':<7} lookup failed: {exc}")
                continue
            _out(f"{name:<32} {len(live):<7} {flag}")
        return True
    except Exception as exc:
        _out(f"Audit failed: {exc}")
        return False


def issue_cli_token(username: str, name: str = "cli") -> bool:
    """Mint a per-user API token from the server machine and print it once.

    Admin escape hatch for lost tokens: runs against NebulonDB directly
    (needs it reachable + ``.env`` backend credentials), so it works even
    when no valid token exists to call the HTTP API. The user must already
    be registered — this never auto-creates users. Returns True on success.
    """
    from nmd_host.api.client import NebulonDBClient
    from nmd_host.core.config import NebulonDBConfig
    from nmd_host.core.registry import MAX_TOKENS_PER_USER, UserNotFoundError

    username = (username or "").strip()
    name = (name or "cli").strip() or "cli"
    if not username or username.startswith("/"):
        _out("Usage: nebulonmind token <username> [name]")
        return False
    if not backend_credentials_present():
        _out("Backend credentials missing in .env — run `nebulonmind start` first.")
        return False
    if not is_nebulondb_reachable():
        _out("NebulonDB is not reachable — start it first.")
        return False
    try:
        client = NebulonDBClient(NebulonDBConfig.from_env())
        from nmd_host.core.registry import NebulonDBUserRegistry

        registry = NebulonDBUserRegistry(client)
        # Auto-unique name: cli, cli-2, cli-3 ... (limit errors still abort).
        candidate, suffix = name, 2
        while True:
            try:
                plaintext, public = registry.issue_token(username, name=candidate)
                break
            except ValueError as exc:
                if "already exists" not in str(exc) or suffix > 99:
                    raise
                candidate = f"{name}-{suffix}"
                suffix += 1
    except UserNotFoundError:
        _out(f"User {username!r} is not registered. Create it first via the dashboard /create")
        _out(f"or: curl -X POST http://{HOST}:{PORT}/api/NebulonMind/user/create_user")
        _out(f'    -d \'{{"username": "{username}"}}\'')
        return False
    except ValueError as exc:
        _out(f"Cannot issue token: {exc}")
        return False
    except Exception as exc:
        _out(f"Token issuance failed: {exc}")
        return False
    _out(f"Token for user {username!r} (name {public.get('name', name)!r}, id {public.get('token_id', '')}):")
    _out("")
    _out(f"  {plaintext}")
    _out("")
    _out(f"SAVE THIS NOW — shown once, never stored in plaintext. Limit: {MAX_TOKENS_PER_USER} live tokens per user.")
    return True


def start_server(foreground: bool = False) -> bool:
    # ----- Handle stale PID file -----
    if PID_FILE.exists():
        try:
            pid = int(PID_FILE.read_text().strip())
            if is_pid_alive(pid):
                _out(f"Server is already running (PID {pid}).")
                return False
            else:
                _out(f"Found stale PID file (PID {pid}). Removing it.")
                PID_FILE.unlink(missing_ok=True)
        except (ValueError, FileNotFoundError):
            PID_FILE.unlink(missing_ok=True)

    if is_server_running(HOST, PORT):
        _out(f"Server is already listening on {HOST}:{PORT}.")
        return False

    # ----- NebulonDB reachability check -----
    if not SKIP_BACKEND_CHECK and not is_nebulondb_reachable():
        _out("")
        _out("ERROR ⛔  THE NEBULONDB SERVER IS NOT UP")
        _out("	Please make the NebulonDB server up and running first.")
        _out(f"	NebulonDB is expected at: {NEBULONDB_API_HOST}:{NEBULONDB_API_PORT}")
        _out("")
        _out("	How to start NebulonDB:")
        _out("		NEBULONDB_HOME=... python nebulondb.py start")
        _out("		(binds 0.0.0.0:6969; port in `nebulondb.cfg` `[server] port`)")
        _out("")
        _out("NebulonMind will NOT start until the NebulonDB server is up.")
        _out("")
        return False

    # ----- NEBULONMD_HOME check -----
    actual_home = os.environ.get("NEBULONMD_HOME")
    if not actual_home:
        _out("")
        _out("ERROR ⛔  NEBULONMD_HOME IS NOT SET")
        _out("")
        _out("NebulonMind will NOT start until NEBULONMD_HOME is set.")
        _out("")
        return False

    # ----- .env / backend credentials check -----
    if not ensure_backend_credentials():
        return False

    # ----- startup username (no hardcoded default user) -----
    startup_user = ensure_startup_user()
    if startup_user:
        _out(f"Startup username: {startup_user} (created on boot when missing).")
    else:
        _out(
            "No startup username configured — no default user will be created. "
            "Register one via POST /user/create_user or set NMD_BACKGROUND_USER."
        )

    _out(NEBULONMIND_BANNER.rstrip())
    _out(f"Starting {APP_NAME} server...")
    removed = _clear_pycache()
    if removed:
        _out(f"Cleared {removed} __pycache__ folder(s).")
    _out(SERVER_GETTING_READY_MESSAGE)
    _out(f"NebulonMind API will listen on {HOST}:{PORT}")

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_file = LOG_DIR / time.strftime("nebulonmind-%Y%m%d.log")

    cmd = [sys.executable, "-m", SERVER_MODULE]

    if foreground:
        # ---- Foreground mode: output to terminal, block until stopped ----
        stdout = None
        stderr = None
    else:
        # ---- Background mode: always persist uvicorn logs to a file ----
        stdout = open(log_file, "a")
        stderr = open(log_file, "a")

    kwargs = {
        "stdout": stdout,
        "stderr": stderr,
        "stdin": subprocess.DEVNULL,
        "cwd": NMD_HOME,
    }
    if platform.system() != "Windows":
        kwargs["start_new_session"] = True
    if platform.system() == "Windows" and not foreground:
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

    process = subprocess.Popen(cmd, **kwargs)
    PID_FILE.write_text(str(process.pid))
    _out(f"Server started with PID {process.pid}.")
    _out(f"API available at: http://{HOST}:{PORT}/api/NebulonMind/health")
    _out(f"Web console available at: http://{HOST}:{PORT}/api/NebulonMind/dashboard/")
    _out(f"Logs written to: {log_file}")

    if foreground:
        _out("Running in foreground. Press Ctrl+C to stop.")
        try:
            process.wait()
            _out("Server exited normally.")
        except KeyboardInterrupt:
            _out("\nShutting down server...")
            kill_process(process.pid)
            process.wait()
        finally:
            if PID_FILE.exists():
                PID_FILE.unlink(missing_ok=True)
    # else: background mode – we return immediately

    return True


def stop_server(force: bool = False) -> bool:
    if not PID_FILE.exists():
        _out("PID file not found – server is not managed by this script.")
        if not is_server_running(HOST, PORT):
            return False
        if force:
            pid = find_pid_on_port(PORT)
            if pid is None:
                _out(f"Could not find a process listening on {HOST}:{PORT}. Stop it manually.")
                return False
            _out(f"Force stopping manually-started server (PID {pid})...")
            kill_process_tree(pid)
            time.sleep(1)
            if not is_server_running(HOST, PORT):
                _out("Server stopped successfully.")
                return True
            else:
                _out(f"Failed to force stop server. Port {HOST}:{PORT} is still in use.")
            return False
        _out(
            f"Server appears to be running on {HOST}:{PORT} but was started "
            "manually. Use 'nebulonmind.py stop --force' to stop it."
        )
        return False

    try:
        pid = int(PID_FILE.read_text().strip())
    except (ValueError, FileNotFoundError):
        _out("PID file is corrupt. Removing it.")
        PID_FILE.unlink(missing_ok=True)
        return False

    if not is_pid_alive(pid):
        _out(f"Process with PID {pid} is not running. Cleaning up PID file.")
        PID_FILE.unlink(missing_ok=True)
        return True

    _out(f"Stopping {APP_NAME} (PID {pid})...")
    if force:
        kill_process_tree(pid)
    else:
        kill_process(pid)
    time.sleep(1)
    if not is_pid_alive(pid):
        _out("Server stopped successfully.")
        PID_FILE.unlink(missing_ok=True)
        return True
    else:
        _out(f"Failed to stop server. PID {pid} is still alive.")
    return False


def restart_server(foreground: bool = False, force: bool = False) -> bool:
    if is_server_running(HOST, PORT) or PID_FILE.exists():
        stop_server(force=force)
        time.sleep(2)
    return start_server(foreground)


__all__ = [
    "start_server",
    "stop_server",
    "restart_server",
    "issue_cli_token",
    "audit_users",
    "is_server_running",
    "is_nebulondb_reachable",
    "ensure_backend_credentials",
    "backend_credentials_present",
    "save_backend_credentials",
    "APP_NAME",
    "HOST",
    "PORT",
    "PID_FILE",
    "LOG_DIR",
    "ENV_FILE",
]
