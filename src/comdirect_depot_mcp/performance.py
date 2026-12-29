"""Realised gains, past holdings and returns, rebuilt from the depot transactions. Pure functions."""

from datetime import date
from decimal import Decimal

from .analysis import _key, _money, _percent, _security, _single_currency, amount
from .bank import to_date

_SIGN = {"BUY": 1, "TRANSFER_IN": 1, "SELL": -1, "TRANSFER_OUT": -1}


def _id(row: dict) -> str:
    security = _security(row)
    return security["isin"] or security["wkn"] or security["name"]


def _quantity(row: dict) -> Decimal:
    return abs(amount(row.get("quantity")) or Decimal(0))


def _sign(row: dict) -> int:
    return _SIGN.get(_key(row.get("transactionType"))) or {"IN": 1, "OUT": -1}.get(row.get("transactionDirection"), 0)


def _booked(rows: list[dict]) -> list[dict]:
    """Oldest first; on the same day purchases before sales."""
    booked = [r for r in rows if r.get("bookingStatus") != "NOTBOOKED"]
    return sorted(booked, key=lambda r: (to_date(r["bookingDate"]), -_sign(r)))


def _held(positions: list[dict]) -> dict[str, Decimal]:
    held: dict[str, Decimal] = {}
    for row in positions:
        held[_id(row)] = held.get(_id(row), Decimal(0)) + _quantity(row)
    return held


def _incomplete(rows: list[dict], positions: list[dict]) -> dict[str, str]:
    """Securities whose transactions do not explain what is held today, with the reason."""
    held, sums, problems = _held(positions), {}, {}
    for row in _booked(rows):
        sums[_id(row)] = sums.get(_id(row), Decimal(0)) + _sign(row) * _quantity(row)
        if _key(row.get("transactionType")) not in _SIGN:
            problems[_id(row)] = "has a booking that is neither purchase, sale nor transfer, e.g. a split"
    for key in held.keys() | sums.keys():
        if held.get(key, 0) != sums.get(key, 0):
            problems[key] = "the transactions do not add up to the quantity held today"
    return problems


def realised_gains(depots: list[tuple[list[dict], list[dict]]], since: date, until: date) -> dict:
    """Takes (transactions, positions) per depot. The shares bought first are sold first (FIFO)."""
    currency = _single_currency([r.get("transactionValue") for rows, _ in depots for r in _booked(rows)])
    sales, total, unknown = [], Decimal(0), 0
    for rows, positions in depots:
        problems = _incomplete(rows, positions)
        lots: dict[str, list[list]] = {}  # [quantity, cost per piece or None]
        for row in _booked(rows):
            key, quantity, sign = _id(row), _quantity(row), _sign(row)
            value = abs(amount(row.get("transactionValue")) or Decimal(0))
            queue = lots.setdefault(key, [])
            if sign > 0:
                # A transfer says nothing about what was once paid.
                bought = _key(row.get("transactionType")) == "BUY" and value and quantity
                queue.append([quantity, value / quantity if bought else None])
                continue
            if sign == 0:
                continue
            left, cost, known = quantity, Decimal(0), True
            while left > 0 and queue:
                part = min(left, queue[0][0])
                known = known and queue[0][1] is not None
                cost += part * (queue[0][1] or 0)
                left, queue[0][0] = left - part, queue[0][0] - part
                if not queue[0][0]:
                    queue.pop(0)
            day = to_date(row["bookingDate"])
            if _key(row.get("transactionType")) != "SELL" or not since <= day <= until:
                continue
            security = _security(row)
            entry = {
                "date": day.isoformat(),
                "name": security["name"],
                "isin": security["isin"],
                "quantity": str(quantity),
                "proceeds": _money(value),
            }
            if amount(row.get("transactionValue")) is None:
                unknown += 1
                entry["proceeds"] = None
                entry["gain_unknown"] = "the sale proceeds are missing"
            elif known and not left:
                total += value - cost
                entry |= {"cost": _money(cost), "gain": _money(value - cost)}
                if key in problems:
                    entry["uncertain"] = problems[key]
            else:
                unknown += 1
                entry["gain_unknown"] = "the purchase of these shares is not in the history"
            sales.append(entry)
    return {
        "currency": currency,
        "total_gain_of_listed_sales": _money(total),
        "sales_without_gain": unknown,
        "sales": sorted(sales, key=lambda s: s["date"], reverse=True),
        "explanation": "FIFO per depot, from the values of the depot transactions. Not a tax figure: fees, taxes and "
        "partial exemptions are not considered.",
    }


