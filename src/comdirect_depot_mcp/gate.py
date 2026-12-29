"""The only way out: every HTTP request passes through this transport.

comdirect has no read-only permission for the depot, and an approved session can place orders without another TAN.
So the read-only rule is enforced here: anything that is not on the list below is refused before it leaves the computer.
"""

import re

import httpx
from mcp.server.mcpserver.exceptions import ToolError

HOST = "api.comdirect.de"
_ID = r"[A-Za-z0-9_-]+"

LOGIN = [
    ("POST", r"/oauth/token"),
    ("DELETE", r"/oauth/revoke"),
    ("GET", r"/api/session/clients/user/v1/sessions"),
    ("POST", rf"/api/session/clients/user/v1/sessions/{_ID}/validate"),
    ("PATCH", rf"/api/session/clients/user/v1/sessions/{_ID}"),
]
DATA = [
    ("GET", r"/api/brokerage/clients/user/v3/depots"),
    ("GET", rf"/api/brokerage/v3/depots/{_ID}/positions"),
    ("GET", rf"/api/brokerage/v3/depots/{_ID}/transactions"),
    ("GET", rf"/api/banking/v1/accounts/{_ID}/transactions"),
    ("GET", r"/api/banking/clients/user/v2/accounts/balances"),
    ("GET", r"/api/messages/clients/user/v2/documents"),
    ("GET", rf"/api/messages/v2/documents/{_ID}"),
]


class DepotError(ToolError):
    """An error whose message is safe and useful to show to the model."""


def is_allowed(method: str, url: httpx.URL) -> bool:
    if (url.scheme, url.host, url.port) != ("https", HOST, None):
        return False
    path = url.raw_path.decode("ascii").partition("?")[0]
    return any(method == m and re.fullmatch(pattern, path) for m, pattern in LOGIN + DATA)


class Gate(httpx.BaseTransport):
    def __init__(self, inner: httpx.BaseTransport | None = None):
        self._inner = inner or httpx.HTTPTransport(trust_env=False)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if not is_allowed(request.method, request.url):
            raise DepotError(f"Blocked by the read-only rule: {request.method} {request.url.path}")
        return self._inner.handle_request(request)


def http_client(inner: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(
        transport=Gate(inner), base_url=f"https://{HOST}", timeout=30, trust_env=False, follow_redirects=False
    )
