import json
import subprocess
import sys

import pytest

from comdirect_depot_mcp import credentials


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS keychain")
def test_keychain_entry_trusts_no_program(tmp_path):
    keychain = tmp_path / "test.keychain-db"
    security = "/usr/bin/security"
    subprocess.run([security, "create-keychain", "-p", "test", keychain], check=True)
    try:
        credentials.store('{"password": "a b\\"c"}', f'"{keychain}"')
        dump = subprocess.run([security, "dump-keychain", "-a", keychain], capture_output=True, text=True).stdout
    finally:
        subprocess.run([security, "delete-keychain", keychain], check=True)
    assert f'"svce"<blob>="{credentials.SERVICE}"' in dump
    decrypt = dump[dump.index("decrypt") :]
    assert "applications (0):" in decrypt[: decrypt.index("entry ")]


def test_new_credentials_may_be_tried_but_keep_the_tan_limit(tmp_path, monkeypatch):
    state_file = tmp_path / "state.json"
    state_file.write_text('{"challenges": 2, "rejected": 1, "pin_rejected": true}')
    monkeypatch.setattr(credentials, "STATE_FILE", state_file)
    monkeypatch.setattr(credentials, "getpass", lambda _: "x")
    monkeypatch.setattr(credentials, "store", lambda _: None)
    credentials.configure()
    assert json.loads(state_file.read_text()) == {"challenges": 2, "rejected": 1, "pin_rejected": False}


def test_refuse_visible_input(monkeypatch):
    import warnings

    def insecure_prompt(_):
        warnings.warn("Cannot hide input", credentials.GetPassWarning)
        pytest.fail("The prompt would echo a secret.")

    monkeypatch.setattr(credentials, "getpass", insecure_prompt)
    with pytest.raises(SystemExit, match="interactive terminal"):
        credentials.configure()
