"""Command-line entry point for the NebulonMind service.

The classic server lifecycle commands are honoured
(``start|stop|restart``); with no arguments the command reports whether the
API is already running.
"""

from __future__ import annotations

import sys


def main() -> None:
    if len(sys.argv) < 2:
        from .commands import HOST, PORT, is_server_running

        if not is_server_running(HOST, PORT):
            print("NebulonMind server is not up. Start it first with:")
            print(f"    nebulonmind start   # API listens on {HOST}:{PORT}")
            sys.exit(1)
        return

    command = sys.argv[1].lower()

    if command in ("--help", "-h", "help"):
        from nmd_host.utils.constants import TUI_USAGE

        print(TUI_USAGE)
        sys.exit(0)

    from .commands import audit_users, issue_cli_token, restart_server, start_server, stop_server

    foreground = "--foreground" in sys.argv or "-f" in sys.argv
    force = "--force" in sys.argv or "-F" in sys.argv

    if command == "start":
        ok = start_server(foreground=foreground)
    elif command == "stop":
        ok = stop_server(force=force)
    elif command == "restart":
        ok = restart_server(foreground=foreground, force=force)
    elif command == "token":
        args = [a for a in sys.argv[2:] if not a.startswith("-")]
        username = args[0] if args else ""
        name = args[1] if len(args) > 1 else "cli"
        ok = issue_cli_token(username, name)
    elif command == "audit-users":
        ok = audit_users()
    else:
        print("Invalid command. Usage: nebulonmind {start|stop|restart|token <username> [name]|audit-users}")
        print("       [--foreground|-f] [--force|-F]")
        sys.exit(1)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
