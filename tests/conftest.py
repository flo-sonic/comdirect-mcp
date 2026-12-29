import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fake_bank import CREDENTIALS, FakeBank

from comdirect_depot_mcp.auth import Session
from comdirect_depot_mcp.bank import Bank
from comdirect_depot_mcp.gate import http_client


@pytest.fixture
def fake():
    return FakeBank()


@pytest.fixture
def state_file(tmp_path):
    return tmp_path / "state" / "login.json"


@pytest.fixture
def session(fake, state_file):
    return Session(http_client(fake), lambda: dict(CREDENTIALS), state_file)


@pytest.fixture
def bank(fake, session):
    session.start()
    session.confirm()
    return Bank(http_client(fake), session)
