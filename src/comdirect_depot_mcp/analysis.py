"""All arithmetic and matching, so the model never has to calculate. Pure functions on the bank's JSON."""

import re
from datetime import date
from decimal import Decimal
from html.parser import HTMLParser
from io import BytesIO

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from .bank import to_date
from .gate import DepotError

CENT = Decimal("0.01")


def amount(value: dict | None) -> Decimal | None:
    return Decimal(value["value"]) if value and value.get("value") not in (None, "") else None


def _money(value: Decimal | None) -> str | None:
    return None if value is None else str(value.quantize(CENT))


def _percent(part: Decimal, whole: Decimal) -> str | None:
    return str((part / whole * 100).quantize(CENT)) if whole else None


def _security(row: dict) -> dict:
    instrument = row.get("instrument") or {}
    return {
        "name": instrument.get("name") or instrument.get("shortName"),
        "isin": instrument.get("isin"),
        "wkn": instrument.get("wkn") or row.get("wkn"),
        "type": (instrument.get("staticData") or {}).get("instrumentType"),
    }


def _single_currency(values: list[dict | None]) -> str:
    units = {v["unit"] for v in values if v and v.get("value") not in (None, "")}
    if len(units) > 1:
        raise DepotError(f"Amounts in several currencies ({', '.join(sorted(units))}) cannot be added up.")
    return units.pop() if units else "EUR"


# --- Portfolio ---


def portfolio(bank_totals: dict, rows: list[dict]) -> dict:
    currency = _single_currency([r.get(k) for r in rows for k in ("currentValue", "purchaseValue")])
    values = [amount(r.get("currentValue")) for r in rows]
    total = sum((v for v in values if v is not None), Decimal(0))
    gain_total = cost_total = Decimal(0)
    positions, notes = [], []

    for row, value in sorted(zip(rows, values, strict=True), key=lambda x: x[1] or Decimal(0), reverse=True):
        cost, previous = amount(row.get("purchaseValue")), amount(row.get("prevDayValue"))
        position = _security(row) | {
            "quantity": (row.get("quantity") or {}).get("value"),
            "value": _money(value),
            "weight_percent": _percent(value, total) if value is not None else None,
        }
        if value is not None and cost:
            gain_total += value - cost
            cost_total += cost
            position |= {
                "purchase_value": _money(cost),
                "gain": _money(value - cost),
                "gain_percent": _percent(value - cost, cost),
            }
        else:
            notes.append(f"{position['name']}: value or purchase value missing, not part of the total gain.")
        if value is not None and previous is not None:
            position["change_since_previous_day"] = _money(value - previous)
        positions.append({k: v for k, v in position.items() if v is not None})

    bank_total = amount(bank_totals.get("currentValue"))
    if bank_total is not None and abs(bank_total - total) > CENT * max(len(rows), 1):
        notes.append(f"The bank reports a total of {_money(bank_total)}, which differs from the sum of the positions.")
    return {
        "currency": currency,
        "total_value": _money(total),
        "total_gain": _money(gain_total),
        "total_gain_percent": _percent(gain_total, cost_total),
        "positions": positions,
        "notes": notes,
    }


def combined(rows: list[dict]) -> dict:
    """Totals over the positions of all depots, also split by security type."""
    result = portfolio({}, rows)
    by_type: dict[str, Decimal] = {}
    for row in rows:
        if (value := amount(row.get("currentValue"))) is not None:
            kind = _security(row)["type"] or "NOT_AVAILABLE"
            by_type[kind] = by_type.get(kind, Decimal(0)) + value
    total = sum(by_type.values(), Decimal(0))
    return {k: result[k] for k in ("currency", "total_value", "total_gain", "total_gain_percent")} | {
        "by_type": {
            kind: {"value": _money(value), "weight_percent": _percent(value, total)}
            for kind, value in sorted(by_type.items(), key=lambda x: -x[1])
        }
    }


