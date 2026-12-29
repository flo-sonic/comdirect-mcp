# comdirect MCP

[![CI](https://github.com/flo-sonic/comdirect-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/flo-sonic/comdirect-mcp/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](pyproject.toml)
[![MIT license](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Ask your AI assistant about your comdirect portfolio, cash balances, transactions and PostBox.
This unofficial [Model Context Protocol](https://modelcontextprotocol.io/) server runs on your computer.
You approve each new session in the photoTAN app. The server calculates totals, weights and returns.

> “Which positions make up most of my portfolio? Show their weights and unrealised gains, and flag anything missing a purchase price.”

[Setup](#setup) · [Example questions](#example-questions) · [Agent instructions](agent.md) · [Troubleshooting](#troubleshooting) · [Security](SECURITY.md)

> [!IMPORTANT]
> **Your MCP client receives financial data.** A cloud model may see your holdings, payment details or document text.
> Use a trusted client in a private workspace and review its data retention settings before connecting.
> The server blocks trading and payments through a local [HTTP allowlist](src/comdirect_depot_mcp/gate.py).
> The underlying bank session can have broader permissions. Opening or searching documents marks them as read.

## Setup

You need your own comdirect online banking access, **photoTAN push**, an MCP client that can launch a local
**stdio** process, Git and [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.14 or newer.
The project uses Python 3.12 or newer. uv can install Python for you.

### 1. Install and check the server

```sh
git clone https://github.com/flo-sonic/comdirect-mcp.git
cd comdirect-mcp
uv sync --locked
uv run --locked comdirect-depot-mcp --help
```

The help command should list `serve`, `configure`, `delete` and `reset-login-limit`.
You can also run `uv run --locked pytest -q` against a simulated bank without credentials.

### 2. Get your comdirect credentials

1. Visit the [official comdirect REST API page](https://www.comdirect.de/cms/kontakt-zugaenge-api.html).
   Select **Jetzt registrieren** and sign in to the **Persönlicher Bereich** on comdirect's website.
2. Follow the registration steps for personal API access. Review the terms and confirm registration
   using the bank's TAN prompt. Download the **OAuth ClientCredentials** when offered.
3. For an existing registration, look under **Verwaltung → Entwicklerzugang**. If you have lost the secret,
   use the bank's reset option. Check other apps first, since replacing the credentials can interrupt their access.
4. Activate push notifications in the comdirect photoTAN app and select photoTAN push as your preferred TAN
   method in online banking. This server supports only push approval.

Run the following command yourself in a private terminal, from the cloned folder.

```sh
uv run --locked comdirect-depot-mcp configure
```

| Hidden prompt | What to enter |
| --- | --- |
| Client ID | Client ID from the OAuth ClientCredentials download |
| Client Secret | Client secret from the same download |
| Zugangsnummer | Your personal online banking access number, including any leading zeros |
| PIN | Your online banking PIN. The app unlock code and one-time TAN are separate. |

Keep all four values out of chat, MCP configuration, shell commands and Git. Protect or remove the downloaded
file after setup. Run `configure` again to replace the saved entry.

On macOS, choose **Allow** for each expected Keychain request and avoid **Always Allow**.
On Linux and Windows the server uses [keyring](https://keyring.readthedocs.io/). Verify that your desktop
has a secure, unlocked credential store. Access prompts depend on the backend. See [storage details](SECURITY.md).

### 3. Connect your MCP client

Register a local server named `comdirect` in a trusted, private project. Use the absolute path to the
cloned folder in place of `/absolute/path/to/comdirect-mcp`. If your client cannot find `uv`, use the
full executable path from `command -v uv` on macOS/Linux or `(Get-Command uv).Source` in PowerShell.

**JSON clients** that use [`mcpServers`](https://modelcontextprotocol.io/docs/develop/connect-local-servers)
can merge this entry into their configuration.

```json
{
  "mcpServers": {
    "comdirect": {
      "command": "uv",
      "args": ["run", "--locked", "--project", "/absolute/path/to/comdirect-mcp", "comdirect-depot-mcp", "serve"]
    }
  }
}
```

**Codex** users can add this to the trusted project's [`.codex/config.toml`](https://developers.openai.com/codex/mcp/).

```toml
[mcp_servers.comdirect]
command = "uv"
args = ["run", "--locked", "--project", "/absolute/path/to/comdirect-mcp", "comdirect-depot-mcp", "serve"]
```

On Windows use a path such as `C:/Users/you/comdirect-mcp`. If your client has separate command and
arguments fields, use the same command and arguments shown above. Leave credentials out of both fields.

The client starts the server. Running `uv run --locked comdirect-depot-mcp serve` manually waits for MCP
messages on standard input. There is no browser URL. Stop a manual run with Ctrl+C.

### 4. Ask your first question

Reload the client. Check that it discovers **17 tools**, including `portfolio`. Give the assistant
[agent.md](agent.md) as project instructions if your client does not load it automatically.

> **You** — Log in to comdirect and show my three largest positions per depot. Then log out.
>
> **Assistant** — I requested a photoTAN push. Please verify it in the app and tell me when you have approved it.
>
> **You** — Approved.

Only approve the login you initiated. The assistant calls `login` once, waits for your reply, calls
`confirm_login`, retrieves `portfolio` and ends the session with `logout`. Never type a TAN into chat.

## Example questions

| Ask your assistant | Tool | What to expect |
| --- | --- | --- |
| “How much do I have in ETFs versus shares?” | `portfolio` | Combined totals by type and individual positions per depot |
| “Which securities did I buy or sell last quarter?” | `depot_transactions` | Trades and transfers by booking date, optionally filtered by ISIN |
| “How much went into each Sparplan this year?” | `savings_plan` | Confirmed matches and probable recurring purchases |
| “How much cash is available on each account?” | `balances` | Balances, available cash and the total balance in EUR |
| “Which bookings mention Miete in the last 90 days?” | `account_transactions` | Matching bookings and totals by currency |
| “Which dividends were credited last month?” | `dividends` | Bookings identified by payment descriptions |
| “What did I gain on sales this year?” | `realised_gains` | FIFO estimates per depot with unknown costs flagged |
| “What was my money-weighted return since my first purchase?” | `depot_return` | Period return and, for at least one year, annualised return if calculable |
| “What did I hold at the end of 2025?” | `past_value` | Reconstructed quantities. Valuation needs historical EUR prices. |
| “Using these fund breakdowns, how much is in technology?” | `allocation` | Value-weighted exposure and the unassigned portion |
| “List my 2025 tax documents without opening them.” | `documents` | Names, dates, read status and estimated tax year |
| “Summarise the annual tax certificate I selected.” | `read_document` | Extracted text, up to 10 PDF pages per call |
| “Which 2025 tax documents mention Vorabpauschale?” | `search_documents` | Matching snippets from a maximum of 20 filtered documents |
| “Save the securities I hold as a local watchlist.” | `export_watchlist` | JSON with names, ISINs, WKNs and types, without quantities or amounts |

### Limits and side effects

- **History** — Account bookings typically cover about 180 days. Check the earliest returned date before
  interpreting totals. A missing payment can also mean the label did not match. Depot history may extend further.
- **Performance** — Transfers, splits and missing purchases can make estimates uncertain. Returns exclude
  dividends, fees and taxes. Realised gains use first-in, first-out matching and are unsuitable for tax filing.
- **Market data** — The server does not fetch public quotes or fund breakdowns. Supply percentages by ISIN
  for `allocation` and EUR prices per unit for `past_value` or `depot_return` with a start date.
  [Agent examples](agent.md#market-data) show the input formats.
- **PostBox** — Listing is safe for unread items. Reading and searching mark **every opened document** as read,
  including non-matches. Search checks up to 100 PDF pages per document. Scans may have no extractable text.
- **Watchlist** — Export replaces `watchlist.json` in the server's working directory by default. Set
  `WATCHLIST_FILE` in the client's server environment to an absolute path in a private folder outside Git.
  The list reveals which securities you own.

## Troubleshooting

| Symptom | Next step |
| --- | --- |
| Client shows no tools | Check the absolute paths, run the help command and restart the client. |
| Keychain unavailable or access denied | Unlock your OS credential store and run the client under the same desktop account used for setup. |
| No push or failed confirmation | Stop. Check the photoTAN app and preferred method. Avoid repeated requests, which can lock online banking. |
| Credentials rejected | Verify access directly with comdirect. Correct the saved values with `configure` before trying again. |
| Login limit reached | Sign in successfully on comdirect.de with a TAN first. Then run `uv run --locked comdirect-depot-mcp reset-login-limit` yourself. |

To disconnect, ask the assistant to log out, remove the MCP configuration and stop the client.
Run `uv run --locked comdirect-depot-mcp delete` to remove the local keychain entry. You can separately
revoke developer access at comdirect and remove exported files.

## Project

[Contributing and tests](CONTRIBUTING.md) · [Report a vulnerability privately](SECURITY.md) · [MIT license](LICENSE)

Independent community project, unaffiliated with comdirect or Commerzbank. For personal use with your own
account under the bank's API terms. This software provides no investment or tax advice.
