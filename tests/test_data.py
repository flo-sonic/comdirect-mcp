import json
import os
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from fake_bank import ETF, SAP, TODAY, booking, document, eur, position, trade

from comdirect_depot_mcp import analysis
from comdirect_depot_mcp.gate import DepotError


@pytest.fixture
def swagger():
    path = os.environ.get("COMDIRECT_SWAGGER")
    if not path:
        pytest.skip("Set COMDIRECT_SWAGGER to a local comdirect Swagger JSON file for the optional schema check.")
    return json.loads(Path(path).read_text(encoding="utf-8"))["definitions"]


def check(value, model, swagger):
    """Every field of the simulated data exists in the Swagger file, with the right kind of value."""
    for key, item in value.items():
        spec = swagger[model]["properties"][key]
        if "$ref" in spec:
            check(item, spec["$ref"].split("/")[-1], swagger)
        else:
            kinds = {"string": str, "boolean": bool, "array": list, "integer": int}
            assert isinstance(item, kinds[spec["type"]]), key
            assert item in spec.get("enum", [item]), key


def test_simulated_data_matches_the_swagger_file(fake, swagger):
    check(fake.depots[0], "Depot", swagger)
    check(fake.positions[0], "DepotPosition", swagger)
    check(trade(SAP, TODAY, 1), "DepotTransaction", swagger)
    check(booking(TODAY, -1), "AccountTransaction", swagger)
    check(document("X", "Steuer", "2026-01-01"), "Document", swagger)
    check(fake.accounts[0], "AccountBalance", swagger)


# --- Paging ---


def test_all_pages_are_read(fake, bank):
    fake.page_size = 2
    fake.documents = [document(f"X{i}", f"Dok {i}", "2026-01-01") for i in range(5)]
    assert [d["documentId"] for d in bank.documents()] == ["X0", "X1", "X2", "X3", "X4"]


def test_incomplete_lists_fail(fake, bank):
    fake._list = lambda rows, query: httpx.Response(200, json={"paging": {"matches": 9}, "values": []})
    with pytest.raises(DepotError, match="0 of 9"):
        bank.documents()


def test_purchases_older_than_180_days_are_requested(fake, bank):
    old = TODAY - timedelta(days=300)
    fake.trades = [trade(SAP, old, 100), trade(SAP, TODAY, 100)]
    assert len(bank.depot_transactions("D1", old, TODAY)) == 2
    assert len(bank.depot_transactions("D1", old, old)) == 1


# --- Portfolio ---


def test_portfolio_numbers():
    rows = [position(SAP, 5, "250.00", "200.00", "245.00"), position(ETF, 10, "750.00", "800.00", "760.50")]
    result = analysis.portfolio({"currentValue": eur("1000.00")}, rows)
    assert (result["total_value"], result["total_gain"], result["total_gain_percent"]) == ("1000.00", "0.00", "0.00")
    assert result["notes"] == []
    etf, sap = result["positions"]
    assert (etf["weight_percent"], etf["gain"], etf["gain_percent"]) == ("75.00", "-50.00", "-6.25")
    assert (sap["weight_percent"], sap["gain"], sap["gain_percent"]) == ("25.00", "50.00", "25.00")
    assert etf["change_since_previous_day"] == "-10.50" and sap["type"] == "SHARE"


def test_missing_purchase_value_is_reported_and_excluded():
    rows = [position(SAP, 5, "250.00", "200.00", "245.00"), position(ETF, 10, "750.00", None, "760.50")]
    result = analysis.portfolio({}, rows)
    assert result["total_value"] == "1000.00" and result["total_gain"] == "50.00"
    assert result["total_gain_percent"] == "25.00" and "FTSE All-World" in result["notes"][0]


def test_difference_to_the_bank_total_is_reported():
    result = analysis.portfolio({"currentValue": eur("999.00")}, [position(SAP, 5, "250.00", "200.00", "245.00")])
    assert "999.00" in result["notes"][0]


