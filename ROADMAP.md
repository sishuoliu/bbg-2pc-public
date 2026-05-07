# Roadmap

## Goal

Make `bbg-2pc` usable as a small Bloomberg access product:

- local agents can use Bloomberg through MCP on the same Bloomberg workstation;
- remote agents can use the same MCP/CLI through SSH tunnel mode;
- user-specific deployment details stay outside the open-source repo;
- install, setup, verification, and agent onboarding are one-command flows.

## Current Modes

1. Local Bloomberg workstation mode

   - Run `bbg2pc-server.exe` on the Bloomberg workstation.
   - Run `bbg-mcp` on the same machine with `BBG_API_BASE_URL=http://127.0.0.1:8787`.
   - Best for local coding agents running directly on the Bloomberg workstation.

2. Remote client mode

   - Run `bbg2pc-server.exe` on the Bloomberg workstation, bound to `127.0.0.1`.
   - Run `bbg-mcp` or `bbg home ...` on a client machine.
   - Client opens an SSH tunnel to the Bloomberg workstation.

Both modes should expose the same MCP tools.

## Productization Work

### 1. Separate Code From Deployment

- Keep personal deployment notes out of the public repository.
- Keep generic README paths parameterized.
- Add profile-based config examples:
  - `profiles/local.env.example`
  - `profiles/ssh-client.env.example`
  - `profiles/windows-server.env.example`
- Add `bbg config doctor` to show which config files and values are active
  without printing secrets.

### 2. One-Command Setup

- Add `bbg init local-server` for the Bloomberg workstation.
- Add `bbg init local-mcp` for same-machine agent usage.
- Add `bbg init ssh-client` for remote clients.
- Add `bbg install windows-task` and `bbg uninstall windows-task` wrappers for
  the existing PowerShell scheduled-task scripts.
- Make setup idempotent: repeated runs update config and scheduled task safely.

### 3. Packaging

- Keep Python package installable with `pipx install` or `pip install`.
- Add a release checklist for:
  - PyPI package metadata;
  - GitHub release artifacts;
  - Windows server binary build artifact;
  - signed or checksummed release files.
- Keep Bloomberg `.NET` dependencies out of the repo; document expected local
  Bloomberg API installation paths.

### 4. MCP As The Primary Agent Interface

- Treat MCP tools as the stable public API for agents.
- Add `bbg-mcp --profile local` and `bbg-mcp --profile ssh-client`.
- Add resource-style documentation output if MCP client supports it.
- Keep the raw `bbg_request` tool for advanced Bloomberg APIs, but make common
  workflows first-class tools.

### 5. Security Defaults

- Default server bind address stays `127.0.0.1`.
- Tokens stay in ignored env files or OS secret stores, never in git.
- SSH mode defaults to non-interactive `BatchMode=yes`.
- Add optional token generation and rotation commands.
- Add warnings when the server is configured to bind to `0.0.0.0`.

### 6. Verification

- Keep unit tests free of Bloomberg dependencies.
- Add local smoke commands:
  - `bbg doctor`
  - `bbg home health`
  - `bbg mcp-smoke`
- Add workstation-only integration verification for Bloomberg Desktop API.
- Add CI for Python package, CLI entrypoints, and MCP stdio smoke.

## Suggested Milestones

### v0.2.0

Current PR scope: stable bridge, CLI, SSH tunnel, MCP, scheduled task, docs, and
main-readiness fixes.

### v0.3.0

Installer and profile cleanup:

- `bbg init ...`
- `bbg config doctor`
- local vs SSH client profiles
- generic README cleaned of personal defaults

### v0.4.0

Release packaging:

- PyPI/pipx path
- GitHub release artifacts for Windows server
- clearer versioning and upgrade docs

### v0.5.0

Agent platform polish:

- expanded first-class MCP tools;
- profile-aware MCP startup;
- stronger telemetry/diagnostics without leaking data;
- optional OS keychain integration for tokens.

### v0.5.2

Public Bloomberg coverage polish:

- first-class data tools expose `data_semantics`, not only history/intraday
  helpers;
- `output_format=records` flattens common raw Bloomberg message payloads;
- documented coverage tradeoffs against `blpapi-mcp`, `xbbg`, and
  `polars-bloomberg`;
- BQL/BQR/BTA remain runtime/entitlement-gated instead of being advertised
  before they are verified.

### v0.5.3

CLI and public guardrail polish:

- CLI data commands share the MCP `records` output contract;
- CLI reference helpers accept Bloomberg request overrides where the bridge
  already supports them;
- total-return CLI output reports the same data semantics and quality checks as
  MCP;
- non-local HTTP binds require a concrete CORS origin before startup.

### v0.5.4

Public release hygiene:

- removed obsolete private-only release notes and deprecated startup helpers;
- added a clean public-release procedure and Desktop API troubleshooting guide;
- expanded CI coverage to Python 3.13 and Linux client/MCP-only smoke coverage.
