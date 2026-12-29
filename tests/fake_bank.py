"""A simulated comdirect: login steps, tokens and data in the format of the Swagger file."""

import json
from datetime import date, timedelta

import httpx

CREDENTIALS = {"client_id": "User_1", "client_secret": "s", "username": "12345678", "password": "654321"}
TODAY = date.today()


def eur(value, unit="EUR"):
    return {"value": str(value), "unit": unit}


SAP = {"name": "SAP SE", "isin": "DE0007164600", "wkn": "716460", "staticData": {"instrumentType": "SHARE"}}
ETF = {"name": "FTSE All-World", "isin": "IE00BK5BQT80", "wkn": "A2PKXG", "staticData": {"instrumentType": "ETF"}}


def position(instrument, quantity, value, cost, previous):
    row = {
        "positionId": "P1",
        "wkn": instrument["wkn"],
        "quantity": eur(quantity, "XXX"),
        "currentValue": eur(value),
        "prevDayValue": eur(previous),
        "instrument": instrument,
    }
    return row | ({"purchaseValue": eur(cost)} if cost is not None else {})


def trade(instrument, day, value, kind="BUY"):
    return {
        "transactionId": f"{instrument['isin']}-{day}-{value}",
        "bookingStatus": "BOOKED",
        "bookingDate": {"date": day.isoformat()},
        "quantity": eur(1, "XXX"),
        "executionPrice": eur(value),
        "transactionValue": eur(value),
        "transactionType": kind,
        "instrument": instrument,
    }


def booking(day, value, key="SAVING_PLAN", text="Sparplan"):
    return {
        "reference": f"R{day}{value}",
        "bookingStatus": "BOOKED",
        "bookingDate": {"date": day.isoformat()},
        "amount": eur(value),
        "transactionType": {"key": key, "text": text},
        "remittanceInfo": "01Wertpapierkauf",
    }


def account(id_, kind, balance, unit="EUR", in_eur=None):
    return {
        "accountId": id_,
        "account": {"accountId": id_, "accountType": {"key": kind, "text": kind}, "iban": "DE02120300000000202051"},
        "balance": eur(balance, unit),
        "balanceEUR": eur(in_eur or balance),
        "availableCashAmount": eur(balance, unit),
    }


def document(id_, name, day, mime="application/pdf", advertisement=False, read=True):
    return {
        "documentId": id_,
        "name": name,
        "dateCreation": day,
        "mimeType": mime,
        "advertisement": advertisement,
        "documentMetaData": {"alreadyRead": read},
    }


class FakeBank(httpx.BaseTransport):
    def __init__(self):
        self.approved = True
        self.offered_tan = "P_TAN_PUSH"
        self.pin = CREDENTIALS["password"]
        self.page_size = 500
        self.requests: list[tuple[str, str]] = []
        self.revoked: list[str] = []
        self.valid_token: str | None = None
        self.refresh_works = True
        self.serial = 0
        self.depots = [{"depotId": "D1", "depotDisplayId": "999888777", "settlementAccountIds": ["A1"]}]
        self.positions = [
            position(ETF, 10, "1711.40", "1500.00", "1700.00"),
            position(SAP, 5, "955.20", "1000.00", "960.00"),
        ]
        self.trades: list[dict] = []
        self.bookings: list[dict] = []
        self.accounts = [account("A1", "Girokonto", "500.00")]
        self.documents: list[dict] = []
        self.files: dict[str, bytes] = {}

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        path, query = request.url.path, dict(request.url.params)
        self.requests.append((request.method, path))
        if path == "/oauth/token":
            return self._token(dict(httpx.QueryParams(request.read().decode())))
        token = request.headers["Authorization"].removeprefix("Bearer ")
        info = json.loads(request.headers["x-http-request-info"])["clientRequestId"]
        assert info["sessionId"] and len(info["requestId"]) == 9 and info["requestId"].isdigit()
        if path == "/oauth/revoke":
            self.revoked.append(token)
            self.valid_token = None
            return httpx.Response(204)
        if "/session/" in path:
            assert token == "primary"
            return self._session(request)
        if token != self.valid_token:
            return httpx.Response(401, json={"error": "invalid_token"})
        return self._data(path, query)

    def _token(self, form):
        assert form["client_id"] == "User_1" and form["client_secret"] == "s"
        grant = form["grant_type"]
        if grant == "password":
            if form["password"] != self.pin:
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Kunde 12345678"})
            return httpx.Response(200, json={"access_token": "primary", "refresh_token": "x", "expires_in": 599})
        if grant == "refresh_token" and not self.refresh_works:
            return httpx.Response(400, json={"error": "invalid_grant"})
        assert grant == "refresh_token" or form["token"] == "primary"
        self.serial += 1
        self.valid_token = f"token{self.serial}"
        body = {"access_token": self.valid_token, "refresh_token": f"r{self.serial}", "expires_in": 599}
        return httpx.Response(200, json=body)

    def _session(self, request):
        if request.method == "GET":
            return httpx.Response(200, json=[{"identifier": "S1", "sessionTanActive": False, "activated2FA": False}])
        info = json.loads(request.headers["x-once-authentication-info"])
        if request.method == "POST":
            assert info == {"typ": "P_TAN_PUSH"}
            challenge = {"id": "C1", "typ": self.offered_tan, "availableTypes": [self.offered_tan]}
            return httpx.Response(201, json={}, headers={"x-once-authentication-info": json.dumps(challenge)})
        assert info == {"id": "C1"} and "x-once-authentication" not in request.headers
        return httpx.Response(200 if self.approved else 400, json={})

    def _data(self, path, query):
        if path.endswith("/depots"):
            return self._list(self.depots, query)
        if path.endswith("/positions"):
            total = sum(float(p["currentValue"]["value"]) for p in self.positions)
            body = {"paging": {"matches": len(self.positions)}, "values": self.positions}
            return httpx.Response(200, json=body | {"aggregated": {"currentValue": eur(round(total, 2))}})
        if "/depots/" in path:
            since = query.get("min-bookingDate", (TODAY - timedelta(days=180)).isoformat())
            return self._list([t for t in self.trades if t["bookingDate"]["date"] >= since], query)
        if path.endswith("/accounts/balances"):
            return self._list(self.accounts, query)
        if "/accounts/" in path:
            return self._list(self.bookings, query)
        if path.endswith("/documents"):
            return self._list(self.documents, query)
        return httpx.Response(200, content=self.files[path.rsplit("/", 1)[1]])

    def _list(self, rows, query):
        first = int(query.get("paging-first", 0))
        body = {"paging": {"index": first, "matches": len(rows)}, "values": rows[first : first + self.page_size]}
        return httpx.Response(200, json=body)
