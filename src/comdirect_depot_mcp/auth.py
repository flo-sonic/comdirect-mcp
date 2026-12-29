"""comdirect login with photoTAN push (REST API spec, chapters 2 and 3.1)."""

import json
import re
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import httpx

from .gate import DepotError

SESSIONS = "/api/session/clients/user/v1/sessions"

# comdirect locks online banking after 5 TAN requests without a confirmed TAN, and after 3 wrong TANs.
# It is not documented whether confirming an unapproved push counts as a wrong TAN, so both are limited.
MAX_CHALLENGES = 3
MAX_REJECTED = 2


class Session:
    def __init__(self, http: httpx.Client, load_credentials: Callable[[], dict[str, str]], state_file: Path):
        self._http = http
        self._load_credentials = load_credentials
        self._state_file = state_file
        self._lock = threading.RLock()
        self._clear()

    def _clear(self) -> None:
        self._client: dict[str, str] = {}
        self._pending: tuple[str, str, str] | None = None  # primary token, session id, challenge id
        self._access: str | None = None
        self._refresh: str | None = None
        self._expires_at = 0.0
        self._session_id = uuid.uuid4().hex

    @property
    def active(self) -> bool:
        return self._access is not None

    def start(self) -> None:
        """Triggers the push notification. `confirm` completes the login once the user has approved it."""
        with self._lock:
            if self.active or self._pending is not None:
                return  # A duplicate tool call must never send a second push.
            state = self._read_state()
            if state["challenges"] >= MAX_CHALLENGES or state["rejected"] >= MAX_REJECTED:
                raise DepotError(
                    "Login stopped to protect the account: too many logins were not confirmed, and comdirect locks "
                    "online banking if this continues. The user must log in once on comdirect.de with a TAN and then "
                    "run `comdirect-depot-mcp reset-login-limit` in a terminal."
                )
            # Kept on disk: every new chat starts a new server, and repeated wrong PINs can lock the account.
            if state.get("pin_rejected"):
                raise DepotError(
                    "comdirect rejected the stored credentials. Do not retry. The user must run "
                    "`comdirect-depot-mcp configure` in a terminal."
                )
            self._clear()
            credentials = self._load_credentials()
            self._client = {k: credentials[k] for k in ("client_id", "client_secret")}
            try:
                primary = self._token(
                    grant_type="password", username=credentials["username"], password=credentials["password"]
                )["access_token"]
            except DepotError as error:
                if "invalid_" in str(error):
                    self._write_state(state | {"pin_rejected": True})
                raise
            session = self._call("Session request", "GET", SESSIONS, primary).json()[0]["identifier"]
            self._session_id = session

            self._write_state(state | {"challenges": state["challenges"] + 1})
            response = self._call(
                "photoTAN request",
                "POST",
                f"{SESSIONS}/{session}/validate",
                primary,
                json=_activation(session),
                headers={"x-once-authentication-info": json.dumps({"typ": "P_TAN_PUSH"})},
            )
            challenge = json.loads(response.headers["x-once-authentication-info"])
            if challenge.get("typ") != "P_TAN_PUSH":
                raise DepotError(
                    "comdirect did not offer photoTAN push. The user must activate it in the photoTAN app and set it "
                    "as the preferred TAN method on comdirect.de."
                )
            self._pending = (primary, session, challenge["id"])

    def confirm(self) -> None:
        with self._lock:
            if self._pending is None:
                raise DepotError("No login is waiting for approval. Call `login` first.")
            primary, session, challenge_id = self._pending
            self._pending = None
            try:
                self._call(
                    "photoTAN confirmation",
                    "PATCH",
                    f"{SESSIONS}/{session}",
                    primary,
                    json=_activation(session),
                    headers={"x-once-authentication-info": json.dumps({"id": challenge_id})},
                )
            except DepotError as error:
                state = self._read_state()
                self._write_state(state | {"rejected": state["rejected"] + 1})
                raise DepotError(
                    f"{error} The push was probably not approved in the photoTAN app. Ask the user before "
                    "calling `login` again."
                ) from error
            self._write_state({"challenges": 0, "rejected": 0})
            self._store(self._token(grant_type="cd_secondary", token=primary))

    def access_token(self) -> str:
        with self._lock:
            if self._access is None:
                raise DepotError("Not logged in. Call `login` first.")
            if time.time() >= self._expires_at - 60:
                try:
                    self._store(self._token(grant_type="refresh_token", refresh_token=self._refresh or ""))
                except DepotError as error:
                    self._clear()
                    raise DepotError("The comdirect session has expired. Call `login` again.") from error
            return self._access

    def request_info(self) -> str:
        request_id = f"{time.strftime('%H%M%S')}{time.time_ns() // 1_000_000 % 1000:03d}"
        return json.dumps({"clientRequestId": {"sessionId": self._session_id, "requestId": request_id}})

    def logout(self) -> None:
        with self._lock:
            token = self._access
            self._clear()
            if token:
                self._call("Logout", "DELETE", "/oauth/revoke", token)

    def _store(self, tokens: dict) -> None:
        self._access = tokens["access_token"]
        self._refresh = tokens["refresh_token"]
        self._expires_at = time.time() + float(tokens["expires_in"])

    def _token(self, **grant: str) -> dict:
        try:
            response = self._http.post(
                "/oauth/token", data=self._client | grant, headers={"Accept": "application/json"}
            )
        except httpx.HTTPError as error:
            raise DepotError(f"comdirect could not be reached ({type(error).__name__}).") from error
        if response.status_code != 200:
            raise http_error("Login" if "refresh_token" not in grant else "Token refresh", response)
        return response.json()

    def _call(self, step: str, method: str, path: str, token: str, headers: dict | None = None, **kwargs):
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
            "x-http-request-info": self.request_info(),
        } | (headers or {})
        try:
            response = self._http.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as error:
            raise DepotError(f"comdirect could not be reached ({type(error).__name__}).") from error
        if not response.is_success:
            raise http_error(step, response)
        return response

    def _read_state(self) -> dict[str, int]:
        if not self._state_file.exists():
            return {"challenges": 0, "rejected": 0}
        return json.loads(self._state_file.read_text())

    def _write_state(self, state: dict[str, int]) -> None:
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        self._state_file.write_text(json.dumps(state))


def _activation(session: str) -> dict:
    return {"identifier": session, "sessionTanActive": True, "activated2FA": True}


def http_error(step: str, response: httpx.Response) -> DepotError:
    """Status and error code only: response bodies can contain personal data."""
    try:
        body = response.json()
        code = str(body.get("error") or body.get("code") or "")
    except (ValueError, AttributeError):
        code = ""
    suffix = f", {code}" if re.fullmatch(r"[\w.-]{1,60}", code) else ""
    return DepotError(f"{step} failed (HTTP {response.status_code}{suffix}).")
