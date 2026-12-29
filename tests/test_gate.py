"""Exercise the transport against known banking, brokerage, postbox and session routes."""

import re

import httpx
import pytest

from comdirect_depot_mcp.gate import DepotError, http_client

ALLOWED = {
    ("GET", "/brokerage/clients/user/v3/depots"),
    ("GET", "/brokerage/v3/depots/{depotId}/positions"),
    ("GET", "/brokerage/v3/depots/{depotId}/transactions"),
    ("GET", "/banking/v1/accounts/{accountId}/transactions"),
    ("GET", "/banking/clients/user/v2/accounts/balances"),
    ("GET", "/messages/clients/user/v2/documents"),
    ("GET", "/messages/v2/documents/{documentId}"),
    # Login only
    ("GET", "/session/clients/user/v1/sessions"),
    ("POST", "/session/clients/user/v1/sessions/{session}/validate"),
    ("PATCH", "/session/clients/user/v1/sessions/{session}"),
}


# Keep examples of real disallowed routes here so this suite also runs offline.
BLOCKED = {
    ("GET", "/banking/v2/accounts/{accountId}/balances"),
    ("GET", "/brokerage/depots/{depotId}/v3/orders"),
    ("GET", "/brokerage/v1/instruments/{instrumentId}"),
    ("GET", "/brokerage/v3/depots/{depotId}/positions/{positionId}"),
    ("GET", "/brokerage/v3/orders/dimensions"),
    ("GET", "/brokerage/v3/orders/{orderId}"),
    ("PATCH", "/brokerage/v3/orders/{orderId}"),
    ("DELETE", "/brokerage/v3/orders/{orderId}"),
    ("POST", "/brokerage/v3/orders"),
    ("POST", "/brokerage/v3/quotes"),
    ("POST", "/brokerage/v3/quoteticket"),
    ("PATCH", "/brokerage/v3/quoteticket/{ticketId}"),
    ("GET", "/messages/v2/documents/{documentId}/predocument"),
    ("GET", "/reports/participants/user/v1/allbalances"),
    *{
        ("POST", f"/brokerage/v3/orders{order}/{action}")
        for order in ("", "/{orderId}")
        for action in ("costindicationexante", "prevalidation", "validation")
    },
}


class Recorder(httpx.BaseTransport):
    def __init__(self):
        self.sent = 0

    def handle_request(self, request):
        self.sent += 1
        return httpx.Response(200, json={})


def is_sent(method, url):
    network = Recorder()
    try:
        http_client(network).request(method, url)
    except DepotError:
        assert network.sent == 0
        return False
    return network.sent == 1


@pytest.mark.parametrize(("method", "path"), sorted(ALLOWED | BLOCKED))
def test_only_listed_operations_leave_the_computer(method, path):
    url = "https://api.comdirect.de/api" + re.sub(r"\{\w+\}", "ABC123", path)
    assert is_sent(method, url) == ((method, path) in ALLOWED)


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "get"])
@pytest.mark.parametrize("path", [path for method, path in ALLOWED if "/session" not in path])
def test_data_paths_accept_get_only(method, path):
    sent = is_sent(method, "https://api.comdirect.de/api" + re.sub(r"\{\w+\}", "ABC123", path))
    assert sent == (method == "get")  # httpx turns "get" into GET


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/api/messages/clients/user/v2/documents",
        "http://api.comdirect.de/api/messages/clients/user/v2/documents",
        "https://api.comdirect.de:8443/api/messages/clients/user/v2/documents",
        "https://api.comdirect.de.evil.com/api/messages/clients/user/v2/documents",
        "https://api.comdirect.de@evil.com/api/messages/clients/user/v2/documents",
        "https://api.comdirect.de/api/messages/v2/documents/../../../brokerage/v3/orders/1",
        "https://api.comdirect.de/api/messages/v2/documents/..%2F..%2Fbrokerage",
        "https://api.comdirect.de/api/messages/v2/documents/1/predocument",
        "https://api.comdirect.de/api/brokerage/v3/depots/D1/positions\n",
    ],
)
def test_other_hosts_and_disguised_paths_are_blocked(url):
    try:
        assert not is_sent("GET", url)
    except httpx.InvalidURL:
        pass


def test_redirects_are_not_followed():
    class Redirect(httpx.BaseTransport):
        def handle_request(self, request):
            return httpx.Response(302, headers={"Location": "https://example.com/"})

    response = http_client(Redirect()).get("/api/messages/clients/user/v2/documents")
    assert response.status_code == 302


def test_certificates_cannot_be_replaced_through_the_environment(monkeypatch):
    monkeypatch.setenv("SSL_CERT_FILE", "/does/not/exist.pem")
    http_client()  # would fail if it read the variable