def test_mixed_currencies_are_not_added_up():
    dollars = position(SAP, 5, "250.00", "200.00", "245.00") | {"currentValue": eur("250.00", "USD")}
    with pytest.raises(DepotError, match="EUR, USD"):
        analysis.portfolio({}, [dollars])


def test_empty_depot():
    result = analysis.portfolio({}, [])
    assert result["total_value"] == "0.00" and result["positions"] == []


# --- Savings plans ---


def test_savings_plan_confirmed_probable_and_other():
    months = [date(2026, m, 1) for m in range(1, 11)]
    trades = [trade(ETF, day, "200.00") for day in months] + [trade(SAP, date(2026, 8, 12), "1000.00")]
    bookings = [booking(day + timedelta(days=1), "-203.00") for day in months[6:]]  # with 1.5 % fee
    bookings.append(booking(date(2026, 8, 13), "-1000.00", key="SECURITIES", text="Wertpapier"))
    result = analysis.savings_plan(trades, bookings)
    (etf,) = result["securities"]
    assert etf["name"] == "FTSE All-World" and etf["invested"] == result["total_invested"] == "2000.00"
    assert [p["certainty"] for p in etf["purchases"]] == ["probable"] * 6 + ["confirmed"] * 4
    assert result["other_purchases"] == {"count": 1, "total": "1000.00"}
    assert result["account_bookings_available_since"] == "2026-07-02"


def test_one_booking_confirms_only_one_purchase():
    day = date(2026, 12, 1)
    result = analysis.savings_plan([trade(ETF, day, "50.00"), trade(SAP, day, "50.00")], [booking(day, "-50.00")])
    assert sum(len(s["purchases"]) for s in result["securities"]) == 1
    assert result["other_purchases"]["count"] == 1


def test_irregular_purchases_and_sales_are_not_savings_plans():
    days = [date(2026, 1, 5), date(2026, 1, 20), date(2026, 3, 28), date(2026, 5, 12)]
    trades = [trade(SAP, day, "500.00") for day in days] + [trade(SAP, date(2026, 6, 1), "500.00", "SELL")]
    result = analysis.savings_plan(trades, [])
    assert result["securities"] == [] and result["other_purchases"]["count"] == 4


@pytest.mark.parametrize(
    ("key", "text"), [("SAVING_PLAN", ""), ("X", "Sparplan"), ("SAVINGS_PLAN", ""), ("Saving Plan", "")]
)
def test_possible_spellings_of_the_label(key, text):
    day = date(2026, 12, 1)
    assert analysis.savings_plan([trade(ETF, day, "50.00")], [booking(day, "-50.00", key, text)])["securities"]


# --- Postbox ---

DOCUMENTS = [
    document("1", "Jahressteuerbescheinigung 2025", "2026-03-10"),
    document("2", "Steuermitteilung", "2026-05-02", read=False),
    document("3", "Finanzreport Nr. 5", "2026-06-01"),
    document("4", "Erträgnisaufstellung", "2026-03-11"),
    document("5", "Steuern sparen mit Fonds", "2026-02-01", advertisement=True),
    document("6", "Steuermitteilung", "2025-07-01"),
    document("7", "Jahressteuerbescheinigung 2024", "2025-03-10"),
]


@pytest.mark.parametrize(
    ("year", "tax_only", "expected"),
    [
        (2024, True, ["7"]),
        (2025, True, ["4", "1", "6"]),
        (2026, True, ["2"]),
        (None, True, ["2", "4", "1", "6", "7"]),
        (2026, False, ["3", "2", "4", "1"]),
    ],
)
def test_document_filter(year, tax_only, expected):
    assert [d["document_id"] for d in analysis.documents(DOCUMENTS, year, tax_only)] == expected


def test_html_document_hides_scripts_and_iban():
    html = b"<style>x</style><p>Konto DE02 1203 0000 0000 2020 51</p><script>bad()</script>"
    assert analysis.document_text(html, 1)["text"] == "Konto [IBAN hidden]"


def test_unreadable_pdf_gives_a_clear_error():
    with pytest.raises(DepotError, match="could not be read"):
        analysis.document_text(b"%PDF-1.4 broken", 1)
