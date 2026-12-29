"""Credentials live in the operating system's keychain, as one entry."""

import json
import subprocess
import sys
import warnings
from getpass import GetPassWarning, getpass
from pathlib import Path

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from .gate import DepotError

SERVICE = "comdirect-depot-mcp"
ACCOUNT = "credentials"
STATE_FILE = Path.home() / f".{SERVICE}" / "login-state.json"
FIELDS = {
    "client_id": "Client ID (Verwaltung > Entwicklerzugang)",
    "client_secret": "Client Secret",
    "username": "Zugangsnummer",
    "password": "PIN",
}


def load_credentials() -> dict[str, str]:
    try:
        stored = keyring.get_password(SERVICE, ACCOUNT)
    except KeyringError as error:
        raise DepotError("The keychain did not release the credentials. Was access denied?") from error
    if not stored:
        raise DepotError("No credentials stored. The user must run `comdirect-depot-mcp configure` in a terminal.")
    return json.loads(stored)


def configure() -> None:
    print("The input stays hidden and is stored only in your keychain.")
    with warnings.catch_warnings():
        # getpass can fall back to echoing secrets if there is no controlling terminal.
        warnings.simplefilter("error", GetPassWarning)
        try:
            values = {name: getpass(f"{label}: ").strip() for name, label in FIELDS.items()}
        except (GetPassWarning, EOFError):
            sys.exit("Nothing stored. Run configure in an interactive terminal with hidden input.")
    if not all(values.values()):
        sys.exit("Nothing stored: all four values are needed.")
    store(json.dumps(values))
    if STATE_FILE.exists():  # the new PIN may be tried, but unconfirmed TAN requests still count
        STATE_FILE.write_text(json.dumps(json.loads(STATE_FILE.read_text()) | {"pin_rejected": False}))
    print("Stored.")
    if sys.platform == "darwin":
        print("macOS will ask for your Mac password at each login. Choose 'Allow', not 'Always Allow'.")


def store(secret: str, keychain: str = "") -> None:
    if sys.platform != "darwin":
        keyring.set_password(SERVICE, ACCOUNT, secret)
        return
    # -T "" trusts no program, so macOS asks before every access. The keyring library would trust this Python, and
    # with it every other script it runs. The command goes through stdin, because arguments are visible to others.
    command = f'add-generic-password -U -s {SERVICE} -a {ACCOUNT} -T "" -X {secret.encode().hex()} {keychain}\n'
    result = subprocess.run(["/usr/bin/security", "-i"], input=command, text=True, capture_output=True)
    if result.returncode or result.stderr:
        sys.exit("The keychain did not accept the entry.")


def delete() -> None:
    try:
        keyring.delete_password(SERVICE, ACCOUNT)
    except PasswordDeleteError:
        sys.exit("No credentials stored.")
    print("Deleted.")