def allocation(rows: list[dict], shares: dict[str, dict[str, float]]) -> dict:
    """Weighs the split of each security (e.g. sectors in percent) with the value held."""
    currency = _single_currency([r.get("currentValue") for r in rows])
    shares = {isin.strip().upper(): split for isin, split in shares.items()}
    total, groups, missing = Decimal(0), {}, {}
    for row in rows:
        value, security = amount(row.get("currentValue")), _security(row)
        if value is None:
            continue
        total += value
        split = shares.get(security["isin"]) or {}
        parts = {label: Decimal(str(percent)) for label, percent in split.items()}
        # Funds often add up to a little over 100 because of rounding.
        if any(p < 0 for p in parts.values()) or sum(parts.values()) > 101:
            raise DepotError(f"The percentages for {security['isin']} must be between 0 and 100 and add up to 100.")
        for label, percent in parts.items():
            # Yahoo writes "Financial Services" for companies and "financial_services" for funds.
            name = re.sub(r"[_\s-]", "", label).casefold()
            entry = groups.setdefault(name, {"label": label, "value": Decimal(0)})
            entry["value"] += value * percent / 100
        if not parts:
            missing[security["isin"] or security["wkn"]] = security["name"]
    assigned = sum((g["value"] for g in groups.values()), Decimal(0))
    return {
        "currency": currency,
        "total_value": _money(total),
        "groups": [
            {"label": g["label"], "value": _money(g["value"]), "weight_percent": _percent(g["value"], total)}
            for g in sorted(groups.values(), key=lambda g: -g["value"])
        ],
        "not_assigned": {
            "value": _money(max(total - assigned, Decimal(0))),
            "weight_percent": _percent(max(total - assigned, Decimal(0)), total),
            "securities_without_data": [{"isin": i, "name": n} for i, n in missing.items()],
        },
    }


# --- Account ---


def balances(rows: list[dict]) -> dict:
    accounts, total = [], Decimal(0)
    for row in rows:
        kind = (row.get("account") or {}).get("accountType") or {}
        balance = row.get("balance") or {}
        in_eur = amount(row.get("balanceEUR"))
        total += in_eur or 0
        entry = {
            "account": kind.get("text") or kind.get("key"),
            "balance": _money(amount(balance)),
            "currency": balance.get("unit"),
            "balance_eur": _money(in_eur),
            "available": _money(amount(row.get("availableCashAmount"))),
        }
        accounts.append({k: v for k, v in entry.items() if v is not None})
    return {"total_balance_eur": _money(total), "accounts": accounts}


def account_bookings(rows: list[tuple[str | None, dict]], since: date, until: date, search: str | None) -> dict:
    """Takes (account name, booking). No IBANs leave this function."""
    entries = []
    for account, row in rows:
        day, value = to_date(row.get("bookingDate")), amount(row.get("amount"))
        if not day or value is None or not since <= day <= until:
            continue
        other = next((row[k] for k in ("remitter", "creditor", "deptor") if row.get(k)), {})
        kind = row.get("transactionType") or {}
        entry = {
            "date": day.isoformat(),
            "account": account,
            "type": kind.get("text") or kind.get("key"),
            "amount": _money(value),
            "currency": row["amount"].get("unit"),
            "other_party": hide_ibans(other.get("holderName") or ""),
            "purpose": hide_ibans(_unnumbered(row.get("remittanceInfo") or "")),
        }
        if search is None or search.casefold() in " ".join(filter(None, entry.values())).casefold():
            entries.append({k: v for k, v in entry.items() if v})
    entries.sort(key=lambda e: e["date"], reverse=True)
    return {"totals": _in_and_out(entries), "bookings": entries}


def dividends(rows: list[tuple[str | None, dict]], since: date, until: date) -> dict:
    """Incoming bookings that name a dividend or distribution."""
    bookings = account_bookings(rows, since, until, None)["bookings"]
    found = [e for e in bookings if _DIVIDEND.search(f"{e.get('type')} {e.get('purpose')}")]
    return {"totals": _in_and_out(found), "payments": found}


_DIVIDEND = re.compile(r"dividend|ertragsgutschrift|ertr(ä|ae)gnisgutschrift|aussch(ü|ue)ttung|kupon", re.I)
_IBAN = re.compile(r"DE\d{2}(?:\s*\d){18}|\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")


def hide_ibans(text: str) -> str:
    return _IBAN.sub("[IBAN hidden]", text)


def _unnumbered(text: str) -> str:
    """Booked purposes come as lines of 35 characters, each with its number in front: "01...02..."."""
    lines = [text[i : i + 37] for i in range(0, len(text), 37)]
    if all(line.startswith(f"{n:02}") for n, line in enumerate(lines, 1)):
        return "".join(line[2:] for line in lines).strip()
    return text.strip()