def holdings_on(rows: list[dict], positions: list[dict], day: date) -> list[dict]:
    """Works backwards from today's quantities, so only transactions after `day` are needed."""
    quantities, securities = _held(positions), {_id(r): _security(r) for r in positions}
    flagged = set()
    for row in _booked(rows):
        if to_date(row["bookingDate"]) > day:
            key = _id(row)
            securities.setdefault(key, _security(row))
            quantities[key] = quantities.get(key, Decimal(0)) - _sign(row) * _quantity(row)
            if _key(row.get("transactionType")) not in _SIGN:
                flagged.add(key)
    result = []
    for key, quantity in quantities.items():
        if quantity:
            entry = {k: securities[key][k] for k in ("name", "isin")} | {"quantity": str(quantity)}
            if key in flagged or quantity < 0:
                entry["uncertain"] = "a split or another booking since then may distort the quantity"
            result.append(entry)
    return sorted(result, key=lambda h: h["name"] or "")


def value_on(holdings: list[dict], prices: dict[str, float]) -> dict:
    """`prices` are EUR per piece on that day."""
    prices = {isin.strip().upper(): Decimal(str(price)) for isin, price in prices.items()}
    total, missing, result = Decimal(0), [], []
    for holding in holdings:
        price = prices.get(holding["isin"])
        if price is None:
            missing.append(holding["isin"] or holding["name"])
            result.append(holding)
            continue
        value = Decimal(holding["quantity"]) * price
        total += value
        result.append(holding | {"price": str(price), "value": _money(value)})
    return {"total_value": None if missing else _money(total), "without_price": missing, "holdings": result}


def money_weighted_return(flows: list[tuple[date, Decimal]], until: date) -> dict | None:
    """The yearly rate at which all payments grow to the final value. Payments into the depot are negative."""
    start = min(day for day, _ in flows)
    days = (until - start).days
    if days <= 0:
        return None

    def worth(rate: float) -> float:
        return sum(float(value) * (1 + rate) ** ((until - day).days / 365) for day, value in flows)

    low, high = -0.9999, 100.0
    if worth(low) * worth(high) > 0:
        return None
    for _ in range(200):
        middle = (low + high) / 2
        low, high = (middle, high) if worth(low) * worth(middle) > 0 else (low, middle)
    period = (1 + middle) ** (days / 365) - 1
    return {
        "from": start.isoformat(),
        "to": until.isoformat(),
        "period_percent": _percent(Decimal(str(period)), Decimal(1)),
        "per_year_percent": _percent(Decimal(str(middle)), Decimal(1)) if days >= 365 else None,
    }


def depot_return(
    rows: list[dict], positions: list[dict], today: date, since: date | None, prices: dict[str, float]
) -> dict:
    """Return of all depots together, from the start of the history or from `since`."""
    explanation = (
        "Money-weighted return: it accounts for when money went in and out. Dividends, fees and taxes are not included."
    )
    flows = []
    # Historical prices are EUR. Never combine currencies across cash flows or the end value.
    units = [p.get("currentValue") for p in positions]
    if since is None:
        if problems := _incomplete(rows, positions):
            names = {_id(r): _security(r)["name"] for r in rows + positions}
            return {
                "return": None,
                "reason": "The history is incomplete, so a return since the first purchase would be wrong. "
                "Give `since` with `prices` for a later start.",
                "securities": [{"name": names[k], "problem": p} for k, p in problems.items()],
            }
    else:
        holdings = holdings_on(rows, positions, since)
        start = value_on(holdings, prices)
        if start["without_price"] or any("uncertain" in h for h in holdings):
            return {"return": None, "reason": "Prices are missing or quantities uncertain.", "start": start}
        if holdings:
            units.append({"unit": "EUR", "value": start["total_value"]})
        flows.append((since, -Decimal(start["total_value"])))
    for row in _booked(rows):
        day = to_date(row["bookingDate"])
        if since is None or day > since:
            value = amount(row.get("transactionValue"))
            if value is None or not _sign(row):
                return {"return": None, "reason": f"A booking on {day} has no value or no direction."}
            units.append(row["transactionValue"])
            flows.append((day, -_sign(row) * abs(value)))
    currency = _single_currency(units)
    values = [amount(p.get("currentValue")) for p in positions]
    if None in values:
        return {"return": None, "reason": "A position has no current value."}
    end = sum(values, Decimal(0))
    result = money_weighted_return([*flows, (today, end)], today) if flows else None
    return {"return": result, "value_now": _money(end), "currency": currency, "explanation": explanation}
