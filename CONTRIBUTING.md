# Contributing

Use [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.14 or newer and Python 3.12+.
From the repository root, run the same checks as CI.

```sh
uv sync --locked
uv run --locked comdirect-depot-mcp --help
uv run --locked pytest -q -rs
uv build --no-build-isolation
```

No comdirect login, network calls to the bank or production credentials are needed. Tests use
[FakeBank](tests/fake_bank.py) and temporary state. The macOS access-control test creates a temporary
Keychain with synthetic data. The SIGTERM test requires POSIX.

One optional check compares the simulated responses with a local copy of the comdirect Swagger JSON.
If you have the file from the [developer portal](https://www.comdirect.de/cms/kontakt-zugaenge-api.html),
keep it outside the checkout and set `COMDIRECT_SWAGGER` to its absolute path for the test run.

```sh
COMDIRECT_SWAGGER=/path/to/swagger.json uv run --locked pytest -q
```

## Making a change

- Start from `main` and use a focused branch. Describe the user-visible change and the checks you ran.
- Keep financial calculations in `analysis.py` or `performance.py`. Add synthetic edge cases for missing
  history, currencies and rounding where relevant.
- Keep HTTP access behind `gate.py`. Cover allowed and blocked operations in `tests/test_gate.py`.
  Preserve login limits, redaction and explicit permission for side effects.
- For tool changes, update the tool description, server instructions, [agent guide](agent.md) and
  [README](README.md). Exercise the tool through the MCP client in `tests/test_server.py`.
- Never commit actual financial data, credentials, downloaded API files, client configs or logs.
  [Report vulnerabilities privately](SECURITY.md).