def _in_and_out(entries: list[dict]) -> dict:
    """Sums per currency."""
    totals: dict[str, list[Decimal]] = {}
    for entry in entries:
        value = Decimal(entry["amount"])
        sums = totals.setdefault(entry.get("currency") or "EUR", [Decimal(0), Decimal(0)])
        sums[value < 0] += value
    return {c: {"in": _money(i), "out": _money(o), "net": _money(i + o)} for c, (i, o) in totals.items()}


# --- Depot transactions and savings plans ---


def transactions(rows: list[dict]) -> list[dict]:
    result = []
    for row in sorted(rows, key=lambda r: to_date(r["bookingDate"]), reverse=True):
        value = amount(row.get("transactionValue"))
        entry = _security(row) | {
            "date": to_date(row["bookingDate"]).isoformat(),
            "action": _key(row.get("transactionType")),
            "quantity": (row.get("quantity") or {}).get("value"),
            "price": (row.get("executionPrice") or {}).get("value"),
            "value": _money(abs(value)) if value is not None else None,
            "currency": (row.get("transactionValue") or {}).get("unit"),
        }
        result.append({k: v for k, v in entry.items() if v is not None})
    return result


def transaction_totals(entries: list[dict]) -> list[dict]:
    """Count and sum per action and currency."""
    totals: dict[tuple, list] = {}
    for entry in entries:
        key = (entry.get("action"), entry.get("currency"))
        count_and_sum = totals.setdefault(key, [0, Decimal(0)])
        count_and_sum[0] += 1
        count_and_sum[1] += Decimal(entry.get("value") or 0)
    return [{"action": a, "currency": c, "count": n, "value": _money(v)} for (a, c), (n, v) in totals.items()]


def savings_plan(depot_rows: list[dict], bookings: list[dict]) -> dict:
    """Splits purchases into savings plan and other purchases.

    The depot only knows "BUY". The account booking of the same purchase carries the label "Sparplan", but the bank
    keeps bookings for about 180 days. Older purchases are recognised by their monthly rhythm and amount.
    """
    buys = [r for r in depot_rows if _key(r.get("transactionType")) == "BUY" and amount(r.get("transactionValue"))]
    currency = _single_currency([b["transactionValue"] for b in buys])
    labelled = [
        b for b in bookings if _is_savings_plan(b) and amount(b.get("amount")) and to_date(b.get("bookingDate"))
    ]

    securities: dict[str, dict] = {}
    other_count, other_total = 0, Decimal(0)
    confirmed = [_take_booking(buy, labelled) for buy in buys]
    for buy, is_confirmed in zip(buys, confirmed, strict=True):
        security, value = _security(buy), abs(amount(buy["transactionValue"]))
        if not is_confirmed and not _is_regular(buy, buys):
            other_count, other_total = other_count + 1, other_total + value
            continue
        entry = securities.setdefault(
            security["isin"] or security["wkn"] or security["name"],
            {k: v for k, v in security.items() if v} | {"invested": Decimal(0), "purchases": []},
        )
        entry["invested"] += value
        entry["purchases"].append(
            {
                "date": to_date(buy["bookingDate"]).isoformat(),
                "value": _money(value),
                "quantity": (buy.get("quantity") or {}).get("value"),
                "certainty": "confirmed" if is_confirmed else "probable",
            }
        )

    result = sorted(securities.values(), key=lambda s: s["invested"], reverse=True)
    total = sum((s["invested"] for s in result), Decimal(0))
    for entry in result:
        entry["invested"] = _money(entry["invested"])
        entry["purchases"].sort(key=lambda p: p["date"])
        entry["count"] = len(entry["purchases"])
    booking_dates = [d for b in bookings if (d := to_date(b.get("bookingDate")))]
    return {
        "currency": currency,
        "total_invested": _money(total),
        "securities": result,
        "other_purchases": {"count": other_count, "total": _money(other_total)},
        "account_bookings_available_since": min(booking_dates).isoformat() if booking_dates else None,
        "explanation": "confirmed = matched with an account booking labelled as savings plan; "
        "probable = no such booking, but bought monthly with a similar amount.",
    }


def _key(value: dict | str | None) -> str | None:
    return value.get("key") if isinstance(value, dict) else value


