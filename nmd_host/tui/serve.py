"""Compatibility shim: ``python -m nmd_host.tui.serve`` now runs the CLI.

The service entry point lives in :mod:`nmd_host.cli.serve`; this module keeps
the old command working without importing any UI code.
"""

from nmd_host.cli.serve import *  # noqa: F401,F403
from nmd_host.cli.serve import main


if __name__ == "__main__":
    main()
