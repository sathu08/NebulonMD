import os
import sys
import tempfile
import uuid
from configparser import ConfigParser
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import pytest  # noqa: E402

from nmd_host.api import NebulonDBClient, NebulonDBError  # noqa: E402
from nmd_host.core.config import (  # noqa: E402
    NebulonDBConfig,
    _SECRET_KEYS,
    _nmd_home,
)
from nmd_host.core.models import (  # noqa: E402
    Classification,
    Importance,
    Memory,
    MemoryContent,
    MemoryType,
)

# LLM/agent switches a developer's shell or the repo cfg might otherwise leak
# into a test that expects "no provider configured".
_ISOLATED_ENV_KEYS = (
    "NMD_LLM_PROVIDER",
    "NMD_LLM_MODEL",
    "NMD_LLM_BASE_URL",
    "NMD_LLM_TIMEOUT",
    "NMD_LLM_MAX_TOKENS",
    "NMD_LLM_MAX_RETRIES",
    "NMD_LLM_THINKING",
    "NMD_LLM_EXTRACTOR",
    "NMD_LLM_EXTRACTOR_LENIENT",
    "NMD_AGENT_MODEL",
    "NMD_AGENT_ROUTER",
    "NMD_AGENT_CONCISE_ANSWERS",
)

# A path that does not exist: the cfg loader treats it as "no cfg file".
_NO_CFG_PATH = str(Path(tempfile.gettempdir()) / "nmd-test-no-config.cfg")


@pytest.fixture(scope="session", autouse=True)
def _disable_repo_cfg():
    """Neutralise the developer's ``nebulonmd.cfg`` for the whole session.

    Session-scoped so it runs before session-scoped fixtures such as
    ``api_client`` (which call ``NebulonDBConfig.from_env()``). Also removes
    cfg-derived values that were already written to ``os.environ`` by
    import-time ``_load_cfg()`` calls (e.g. in ``nmd_host.cli.commands``).
    """
    removed: dict[str, str] = {}
    real_cfg = _nmd_home() / "nebulonmd.cfg"
    if real_cfg.exists():
        parser = ConfigParser()
        try:
            parser.read(real_cfg, encoding="utf-8")
        except Exception:
            parser = None
        if parser is not None:
            for section in parser.sections():
                for key in parser.options(section):
                    env_key = key.upper()
                    if env_key in _SECRET_KEYS:
                        continue
                    if env_key in os.environ:
                        removed[env_key] = os.environ.pop(env_key)

    previous = os.environ.get("NEBULONMD_CONFIG")
    os.environ["NEBULONMD_CONFIG"] = _NO_CFG_PATH
    yield
    if previous is None:
        os.environ.pop("NEBULONMD_CONFIG", None)
    else:
        os.environ["NEBULONMD_CONFIG"] = previous
    os.environ.update(removed)


@pytest.fixture(autouse=True)
def _isolate_runtime_config(monkeypatch):
    """Keep tests independent of the developer's shell environment.

    Clears LLM/agent switches and restores ``os.environ`` after the test so
    direct writes (live cfg apply, ``_load_cfg(override=True)``) do not leak
    into the next test.
    """
    before = dict(os.environ)
    for key in _ISOLATED_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    yield
    for key in set(os.environ) - set(before):
        os.environ.pop(key, None)
    for key, value in before.items():
        if os.environ.get(key) != value:
            os.environ[key] = value



@pytest.fixture(scope="session")
def api_config():
    config = NebulonDBConfig.from_env()
    assert config.username and config.password, (
        ".env must set NEBULONDB_USERNAME and NEBULONDB_PASSWORD"
    )
    return config


@pytest.fixture(scope="session")
def api_client(api_config):
    client = NebulonDBClient(api_config)
    try:
        client.verify()
    except NebulonDBError as exc:
        pytest.skip(f"NebulonDB API unavailable at {api_config.base_url}: {exc}")
    return client


@pytest.fixture
def unique_user():
    return "user_" + uuid.uuid4().hex[:12]


def make_memory(
    text: str,
    memory_type: MemoryType = MemoryType.SEMANTIC,
    user_id: str = "user_001",
    entities=None,
    relationships=None,
    **kwargs,
) -> Memory:
    return Memory(
        user_id=user_id,
        content=MemoryContent(text=text),
        classification=Classification(memory_type=memory_type),
        importance=Importance(**kwargs),
        entities=list(entities or []),
        relationships=list(relationships or []),
    )
