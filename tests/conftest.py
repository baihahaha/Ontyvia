import shutil
from pathlib import Path

import pytest

from ontyvia.workspace import Workspace

ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="session")
def templates(tmp_path_factory):
    out = {}
    for name in ("banking", "consumer"):
        state = tmp_path_factory.mktemp(name) / "state"
        ws = Workspace(ROOT / "examples" / name, state)
        ws.seed()
        ws.store.db.close()
        out[name] = state
    return out


def _open(templates, tmp_path, name):
    shutil.copytree(templates[name], tmp_path / name)
    return Workspace(ROOT / "examples" / name, tmp_path / name)


@pytest.fixture
def bank(templates, tmp_path):
    return _open(templates, tmp_path, "banking")


@pytest.fixture
def consumer(templates, tmp_path):
    return _open(templates, tmp_path, "consumer")
