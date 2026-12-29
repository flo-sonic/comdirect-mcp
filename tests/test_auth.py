import json

import pytest
from fake_bank import CREDENTIALS

from comdirect_depot_mcp import auth
from comdirect_depot_mcp.auth import Session
from comdirect_depot_mcp.gate import DepotError, http_client


def new_session(fake, state_file):
    """Like a restart of the server."""
    return Session(http_client(fake), lambda: dict(CREDENTIALS), state_file)


def pushes(fake):
    return sum(path.endswith("/validate") for _, path in fake.requests)


def test_login(fake, session, state_file):
    session.start()
    assert not session.active
    with pytest.raises(DepotError, match="Not logged in"):
        session.access_token()
    session.confirm()
    assert session.active and session.access_token() == "token1"
    assert json.loads(state_file.read_text()) == {"challenges": 0, "rejected": 0}


def test_confirm_needs_a_started_login(session):
    with pytest.raises(DepotError, match="Call `login` first"):
        session.confirm()


def test_stops_after_two_unapproved_confirmations_even_after_restart(fake, state_file):
    fake.approved = False
    for _ in range(2):
        session = new_session(fake, state_file)
        session.start()
        with pytest.raises(DepotError, match="not approved"):
            session.confirm()
        with pytest.raises(DepotError, match="Call `login` first"):
            session.confirm()
    with pytest.raises(DepotError, match="reset-login-limit"):
        new_session(fake, state_file).start()
    assert pushes(fake) == 2


def test_stops_after_three_pushes_that_nobody_confirmed(fake, state_file):
    for _ in range(3):
        new_session(fake, state_file).start()
    with pytest.raises(DepotError, match="reset-login-limit"):
        new_session(fake, state_file).start()
    assert pushes(fake) == 3


def test_a_confirmed_login_resets_the_limit(fake, state_file):
    for _ in range(2):
        new_session(fake, state_file).start()
    session = new_session(fake, state_file)
    session.start()
    session.confirm()
    new_session(fake, state_file).start()


def test_a_wrong_pin_is_sent_only_once_and_leaks_nothing(fake, session):
    fake.pin = "000000"
    with pytest.raises(DepotError, match="invalid_grant") as error:
        session.start()
    assert "12345678" not in str(error.value)
    with pytest.raises(DepotError, match="Do not retry"):
        session.start()
    assert len(fake.requests) == 1


def test_a_wrong_pin_is_not_sent_again_after_a_restart(fake, state_file):
    fake.pin = "000000"
    for _ in range(3):
        with pytest.raises(DepotError, match="invalid_grant|Do not retry"):
            new_session(fake, state_file).start()
    assert len(fake.requests) == 1


def test_only_push_is_accepted(fake, session):
    fake.offered_tan = "M_TAN"
    with pytest.raises(DepotError, match="photoTAN push"):
        session.start()


def test_token_is_refreshed_before_it_expires(session, monkeypatch):
    session.start()
    session.confirm()
    now = auth.time.time()
    monkeypatch.setattr(auth.time, "time", lambda: now + 500)
    assert session.access_token() == "token1"
    monkeypatch.setattr(auth.time, "time", lambda: now + 545)
    assert session.access_token() == "token2"


def test_expired_session_asks_for_a_new_login(fake, session, monkeypatch):
    session.start()
    session.confirm()
    fake.refresh_works = False
    now = auth.time.time()
    monkeypatch.setattr(auth.time, "time", lambda: now + 3600)
    with pytest.raises(DepotError, match="expired"):
        session.access_token()
    assert not session.active


def test_logout_revokes_the_token(fake, session):
    session.start()
    session.confirm()
    session.logout()
    assert fake.revoked == ["token1"] and not session.active
    session.logout()
    assert fake.revoked == ["token1"]


def test_pin_is_not_kept_after_login(session):
    session.start()
    session.confirm()
    assert CREDENTIALS["password"] not in repr(vars(session))


def test_duplicate_login_while_waiting_does_not_send_another_push(fake, session):
    session.start()
    session.start()
    assert pushes(fake) == 1
    session.confirm()
    assert session.active
