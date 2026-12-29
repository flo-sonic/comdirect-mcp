# Security

## Report a vulnerability

[Send a private GitHub vulnerability report](https://github.com/flo-sonic/comdirect-mcp/security/advisories/new)
with the affected revision, impact and steps to reproduce using synthetic data. Please keep security issues
out of public discussions, issues and pull requests. Never submit credentials, logs, screenshots,
bank responses or real documents. Security fixes target the current `main` branch.

For suspected account compromise, contact comdirect directly through its official channels. Stop the
server and review developer access with the bank. Removing local credentials does not revoke access at the bank.

## What the server can access

- The server uses local stdio. The [transport](src/comdirect_depot_mcp/gate.py) accepts only HTTPS to
  `api.comdirect.de` on the default port. It restricts methods and paths to session operations and specific
  data reads. It disables redirects and environment proxy settings. No order or payment routes are allowed.
- This is an application control. Treat session tokens as privileged. Only run code and clients you trust.
  Avoid enabling unrelated tools with access to your shell, files or network in the same session.
- The client receives results, which may contain personal information even after IBAN masking. Review its
  model provider, logging and retention policies. Treat all text from the bank as untrusted input.
- Opening PostBox documents changes their read status. A search opens all documents matching its filters.
  Watchlist exports can overwrite a local file and reveal holdings. Keep them outside shared folders.

## Local storage and authentication

- The four login fields share one credential entry under service `comdirect-depot-mcp`, account
  `credentials`. macOS uses Keychain with no trusted application on creation. Choose **Allow** only
  for expected requests. Other platforms use Python keyring. Use a secure OS backend and avoid
  plaintext or untrusted third-party backends. Other programs under your account may have access.
- Session tokens stay in process memory. Explicit logout attempts revocation. A crash or network failure
  can leave the bank session active until expiry. Stop active sessions before replacing credentials.
- `~/.comdirect-depot-mcp/login-state.json` holds counters and a rejected-credentials flag. The server
  blocks new login attempts after three unconfirmed challenges or two failed confirmations. Run one
  instance at a time. Avoid repeated attempts across clients or devices.
- [Troubleshooting](README.md#troubleshooting) covers recovery and removing local credentials.
