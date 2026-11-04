"""Compatibility shim for the old ``nmd_host.tui.main`` module."""

from nmd_host.cli.main import main


if __name__ == "__main__":
    main()