def _is_savings_plan(booking: dict) -> bool:
    kind = booking.get("transactionType") or {}
    text = f"{kind} {booking.get('remittanceInfo')}".casefold().replace(" ", "").replace("_", "")
    return "sparplan" in text or "savingplan" in text or "savingsplan" in text


def _take_booking(buy: dict, bookings: list[dict]) -> bool:
    """Finds the booking of a purchase and uses it up. The booking may include up to 2 % in fees."""
    value, day = abs(amount(buy["transactionValue"])), to_date(buy["bookingDate"])
    for booking in bookings:
        paid = -amount(booking["amount"])
        if value <= paid <= value * Decimal("1.02") and abs((to_date(booking["bookingDate"]) - day).days) <= 5:
            bookings.remove(booking)
            return True
    return False


def _is_regular(buy: dict, buys: list[dict]) -> bool:
    """At least two other purchases of the same security, whole months apart, with an amount within 5 %."""
    isin, day = _security(buy)["isin"], to_date(buy["bookingDate"])
    value = abs(amount(buy["transactionValue"]))
    matches = 0
    for other in buys:
        days = abs((to_date(other["bookingDate"]) - day).days)
        months = round(days / 30.44)
        if (
            other is not buy
            and _security(other)["isin"] == isin
            and months >= 1
            and abs(days - months * 30.44) <= 5
            and abs(abs(amount(other["transactionValue"])) - value) <= value * Decimal("0.05")
        ):
            matches += 1
    return matches >= 2


# --- Postbox ---

_TAX = re.compile(r"steuer|ertr(ä|ae)gnis|verlustbescheinigung|vorabpauschale|freistellung", re.I)
_ANNUAL = re.compile(r"jahres|bescheinigung|ertr(ä|ae)gnis", re.I)


def _tax_year(name: str, created: date) -> int:
    """The year in the name counts. Annual documents without one are issued in the following year."""
    if in_name := re.search(r"\b20\d\d\b", name):
        return int(in_name[0])
    return created.year - 1 if _ANNUAL.search(name) else created.year


def documents(rows: list[dict], year: int | None, tax_only: bool) -> list[dict]:
    result = []
    for row in rows:
        name, created = row.get("name") or "", to_date(row["dateCreation"])
        if row.get("advertisement") or (tax_only and not _TAX.search(name)):
            continue
        entry = {
            "document_id": row["documentId"],
            "name": name,
            "date": created.isoformat(),
            "already_read": (row.get("documentMetaData") or {}).get("alreadyRead"),
        }
        if tax_only:
            entry["tax_year"] = _tax_year(name, created)
        if year is None or year == entry.get("tax_year", created.year):
            result.append(entry)
    return sorted(result, key=lambda d: d["date"], reverse=True)


def snippets(text: str, query: str, limit: int = 3) -> list[str]:
    """The surroundings of the first matches. Line breaks and repeated spaces are ignored."""
    flat, wanted = " ".join(text.split()), " ".join(query.split())
    matches = re.finditer(re.escape(wanted), flat, re.I)
    return [flat[max(m.start() - 100, 0) : m.end() + 100] for m, _ in zip(matches, range(limit), strict=False)]


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag, attrs):
        self._hidden += tag in ("script", "style")

    def handle_endtag(self, tag):
        self._hidden -= tag in ("script", "style")

    def handle_data(self, data):
        if not self._hidden and data.strip():
            self.parts.append(data.strip())


def document_text(content: bytes, first_page: int, max_pages: int = 10) -> dict:
    if content.startswith(b"%PDF"):
        try:
            pages = PdfReader(BytesIO(content)).pages
            text = "\n\n".join(p.extract_text() or "" for p in pages[first_page - 1 : first_page - 1 + max_pages])
            total = len(pages)
        except PyPdfError as error:
            raise DepotError("The PDF could not be read. Please open it on comdirect.de.") from error
    else:
        parser = _Text()
        parser.feed(content.decode("utf-8", errors="replace"))
        text, total = "\n".join(parser.parts), 1
    last_page = min(first_page - 1 + max_pages, total)
    return {
        "text": hide_ibans(text),
        "pages": f"{first_page}-{last_page} of {total}",
        "next_page": last_page + 1 if last_page < total else None,
    }
