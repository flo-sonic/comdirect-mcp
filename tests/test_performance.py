from datetime import date
from decimal import Decimal

import pytest
from fake_bank import ETF, SAP, booking, eur, position, trade

from comdirect_depot_mcp import analysis, performance
from comdirect_depot_mcp.gate import DepotError


def deal(day, pieces, value, kind="BUY", instrument=SAP):
    return trade(instrument, day, value, kind) | {"quantity": eur(pieces, "XXX")}


def held(pieces, value="0"):
    return [position(SAP, pieces, value, "0", "0")] if pieces else []


JAN, FEB, MAR = date(2025, 1, 2), date(2025, 2, 3), date(2025, 3, 3)
ALL = (date(2000, 1, 1), date(2100, 1, 1))


def test_the_first_shares_are_sold_first():
    rows = [deal(JAN, 10, "100"), deal(FEB, 10, "200"), deal(MAR, 15, "450", "SELL")]
    (sale,) = performance.realised_gains([(rows, held(5))], *ALL)["sales"]
    assert (sale["cost"], sale["gain"]) == ("200.00", "250.00") and "uncertain" not in sale


@pytest.mark.parametrize(
    "first", [[], [deal(JAN, 10, "100", "TRANSFER_IN")]], ids=["missing purchase", "transferred in"]
)
def test_unknown_cost_gives_no_gain(first):
    rows = [*first, deal(MAR, 5, "150", "SELL")]
    result = performance.realised_gains([(rows, held(5 if first else 0))], *ALL)
    assert result["sales_without_gain"] == 1 and "gain" not in result["sales"][0]


def test_incomplete_history_is_marked():
    rows = [deal(JAN, 10, "100"), deal(MAR, 5, "150", "SELL")]
    result = performance.realised_gains([(rows, held(20))], *ALL)  # e.g. a split added shares
    assert "do not add up" in result["sales"][0]["uncertain"]
    answer = performance.depot_return(rows, held(20, "100"), date(2026, 1, 1), None, {})
    assert answer["return"] is None and answer["securities"][0]["name"] == "SAP SE"


def test_holdings_are_rebuilt_from_today():
    rows = [deal(FEB, 4, "40"), deal(MAR, 10, "100", "SELL", ETF)]
    result = performance.holdings_on(rows, held(10), JAN)
    assert [(h["isin"], h["quantity"]) for h in result] == [(ETF["isin"], "10"), (SAP["isin"], "6")]
    partly = performance.value_on(result, {SAP["isin"]: 2.5})
    assert partly["total_value"] is None and partly["without_price"] == [ETF["isin"]]


def test_money_weighted_return():
    start = date(2024, 1, 1)
    flows = [(start, Decimal(-100)), (date(2025, 12, 31), Decimal(121))]
    result = performance.money_weighted_return(flows, date(2025, 12, 31))
    assert (result["period_percent"], result["per_year_percent"]) == ("21.00", "10.00")
    short = performance.money_weighted_return([(start, Decimal(-100)), (FEB, Decimal(110))], date(2024, 3, 1))
    assert short["per_year_percent"] is None


def test_allocation_rejects_percentages_above_100():
    with pytest.raises(DepotError, match="add up to 100"):
        analysis.allocation(held(1, "100"), {SAP["isin"]: {"a": 80, "b": 80}})


def test_ibans_are_hidden_across_purpose_lines():
    text = "01" + "Miete an DE02 1203 0000".ljust(35) + "02 0000 2020 51"
    row = booking(JAN, "-1") | {"remittanceInfo": text, "creditor": {"holderName": "AT611904300234573201"}}
    (entry,) = analysis.account_bookings([("Giro", row)], *ALL, "miete")["bookings"]
    assert "2020" not in entry["purpose"] and entry["other_party"] == "[IBAN hidden]"


def test_mixed_currency_performance_is_rejected():
    rows = [deal(JAN, 1, "100") | {"transactionValue": eur("100", "USD")}]
    with pytest.raises(DepotError, match="EUR, USD"):
        performance.depot_return(rows, held(1, "120"), MAR, None, {})
    rows.append(deal(FEB, 1, "120", "SELL"))
    with pytest.raises(DepotError, match="EUR, USD"):
        performance.realised_gains([(rows, [])], *ALL)


def test_missing_proceeds_are_not_a_total_loss():
    rows = [deal(JAN, 1, "100"), deal(FEB, 1, "120", "SELL") | {"transactionValue": None}]
    result = performance.realised_gains([(rows, [])], *ALL)
    assert result["sales_without_gain"] == 1
    assert result["sales"][0]["proceeds"] is None
    assert "gain" not in result["sales"][0]
