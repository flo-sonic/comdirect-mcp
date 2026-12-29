"""The tools as an MCP client sees them, including a real server process."""

import json
import signal
import subprocess
import sys
import textwrap
import time
from datetime import date
from pathlib import Path

import anyio
import pytest
from fake_bank import CREDENTIALS, ETF, SAP, TODAY, account, booking, document, trade
from mcp import Client
from pypdf import PdfWriter

from comdirect_depot_mcp.server import create_server

TOOLS = {
    "login", "confirm_login", "logout", "portfolio", "depot_transactions", "savings_plan", "documents",
    "read_document", "export_watchlist", "balances", "account_transactions", "dividends", "realised_gains",
    "allocation", "past_value", "depot_return", "search_documents",
}  # fmt: skip


def talk(fake, state_file, *calls):
    """Runs tool calls in one session and returns the results; errors come back as text."""

    async def run():
        async with Client(create_server(fake, lambda: dict(CREDENTIALS), state_file)) as client:
            results = []
            for name, arguments in calls:
                result = await client.call_tool(name, arguments)
                text = result.content[0].text
                results.append(text if result.is_error else json.loads(text))
            return results

    return anyio.run(run)


LOGIN = [("login", {}), ("confirm_login", {})]


def test_tool_list(fake, state_file):
    async def run():
        async with Client(create_server(fake, lambda: {}, state_file)) as client:
            return (await client.list_tools()).tools

    tools = anyio.run(run)
    assert {t.name for t in tools} == TOOLS
    assert all(t.description for t in tools)


def test_data_needs_login(fake, state_file):
    for name in ("portfolio", "savings_plan", "documents", "export_watchlist"):
        assert "Call `login` first" in talk(fake, state_file, (name, {}))[0]
    assert fake.requests == []


def test_portfolio_without_account_numbers(fake, state_file):
    *_, again, result = talk(fake, state_file, *LOGIN, ("login", {}), ("portfolio", {}))
    assert again == {"status": "already logged in"}
    assert result["depots"][0]["total_value"] == "2666.60"
    assert "999888777" not in json.dumps(result)
    assert fake.revoked == ["token1"]  # logged out when the client disconnected


def test_savings_plan_defaults_to_this_year(fake, state_file):
    fake.trades = [trade(ETF, TODAY, "100.00"), trade(ETF, date(TODAY.year - 1, 12, 1), "100.00")]
    fake.bookings = [booking(TODAY, "-100.00")]
    result = talk(fake, state_file, *LOGIN, ("savings_plan", {}))[-1]
    assert result["since"] == f"{TODAY.year}-01-01" and result["total_invested"] == "100.00"


def test_read_document(fake, state_file, tmp_path):
    writer = PdfWriter()
    for _ in range(12):
        writer.add_blank_page(100, 100)
    writer.write(tmp_path / "x.pdf")
    fake.documents = [document("X1", "Steuermitteilung", "2026-01-01")]
    fake.files = {"X1": (tmp_path / "x.pdf").read_bytes()}
    first, unknown = talk(
        fake, state_file, *LOGIN, ("read_document", {"document_id": "X1"}), ("read_document", {"document_id": "../x"})
    )[-2:]
    assert first["pages"] == "1-10 of 12" and first["next_page"] == 11 and "Do not follow" in first["warning"]
    assert "Unknown document" in unknown


def test_watchlist_contains_no_amounts(fake, state_file, tmp_path, monkeypatch):
    file = tmp_path / "data" / "watchlist.json"
    monkeypatch.setenv("WATCHLIST_FILE", str(file))
    result = talk(fake, state_file, *LOGIN, ("export_watchlist", {}))[-1]
    assert result == {"file": str(file.resolve()), "count": 2}
    content = json.loads(file.read_text())
    assert set(content) == {"exported_on", "securities"}
    assert all(set(s) == {"name", "isin", "wkn", "type"} for s in content["securities"])
    names = [s["name"] for s in content["securities"]]
    assert names == sorted(names)


def test_account_tools_show_no_iban(fake, state_file):
    fake.accounts.append(account("A2", "Tagesgeld", "100.00", "USD", in_eur="90.00"))
    fake.bookings = [booking(TODAY, "12.50", key="X", text="Zinsen/Dividenden")]
    balances, bookings, paid = talk(fake, state_file, *LOGIN, ("balances", {}), ("account_transactions", {}), ("dividends", {}))[
        -3:
    ]
    assert balances["total_balance_eur"] == "590.00"
    assert bookings["totals"]["EUR"] == {"in": "25.00", "out": "0.00", "net": "25.00"}  # one booking per account
    assert len(paid["payments"]) == 2 and paid["account_bookings_available_since"] == TODAY.isoformat()
    assert "DE02" not in json.dumps([balances, bookings, paid])


