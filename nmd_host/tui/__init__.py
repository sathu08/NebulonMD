"""Deprecated compatibility shim for the old ``nmd_host.tui`` package.

The interactive Textual UI has been removed. Headless process helpers,
lifecycle commands and the uvicorn launcher now live in :mod:`nmd_host.cli`;
this package re-exports them so old imports and commands keep working.
"""

from nmd_host.cli import *  # noqa: F401,F403
from nmd_host.cli import __all__  # noqa: F401
