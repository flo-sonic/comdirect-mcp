"""Read access to depot, account bookings and postbox."""

from datetime import date

import httpx

from .auth import Session, http_error
from .gate import DepotError

MAX_DOCUMENT_BYTES = 10 * 1024 * 1024


class Bank:
    def __init__(self, http: httpx.Client, session: Session):
        self._http = http
        self._session = session

    def depots(self) -> list[dict]:
        return self._rows("/api/brokerage/clients/user/v3/depots")

    def positions(self, depot_id: str) -> tuple[dict, list[dict]]:
        """Bank totals and positions. The bank sends instrument names only when asked."""
        report = self._get(f"/api/brokerage/v3/depots/{depot_id}/positions", {"with-attr": "instrument"}).json()
        rows = report.get("values") or []
        expected = (report.get("paging") or {}).get("matches")
        if expected is not None and expected != len(rows):
            raise DepotError(f"comdirect sent {len(rows)} of {expected} positions. Totals would be wrong; try again.")
        return report.get("aggregated") or {}, rows

    def depot_transactions(self, depot_id: str, since: date, until: date) -> list[dict]:
        # Without min-bookingDate the bank only returns the last 180 days.
        params = {"min-bookingDate": since.isoformat(), "max-bookingDate": until.isoformat()}
        rows = self._rows(f"/api/brokerage/v3/depots/{depot_id}/transactions", params)
        return [r for r in rows if (day := to_date(r.get("bookingDate"))) and since <= day <= until]

    def balances(self) -> list[dict]:
        """All accounts with their type and balance."""
        return self._get("/api/banking/clients/user/v2/accounts/balances").json().get("values") or []

    def account_bookings(self, account_id: str) -> list[dict]:
        """Booked account transactions; comdirect returns about the last 180 days."""
        return self._rows(f"/api/banking/v1/accounts/{account_id}/transactions", {"transactionState": "BOOKED"})

    def documents(self) -> list[dict]:
        return self._rows("/api/messages/clients/user/v2/documents")

    def document(self, document_id: str, mime_type: str) -> bytes:
        content = self._get(f"/api/messages/v2/documents/{document_id}", accept=mime_type).content
        if len(content) > MAX_DOCUMENT_BYTES:
            raise DepotError("The document is larger than 10 MB. Please open it on comdirect.de.")
        return content

    def _get(self, path: str, params: dict | None = None, accept: str = "application/json") -> httpx.Response:
        headers = {
            "Accept": accept,
            "Authorization": f"Bearer {self._session.access_token()}",
            "x-http-request-info": self._session.request_info(),
        }
        try:
            response = self._http.get(path, params=params, headers=headers)
        except httpx.HTTPError as error:
            raise DepotError(f"comdirect could not be reached ({type(error).__name__}).") from error
        if not response.is_success:
            raise http_error("Request", response)
        return response

    def _rows(self, path: str, params: dict | None = None) -> list[dict]:
        """All pages. Fails instead of returning an incomplete list."""
        rows: list[dict] = []
        previous: list[dict] = []
        while True:
            report = self._get(path, (params or {}) | {"paging-first": len(rows), "paging-count": 500}).json()
            page = report.get("values") or []
            matches = (report.get("paging") or {}).get("matches")
            if page and page == previous:
                raise DepotError("comdirect sent the same page twice, so the list would be incomplete. Try again.")
            rows += page
            if matches is not None and len(rows) >= matches:
                return rows
            if not page:
                if matches is None:
                    return rows
                raise DepotError(f"comdirect sent {len(rows)} of {matches} entries. Try again.")
            previous = page


def to_date(value: dict | str | None) -> date | None:
    """The spec describes dates as text, the Swagger file as {"date": ...}."""
    text = value.get("date") if isinstance(value, dict) else value
    return date.fromisoformat(text[:10]) if text else None