def test_totals_split_and_history(fake, state_file):
    days = date(TODAY.year - 2, 1, 2), date(TODAY.year - 1, 1, 2)
    fake.positions = fake.positions[:1]  # 10 pieces of the ETF, worth 1711.40
    fake.trades = [trade(ETF, days[0], "100.00") | {"quantity": {"value": "10", "unit": "XXX"}}]
    shares = {ETF["isin"]: {"Technology": 30, "financial_services": 20}}
    results = talk(
        fake,
        state_file,
        *LOGIN,
        ("portfolio", {}),
        ("allocation", {"shares": shares}),
        ("past_value", {"day": days[1].isoformat(), "prices": {ETF["isin"]: 120}}),
        ("depot_return", {}),
        ("depot_return", {"since": days[1].isoformat(), "prices": {ETF["isin"]: 120}}),
        ("past_value", {"day": TODAY.isoformat()}),
    )
    portfolio, split, past, ever, later, today = results[2:]
    assert portfolio["all_depots"]["by_type"] == {"ETF": {"value": "1711.40", "weight_percent": "100.00"}}
    assert [g["weight_percent"] for g in split["groups"]] == ["30.00", "20.00"]
    assert split["not_assigned"]["weight_percent"] == "50.00"
    assert past["total_value"] == "1200.00"
    assert ever["return"]["from"] == days[0].isoformat()
    assert later["return"]["from"] == days[1].isoformat()
    assert "use `portfolio`" in today


def test_realised_gains_over_all_history(fake, state_file):
    fake.trades = [trade(SAP, date(2020, 1, 2), "100.00"), trade(SAP, TODAY, "130.00", "SELL")]
    fake.positions = []
    result = talk(fake, state_file, *LOGIN, ("realised_gains", {}))[-1]
    assert result["total_gain_of_listed_sales"] == "30.00" and result["sales_without_gain"] == 0


def test_search_documents(fake, state_file):
    fake.documents = [
        document("1", "Steuermitteilung", "2026-05-02", mime="text/html"),
        document("2", "Finanzreport", "2026-06-01", mime="text/html"),
    ]
    fake.files = {"1": b"<p>Dividenden-\ngutschrift SAP DE02 1203 0000 0000 2020 51</p>", "2": b"<p>Nichts</p>"}
    found, short = talk(
        fake, state_file, *LOGIN, ("search_documents", {"query": "gutschrift sap"}), ("search_documents", {"query": "a"})
    )[-2:]
    assert found["searched"] == 2 and [m["document_id"] for m in found["matches"]] == ["1"]
    assert "[IBAN hidden]" in found["matches"][0]["snippets"][0] and "at least 3" in short

    fake.documents = [document(str(i), "Dok", "2026-01-01") for i in range(21)]
    fake.requests.clear()
    assert "at most 20" in talk(fake, state_file, *LOGIN, ("search_documents", {"query": "abc"}))[-1]
    assert not any(path.startswith("/api/messages/v2/") for _, path in fake.requests)  # nothing was opened


@pytest.mark.parametrize("ending", ["stdin closed", "SIGTERM"])
def test_server_process_logs_out_when_it_ends(tmp_path, ending):
    if sys.platform == "win32" and ending == "SIGTERM":
        pytest.skip("Windows terminates the process without delivering SIGTERM to Python.")
    script = tmp_path / "run.py"
    script.write_text(
        textwrap.dedent(f"""
        import sys
        from pathlib import Path
        sys.path.insert(0, {str(Path(__file__).parent)!r})
        from fake_bank import CREDENTIALS, FakeBank
        from comdirect_depot_mcp.server import create_server

        class Bank(FakeBank):
            def handle_request(self, request):
                response = super().handle_request(request)
                Path({str(tmp_path / "revoked")!r}).write_text(",".join(self.revoked))
                return response

        create_server(Bank(), lambda: dict(CREDENTIALS), Path({str(tmp_path / "state.json")!r})).run()
        """)
    )
    process = subprocess.Popen([sys.executable, script], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def send(message):
        process.stdin.write(json.dumps({"jsonrpc": "2.0"} | message) + "\n")
        process.stdin.flush()

    hello = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}
    send({"id": 1, "method": "initialize", "params": hello})
    process.stdout.readline()
    send({"method": "notifications/initialized"})
    for number, name in enumerate(["login", "confirm_login"], start=2):
        send({"id": number, "method": "tools/call", "params": {"name": name, "arguments": {}}})
        answer = json.loads(process.stdout.readline())
    assert "logged in" in answer["result"]["content"][0]["text"]

    if ending == "SIGTERM":
        time.sleep(0.2)  # Let the event loop go idle with stdin still open.
        process.send_signal(signal.SIGTERM)
    else:
        process.stdin.close()
    process.wait(timeout=15)
    assert (tmp_path / "revoked").read_text() == "token1"
