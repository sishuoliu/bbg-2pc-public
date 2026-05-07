# bbg-2pc

`bbg-2pc` is a Bloomberg Desktop API bridge for two-machine and local-agent
workflows. It lets an agent, script, CLI, or MCP client call Bloomberg data from
a Bloomberg workstation without exposing the Bloomberg Desktop API or bridge
port to the network.

This is an independent open-source tool. It is not affiliated with, endorsed
by, or sponsored by Bloomberg L.P. Users are responsible for complying with
their Bloomberg Terminal, Desktop API, market-data, and entitlement agreements.
Do not use this project to redistribute Bloomberg data to unauthorized users or
systems.

Use `bbg-2pc` when an agent runs away from the Bloomberg workstation and needs
SSH tunneling, token auth, diagnostics, caching, and agent-safe data semantics.
If your agent runs on the Bloomberg Terminal machine and only needs a thin
local wrapper, a direct `blpapi`/`xbbg` MCP server may be simpler.

The recommended production shape is:

```text
agent / script / MCP client
  -> bbg-mcp or bbg CLI on a client machine
  -> SSH local tunnel
  -> 127.0.0.1:8787 on the Bloomberg workstation
  -> bbg2pc-server.exe
  -> Bloomberg Desktop API on 127.0.0.1:8194
```

The same package also supports a local mode where the agent runs directly on
the Bloomberg workstation and calls `127.0.0.1:8787` without SSH.

## Status

- Current package version: `0.5.4`.
- Current public test expectation: run `python scripts/run_pytest.py`; the
  exact pytest count changes as coverage evolves.
- Primary agent interface: MCP stdio server, `bbg-mcp`.
- Primary manual interface: CLI, `bbg`.
- Primary runtime server: Windows `.NET` server, `bbg2pc-server.exe`.
- Default server bind address: `127.0.0.1`.

## What You Can Do

- Run BDP/reference data requests.
- Run BDH/historical data requests.
- Run BDS/bulk data requests.
- Use xbbg-style compatibility tools for common workflows.
- Request intraday bars and intraday ticks.
- Stream bounded realtime market data through SSE and MCP.
- Call generic Bloomberg service/request payloads.
- Discover service hints and schema information.
- Inspect machine-readable MCP tool coverage with catalog tools.
- Request compact records output with optional time-contract metadata.
- Review cache freshness metadata before relying on reused payloads.
- Use first-class MCP tools from coding agents.
- Use P1 workflow wrappers for security master, FX history,
  futures chains, option chains, portfolio payloads, and news search.
- Use an SSH tunnel so the bridge stays bound to localhost.
- Install the Windows server as a scheduled task.
- Keep multiple client profiles with `BBG_PROFILE`.

## Security Model

The bridge intentionally uses three layers:

- Bloomberg Desktop API stays local to the Bloomberg workstation.
- `bbg2pc-server.exe` should bind to `127.0.0.1`, not a public interface.
- Remote clients should reach the server through SSH local port forwarding.

Keep these rules:

- Do not expose port `8787` publicly.
- Do not commit `BBG_API_TOKEN`.
- Do not commit `client.env`, `server.env`, logs, private keys, or build output.
- Use separate private deployment notes for real hostnames, usernames, tokens,
  and machine paths.
- Before publishing a fork or changing repository visibility, audit git history
  for secrets and private deployment details.
- Treat Bloomberg response payloads as licensed data. Do not log, publish, or
  commit raw payloads unless your license and workflow explicitly allow it.

For public network access, do not expose the bridge or MCP HTTP endpoint
directly. Use a gateway with TLS, authentication, authorization, rate limits,
and log redaction. See [Public Gateway Deployment](docs/deployment/public-gateway.md).
For changing repository visibility or creating a public fork, see
[Public Release Procedure](docs/deployment/public-release.md).

## Data Semantics

Bloomberg prices, returns, timestamps, and asset-class conventions are easy to
misuse if an agent treats every field as a generic number. `bbg-2pc` exposes
explicit adjustment policies, total-return helpers, corporate-action audit
tools, timezone/session labels, and asset-class caveats in tool metadata.

Read [Financial Data Semantics](docs/financial-data-semantics.md) before using
historical prices for returns, backtests, fund analysis, futures rolls, bond
analytics, FX conversion, option workflows, or intraday session alignment.
For a coverage review against other Bloomberg Python/MCP projects, read
[Bloomberg Coverage Comparison](docs/bloomberg-coverage-comparison.md).
For the MCP coverage and completeness plan, read
[Bloomberg MCP Completeness Plan](docs/bloomberg-mcp-completeness-plan.md).

## Requirements

Bloomberg workstation:

- Windows with Bloomberg Terminal installed and logged in.
- Bloomberg Desktop API available on `127.0.0.1:8194`.
- Bloomberg .NET API assembly at the standard Bloomberg install path.
- Windows .NET Framework C# compiler available at the standard Windows path.
- PowerShell.
- Python 3.10+ if you also want to run CLI/tests locally on the workstation.

Client machine:

- Python 3.10+.
- OpenSSH client.
- SSH access to the Bloomberg workstation.
- Network path to the workstation over SSH.

Development and CI:

- `pytest` is bootstrapped by `scripts/run_pytest.py` when needed.
- `python -m build` is used for package artifact smoke checks.

## Repository Layout

```text
bbg2pc/
  BloombergBridgeServer.cs      Windows .NET production server
  MarketDataHub.cs              realtime market-data support
  cli.py                        top-level CLI
  cli_client.py                 remote/local client CLI commands
  cli_config.py                 init/config command implementation
  cli_runtime.py                version/smoke/token/install commands
  config.py                     private env/profile loading
  client.py                     Python HTTP client SDK
  usage_guard.py                local cache, usage ledger, workflow-review guard
  http_server.py                Python fallback HTTP server
  mcp_server.py                 MCP stdio tools server
  service.py                    Python fallback Bloomberg helpers
  tunnel.py                     SSH tunnel helper
examples/
  example MCP, CLI, SDK, PowerShell, and profile snippets
docs/
  deployment, public release, and financial data guides
scripts/
  Windows build/install/start/verify helpers and pytest runner
tests/
  offline unit tests for SDK, CLI, config, HTTP API, MCP, service, tunnel
```

## Quickstart: Another Bloomberg Terminal PC

Use this path when the new computer itself has Bloomberg Terminal installed,
logged in, and available through the Bloomberg Desktop API. The agent and MCP
server run on the same Windows computer, so no SSH tunnel is needed.

```powershell
git clone https://github.com/sishuoliu/bbg-2pc-public.git
cd bbg-2pc-mcp

py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .

.\.venv\Scripts\bbg.exe init server-env --path build\runtime\server.env
.\.venv\Scripts\bbg.exe install windows-task --env-file build\runtime\server.env --build --start-now

.\.venv\Scripts\bbg.exe init local-client --from-server-env build\runtime\server.env --base-url http://127.0.0.1:8787
.\.venv\Scripts\bbg.exe deployment status --json --live
```

If Python is already available, the one-command workstation bootstrap performs
the same local setup path, including venv creation, package install, server env
generation, server build, Scheduled Task install, local client config, and live
deployment status:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\bootstrap_bloomberg_workstation.ps1
```

On a fresh Windows machine where Python is missing but `winget` is available,
allow the bootstrap to install Python first:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\bootstrap_bloomberg_workstation.ps1 -InstallMissingPython
```

Success means `deployment status --json --live` reports `ok: true` and
`desktopApiConnected: true`. The MCP command for the local agent is:

```powershell
.\.venv\Scripts\bbg-mcp.exe
```

Do not print, paste, or commit the generated token. It stays in
`build\runtime\server.env` for the local server and in the private client config
created by `init local-client`.

An agent can follow the quickstart directly. Give it this instruction:

```text
Clone https://github.com/sishuoliu/bbg-2pc-public and follow README section "Quickstart: Another Bloomberg Terminal PC". Do not print or expose BBG_API_TOKEN. Report success only if bbg deployment status --json --live returns ok=true and desktopApiConnected=true.
```

## Installation On The Bloomberg Workstation

Clone and install the Python package:

```powershell
git clone https://github.com/sishuoliu/bbg-2pc-public.git
cd bbg-2pc-mcp
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\bbg.exe version
```

The shortest setup path is one install command. If
`build\runtime\server.env` does not exist, this creates it with a private
generated token, builds the server, installs the Windows Scheduled Task, and
starts it:

```powershell
.\.venv\Scripts\bbg.exe install windows-task --build --start-now
```

Install the optional watchdog task after the server task is working. It checks
local bridge and Desktop API health and restarts the server scheduled task after
repeated failures:

```powershell
.\.venv\Scripts\bbg.exe install watchdog --start-now
```

If Windows denies scheduled-task creation in a non-elevated session, use the
Startup folder fallback:

```powershell
.\.venv\Scripts\bbg.exe install watchdog --startup-folder --start-now
```

Update an existing Bloomberg workstation checkout and rebuild/reinstall the scheduled task:

```powershell
.\.venv\Scripts\bbg.exe update server
.\.venv\Scripts\bbg.exe update server --verify-runtime
```

Remove the watchdog if you want manual-only recovery:

```powershell
.\.venv\Scripts\bbg.exe uninstall watchdog --stop
```

Deprecated startup-folder helpers are intentionally not the preferred path.
They can expose tokens in command lines or bind more broadly than a private SSH
tunnel setup needs. Use the scheduled-task installer above.

You can also generate only the server env file. This creates a private token and
stores it in `build\runtime\server.env`:

```powershell
.\.venv\Scripts\bbg.exe init server-env
```

Prefer generated private env files over printing or passing tokens in command
arguments. If recovery requires manually copying a token, use a private
terminal and avoid saving it in shell history, logs, issue reports, or chat
transcripts.

Build the Windows server:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build_bloomberg_api_server.ps1 -Configuration Release
```

Start the server in the foreground for a first smoke test:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_bloomberg_api_server_from_env.ps1
```

In a second PowerShell window, check liveness:

```powershell
Invoke-RestMethod http://127.0.0.1:8787/healthz
```

Install the persistent scheduled task after the foreground server works:

```powershell
.\.venv\Scripts\bbg.exe install windows-task --start-now
```

If you want the installer to build before installing:

```powershell
.\.venv\Scripts\bbg.exe install windows-task --build --start-now
```

Equivalent direct PowerShell installer:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install_bloomberg_api_scheduled_task.ps1 -StartNow
```

The scheduled task should start `bbg2pc-server.exe` from `build\Release` and
keep logs under `build\runtime\logs`.

## Installation On A Remote Client

Clone and install:

```bash
git clone https://github.com/sishuoliu/bbg-2pc-public.git
cd bbg-2pc-mcp
python3 -m venv .venv
.venv/bin/python -m pip install -e .
```

Optional user-level command links:

```bash
mkdir -p ~/.local/bin
ln -sfn "$PWD/.venv/bin/bbg" ~/.local/bin/bbg
ln -sfn "$PWD/.venv/bin/bbg2pc" ~/.local/bin/bbg2pc
ln -sfn "$PWD/.venv/bin/bbg-mcp" ~/.local/bin/bbg-mcp
ln -sfn "$PWD/.venv/bin/bbg2pc-mcp" ~/.local/bin/bbg2pc-mcp
```

Verify SSH access to the Bloomberg workstation:

```bash
ssh <bloomberg-workstation-alias> hostname
```

Create client config using an SSH alias. This reads the token from the
workstation over SSH and writes it to the local private client config without
printing it:

```bash
bbg init ssh-client \
  --ssh-target <bloomberg-workstation-alias> \
  --from-remote-server-env 'C:\path\to\bbg-2pc\build\runtime\server.env'
```

Create client config without an SSH alias:

```bash
bbg init ssh-client \
  --ssh-host <bloomberg-workstation-hostname> \
  --ssh-user <windows-ssh-user> \
  --ssh-port 22 \
  --identity-file ~/.ssh/id_ed25519 \
  --from-remote-server-env 'C:\path\to\bbg-2pc\build\runtime\server.env'
```

If SSH cannot read the server env, write the token directly into the private
client env file with a local editor. Avoid command-line token arguments because
they can be captured in shell history and process lists.

Inspect config without printing secrets:

```bash
bbg config paths
bbg config show
bbg config doctor
```

Run a live client check:

```bash
bbg config doctor --live
```

Run a data smoke test:

```bash
bbg home health
bbg home bdp "AAPL US Equity" "PX_LAST"
```

## Local Agent On The Bloomberg Workstation

If an agent runs on the Bloomberg workstation itself, do not use SSH. Create a
local client config that points directly at the local bridge:

```powershell
.\.venv\Scripts\bbg.exe init local-client --from-server-env build\runtime\server.env
.\.venv\Scripts\bbg.exe config doctor --live
```

If the server env cannot be read, edit the private client env file directly on
the workstation. Avoid command-line token arguments because they can be
captured in shell history and process lists.

For local MCP usage:

```powershell
.\.venv\Scripts\bbg-mcp.exe
```

## Private Config Files

Default client config locations:

- Linux/macOS: `~/.config/bbg-2pc/client.env`
- Windows: `%APPDATA%\bbg-2pc\client.env`
- Repo-local override: `.bbg2pc/client.env`
- Explicit override: `BBG_CLIENT_ENV=/path/to/client.env`

Default server config location on the Bloomberg workstation:

```text
build/runtime/server.env
```

Minimum remote client config:

```text
# Private file contents, not shell commands.
BBG_API_BASE_URL=http://127.0.0.1:18787
BBG_API_TOKEN=<same-token-as-server>
BBG_SSH_TARGET=<bloomberg-workstation-alias>
BBG_TUNNEL_LOCAL_HOST=127.0.0.1
BBG_TUNNEL_LOCAL_PORT=18787
BBG_TUNNEL_REMOTE_HOST=127.0.0.1
BBG_TUNNEL_REMOTE_PORT=8787
```

Minimum local client config:

```text
# Private file contents, not shell commands.
BBG_API_BASE_URL=http://127.0.0.1:8787
BBG_API_TOKEN=<same-token-as-server>
BBG_NO_TUNNEL=1
```

Minimum server config:

```text
# Private file contents, not shell commands.
BBG_API_LISTEN_HOST=127.0.0.1
BBG_API_PORT=8787
BBG_API_TOKEN=<shared-secret-token>
BBG_API_REQUEST_TIMEOUT_SECONDS=300
BBG_API_MAX_BODY_BYTES=16777216
```

## Profiles

Profiles let one checkout switch between multiple client configs.

Create a profile:

```bash
bbg init ssh-client \
  --profile research \
  --ssh-target <bloomberg-workstation-alias> \
  --from-remote-server-env 'C:\path\to\bbg-2pc\build\runtime\server.env'
```

Use the profile:

```bash
BBG_PROFILE=research bbg config doctor --live
BBG_PROFILE=research bbg home health
bbg-mcp --profile research
```

Config precedence:

1. Explicit `BBG_CLIENT_ENV` or `BBG2PC_CLIENT_ENV`.
2. Default user config.
3. Repo-local `.bbg2pc/client.env`.
4. Profile config when `BBG_PROFILE` is set.
5. Direct process environment variables such as `BBG_API_TOKEN`; avoid this
   for real tokens unless the process environment is private and short-lived.

Use `bbg config paths` to see the exact files considered on the current
machine.

## CLI Usage

Print runtime metadata:

```bash
bbg version
bbg version --plain
```

Generate a token:

```bash
bbg token --plain
```

Run install smoke checks:

```bash
bbg smoke
bbg smoke --live
```

Print local runtime capability gates, including whether BQL is disabled and why:

```bash
bbg runtime-capabilities
```

Print a deployment manifest:

```bash
bbg deployment status --json
bbg deployment status --json --live
bbg deployment status --json --write ~/.config/bbg-2pc/deployment-status.json
```

Write a redacted live verification matrix. This records commands and expected
signals, not raw Bloomberg payloads:

```bash
bbg verify live-matrix --write .runtime_local/verify/live-matrix.json
bbg verify live-matrix --live --write .runtime_local/verify/live-matrix-live.json
```

Write a redacted Bloomberg workflow-review escalation packet:

```bash
bbg support workflow-review --write .runtime_local/support/workflow-review.json
```

Update an existing client checkout from GitHub. This workflow defaults to
branch `main`:

```bash
bbg update client
bbg update client --live
bbg update client --live --register-codex-mcp
bbg update client --register-codex-mcp --register-only
bbg update client --branch main
```

The update command refuses to run on a dirty git worktree unless
`--allow-dirty` is passed. It fast-forwards the checkout, reinstalls the package
with `pip install -e .`, and runs smoke checks. It does not read or rewrite
private tokens. When `--live` is used, the update smoke uses a temporary free
local tunnel port if the configured port is occupied by a non-bridge listener.
Use `--local-port`, `--profile`, or `--client-env` to make that live smoke
explicit.

Print the SSH command that would be used:

```bash
bbg home ssh-command
```

Open a foreground tunnel:

```bash
bbg home tunnel
```

Run common data requests:

```bash
bbg home health
bbg home bdp "AAPL US Equity" "PX_LAST"
bbg home bdh "AAPL US Equity" "PX_LAST" --start 2026-01-01 --end 2026-01-31 --adjustment split_and_dividend
bbg home bds "SPX Index" "INDX_MEMBERS"
bbg home bars "AAPL US Equity" --start 2026-04-24T09:30:00 --end 2026-04-24T16:00:00
bbg home ticks "AAPL US Equity" "TRADE" --start 2026-04-24T09:30:00 --end 2026-04-24T16:00:00
bbg home index-members "SPX Index"
bbg home etf-holdings "SPY US Equity"
bbg home chain "ES1 Index" --field FUT_CHAIN
bbg home bond-analytics "US91282CKV27 Govt"
```

For historical equity, ETF, and fund prices, choose the corporate-action
adjustment explicitly. `bbg_bdh`/`bbg home bdh` accepts `raw`, `split`,
`split_and_dividend`, or `terminal_default`; omitting it preserves Bloomberg's
default behavior but reports it as `bloomberg_default_unspecified`. Do not use
unqualified raw `PX_LAST` for long-horizon returns or backtests; prefer an
explicit adjustment policy or Bloomberg total-return fields. The MCP tool
requires this policy for common price-field history longer than 31 days.
For agents, prefer `bbg_price_history` when the user asks for adjusted price
history and `bbg_total_return_history` when the user asks for performance or
total return. The total-return helper uses Bloomberg total-return fields and
its default fields come from a static candidate table. It inspects the BDH
response for field/security exceptions, empty rows, missing fields, and all-null
values. Custom total-return fields require explicit opt-in after field
discovery.

Adjustment metadata is currently from static request-element mappings unless
`schema_verified: true` explicitly says a live Bloomberg schema/introspection
check happened. `schema_verified: false` with
`verification_method: static_mapping_unverified` is an audit caveat, not a data
failure.

MCP first-class data tools include top-level `data_semantics` metadata. This
covers BDP/BDS, historical, total-return, dividend, turnover, corporate-action
audit, BEQS, earnings, BSRCH, index members, ETF holdings, chains, bond
analytics, intraday tools, and workflow wrappers. Existing
helper metadata such as `history_helper` remains for compatibility.

The P1 wrapper set is intentionally conservative. `bbg_security_master`,
`bbg_fx_history`, and `bbg_futures_chain` are semantic wrappers over the same
BDP/BDH/BDS bridge paths. `bbg_option_chain` requires an explicit
Bloomberg chain or bulk field; do not assume the bridge chooses a default
option-chain field for every runtime. `bbg_portfolio_data` and
`bbg_news_search` are generic request pass-through helpers with convenience
metadata, not normalized portfolio analytics or news APIs. Validate
portfolio/news request payloads with schema tools before live use when the
local Bloomberg runtime exposes enough schema detail.

P2 workflow wrappers add discoverable entry points for common agent tasks:
`bbg_market_snapshot`, `bbg_fx_snapshot`, `bbg_index_constituents`,
`bbg_bond_terms`, `bbg_option_contract_snapshot`,
`bbg_futures_contracts`, and `bbg_bond_cashflows`. These reuse existing
BDP/BDS paths and attach stronger caveats for quote freshness, FX pair
orientation, index membership, bond conventions, option contract terms,
futures chain semantics, and caller-selected bond cashflow fields. They do not
add financial transformations such as currency conversion, active or continuous
futures selection, futures roll or roll-adjusted price construction,
clean/dirty bond conversion, discounting, accrued-interest, yield, P&L,
reinvestment, or Greek normalization.

`bbg_futures_contracts` is a conservative workflow wrapper for chain reference
data and optional explicit contract metadata fields. It does not choose active
contracts, build continuous series, calculate rolls, or produce roll-adjusted
prices. `bbg_bond_cashflows` retrieves a caller-provided Bloomberg BDS field
for a bond cashflow schedule; it does not discount cashflows, calculate accrued
interest or yield, compute P&L, or model reinvestment.

Corporate-action audit output includes tolerance, ratio-delta, and cash-delta
diagnostics to help compare raw and adjusted price paths. Adjustment metadata
also labels applicability so callers can distinguish policies intended for
price-history adjustment from policies that are descriptive or not applicable
to a given field/workflow.

For compact table-like CLI output, data commands such as `bdp`, `bdh`,
`price-history`, `total-return-history`, `bds`, `index-members`,
`etf-holdings`, `chain`, and `bond-analytics` accept
`--output-format records`. Reference helper commands such as `index-members`,
`etf-holdings`, `chain`, and `bond-analytics` also accept repeated
`--override FIELD=VALUE` arguments for Bloomberg request overrides.

By default, data commands use a persistent local cache. Repeat calls with the
same arguments return the stored response without calling Bloomberg again while
the local freshness policy still considers that entry usable. Use `--update`
when you want to force a fresh Bloomberg request and replace the cached
response:

```bash
bbg home bdp "AAPL US Equity" "PX_LAST"
bbg home bdp "AAPL US Equity" "PX_LAST" --update
```

MCP/SDK responses include `bbg2pc_cache` metadata when the guarded client can
determine it. `source: live` means a Bloomberg request was made, `source: exact`
means an exact cached payload was reused, and sources such as `bdp_cell`,
`bdh_range`, or `bds_snapshot` are synthesized cache responses. For
audit-sensitive work, require `raw_complete: true`.
The same metadata can include a `freshness` object with the cacheability policy,
maximum age, reason, caveats, and volatile fields used to classify the request.
For cache hits, `fresh`, `age_seconds`, `created_at`, and `expires_at` are
included when the local cache entry has timestamps. By default, stale entries
are treated as misses and the guarded client calls Bloomberg again; if an
operator explicitly enables stale-cache serving, `stale_hit_served: true` marks
that response. Freshness metadata is an audit label for local cache reuse; it
does not prove that the market state has not changed after the payload was
created.

Inspect available Bloomberg service helpers:

```bash
bbg home services
bbg home capabilities --service //blp/refdata
bbg home schema --service //blp/refdata
bbg home template --service //blp/refdata --request-type ReferenceDataRequest
```

Run a generic request from JSON:

```bash
bbg home request \
  --service //blp/refdata \
  --type ReferenceDataRequest \
  --payload '{
    "securities": ["AAPL US Equity"],
    "fields": ["PX_LAST"]
  }'
```

The `--payload` argument accepts a JSON string, `@file` path, or `-` for stdin:

```bash
cat > request.json <<'JSON'
{
  "securities": ["AAPL US Equity"],
  "fields": ["PX_LAST"]
}
JSON

bbg home request \
  --service //blp/refdata \
  --type ReferenceDataRequest \
  --payload @request.json
```

The generic Python SDK method takes the same shape:

```json
{
  "service": "//blp/refdata",
  "request_type": "ReferenceDataRequest",
  "payload": {
    "securities": ["AAPL US Equity"],
    "fields": ["PX_LAST"]
  }
}
```

Stream bounded realtime market data:

```bash
bbg home watch "AAPL US Equity" "BID,ASK" --max-events 10
```

Use `bbg home <command> --help` for exact command-specific options.

## Local Cache And Usage Guard

The CLI and MCP server wrap the HTTP client with a local guard layer. It is
designed for agent workflows where repeated prompts often ask for the same data.

Cached by default:

- `bdp`, `bdh`, `bds`
- `bars`, `ticks`
- `index-members`, `etf-holdings`, `chain`, `bond-analytics`
- `services`, `capabilities`, `schema`, `template`
- generic `request`

Not cached:

- `health`, `status`, `reset`
- realtime `watch` streams

Cache behavior:

- Cache files are persistent, but default reads enforce local freshness policy
  and refetch stale data.
- CLI refresh: pass `--update`.
- MCP refresh: pass `"update": true` to supported tools.
- Disable cache: set `BBG_CACHE=0`.
- Set a hard TTL: set `BBG_CACHE_TTL_SECONDS=<seconds>`. `0` means no file TTL,
  but freshness policy can still reject stale reads.
- Serve stale cache only when you explicitly accept that risk: set
  `BBG2PC_SERVE_STALE_CACHE=1`.
- Override state directory: set `BBG2PC_STATE_DIR=/path/to/state`.
- Tune large-request guard: set `BBG2PC_MAX_REQUEST_UNITS=<units>`.
- Disable large-request guard: set `BBG2PC_BUDGET_GUARD=0`.
- Cache metadata can include `freshness`, `fresh`, `age_seconds`,
  `created_at`, `expires_at`, `serve_stale_cache`, and `stale_hit_served`.
  Treat these as local cache provenance and freshness labels, not as a
  Bloomberg guarantee that a value cannot have changed.

State files are under the user config directory by default:

- Linux/macOS: `~/.config/bbg-2pc/state/`
- Windows: `%APPDATA%\bbg-2pc\state\`

The usage ledger is stored as JSON Lines in `usage.jsonl`. It records operation
name, request hash, estimated hit count, cache hit status, and a short request
summary. It does not store API tokens.

If Bloomberg returns `WORKFLOW_REVIEW_NEEDED`, the guard records a short-lived
block for that exact request fingerprint so agents do not retry into the same
Bloomberg workflow review. Tune it with `BBG_WORKFLOW_BLOCK_SECONDS`; disable it
with `BBG_USAGE_GUARD=0`.

If a request is estimated to be too large, the MCP tool returns a budget error
with a `confirm_token`. Re-run the same request with `budget_confirm` set to
that token only when the large Bloomberg request is intentional. Cache hits do
not count against this local preflight guard.

## Python SDK

Direct local or already-tunneled use with private env config:

```python
from bbg2pc import BloombergHttpClient

client = BloombergHttpClient.from_env()

print(client.health())
print(client.bdp(["AAPL US Equity"], ["PX_LAST"]))
```

The raw Python SDK does not cache. Use `GuardedBloombergClient` when you want
the same cache and workflow-review behavior as CLI/MCP:

```python
from bbg2pc import BloombergHttpClient, GuardedBloombergClient

client = GuardedBloombergClient(
    BloombergHttpClient.from_env()
)

print(client.bdp(["AAPL US Equity"], ["PX_LAST"]))
print(client.bdp(["AAPL US Equity"], ["PX_LAST"], update=True))
```

Environment-driven use:

```python
from bbg2pc import BloombergHttpClient

client = BloombergHttpClient.from_env()
print(client.bdh(["AAPL US Equity"], ["PX_LAST"], "2026-01-01", "2026-01-31"))
```

SSE stream use:

```python
from bbg2pc import BloombergHttpClient

client = BloombergHttpClient.from_env()
for event in client.stream_mktdata(
    securities=["AAPL US Equity"],
    fields=["BID", "ASK"],
    max_events=10,
    timeout_seconds=30,
):
    print(event)
```

## MCP Server

Start the stdio server:

```bash
bbg-mcp
```

Start with a profile:

```bash
bbg-mcp --profile research
```

Generate an MCP client config snippet:

```bash
bbg init mcp-config
bbg init mcp-config --profile research
```

Example MCP client config:

```json
{
  "mcpServers": {
    "bbg-2pc": {
      "command": "bbg-mcp"
    }
  }
}
```

If the client cannot resolve `bbg-mcp`, use the absolute path to the installed
entrypoint.

Optional Streamable HTTP MCP transport is available through the `http` extra.
Stdio remains the default; HTTP must be explicitly enabled and binds to
`127.0.0.1` by default:

```bash
python -m pip install -e ".[http]"
bbg-mcp --transport streamable-http --host 127.0.0.1 --port 8000
```

Equivalent dedicated entrypoint:

```bash
bbg-mcp-http --host 127.0.0.1 --port 8000
```

The endpoint is `http://127.0.0.1:8000/mcp` unless `--path` is changed.
Non-localhost binds are rejected unless `--allow-remote-http-bind` is passed
with explicit `--http-allowed-host` and `--http-allowed-origin` values. Do not
expose the HTTP MCP endpoint directly to public or LAN clients; remote agents
should continue to use SSH local forwarding or an equivalent private tunnel.
For internet-facing deployments, put the endpoint behind a gateway as described
in [Public Gateway Deployment](docs/deployment/public-gateway.md).

Available MCP tools:

- `bbg_health`
- `bbg_runtime_capabilities`
- `bbg_tool_catalog`
- `bbg_coverage`
- `bbg_bdp`
- `bbg_bdh`
- `bbg_price_history`
- `bbg_corporate_action_audit`
- `bbg_total_return_history`
- `bbg_bds`
- `bbg_security_master`
- `bbg_market_snapshot`
- `bbg_fx_snapshot`
- `bbg_fx_history`
- `bbg_dividend`
- `bbg_turnover`
- `bbg_beqs`
- `bbg_earning`
- `bbg_bsrch`
- `bbg_index_constituents`
- `bbg_futures_chain`
- `bbg_futures_contracts`
- `bbg_option_chain`
- `bbg_option_contract_snapshot`
- `bbg_portfolio_data`
- `bbg_news_search`
- `bbg_intraday_bars`
- `bbg_bdib`
- `bbg_intraday_ticks`
- `bbg_bdtick`
- `bbg_index_members`
- `bbg_etf_holdings`
- `bbg_chain`
- `bbg_bond_terms`
- `bbg_bond_cashflows`
- `bbg_bond_analytics`
- `bbg_services`
- `bbg_capabilities`
- `bbg_schema`
- `bbg_field_search`
- `bbg_field_info`
- `bbg_instrument_lookup`
- `bbg_request_template`
- `bbg_request_validate`
- `bbg_request`
- `bbg_cache_preflight`
- `bbg_usage_summary`
- `bbg_mktdata_status`
- `bbg_mktdata_reset`
- `bbg_watch`
- `bbg_result_get`

Most non-realtime data tools accept `update: true` to bypass local cache and
refresh Bloomberg data. Realtime `bbg_watch` is never cached.

`bbg_tool_catalog` returns the machine-readable coverage registry. The
`bbg_coverage` tool is an alias for the same registry and can be filtered by
tool name, status, category, or coverage level. Use this registry together with
`bbg_runtime_capabilities` before making claims about local Bloomberg coverage,
BQL availability, or whether a workflow is semantic, schema-backed, generic, or
disabled.

Compatibility tools such as `bbg_bdib`, `bbg_bdtick`, `bbg_dividend`,
`bbg_turnover`, `bbg_beqs`, `bbg_earning`, and `bbg_bsrch` are provided for
users familiar with `xbbg`/Excel-style Bloomberg workflows. They are wrappers
over the same guarded bridge and include metadata describing the underlying
BDH/BDS/raw request path. Some schema-backed tools require live Desktop API
verification because Bloomberg request shapes can vary by runtime and
entitlement.

Use semantic tools before generic `bbg_request`. For expert Bloomberg requests
that are not covered by wrappers, inspect live availability with
`bbg_capabilities`, inspect the request shape with `bbg_schema`, generate a
skeleton with `bbg_request_template`, validate the filled JSON payload with
`bbg_request_validate`, then send with `bbg_request`. Template and validation
create no Bloomberg data request; validation creates and populates the local
Desktop API request but does not send it to Bloomberg, and checks required/min/max
request elements when Bloomberg Desktop API exposes the request definition.
Generic `bbg_request` is an expert escape hatch: it does not apply the
price-history adjustment guardrails or `data_semantics` labels that the
first-class semantic tools provide.

For machine-readable provenance and error origin details, pass
`response_format: envelope_v1` in MCP tool arguments. The returned
`bbg2pc.response.v1` envelope contains `ok`, `data`, `issues`, `error`, and
`meta`. Default MCP output keeps the legacy `structuredContent` shape for older
agents; tool errors also include `bbg2pc_envelope` when possible.

For compact table-like output, pass `output_format: records`. This keeps the
raw structured payload and adds a `records` array for BDP/BDH/BDS-style
results, including common raw Bloomberg `messages.securityData.fieldData`
payloads from the bridge. Where supported, pass
`output_format: records_with_time_contract`; this adds
`record_time_contracts` alongside `records`. Those annotations classify
date/timestamp-looking fields and attach
granularity, timezone, calendar, and session labels when known. They do not
mutate source values, perform timezone conversion, or treat date-only
historical rows as UTC-midnight timestamps. For timezone-aware intraday
timestamps, the annotation can include both `timestamp_utc` and an optional
`timestamp_user` display label when `user_timezone` or `display_timezone` is
provided.

Large MCP results are stored locally without truncation and returned as a
`result_handle` plus a preview. Use `bbg_result_get` with that handle to
retrieve the exact JSON payload.

`bbg_watch` returns a slim event view by default: requested fields plus required
metadata. Pass `include_raw: true` to return raw SSE envelopes, or
`include_status: true` to include heartbeat/status/complete events.

Manual MCP smoke:

```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"smoke","version":"1"}}}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
  | bbg-mcp
```

## Testing

Run all offline tests:

```bash
python scripts/run_pytest.py
```

A successful run should finish with pytest's summary for the current suite. Do
not pin a fixed test count in public docs; it changes as tests are added or
split.

Run install smoke:

```bash
bbg smoke
```

Run live bridge and Bloomberg Desktop API smoke:

```bash
bbg smoke --live
```

Run Windows runtime verification on the Bloomberg workstation:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\verify_runtime.ps1
```

Build package artifacts:

```bash
python -m pip install build
python -m build
```

## Release Readiness

Use `RELEASE_CHECKLIST.md` before publishing a private or public release.
For a public repository, prefer a fresh public repo with clean history; do not
make a private repository public until history scanning and secret rotation
checks are complete.

Minimum private release checks:

- `git status --short --branch` is clean on the authoritative machine.
- Full offline tests pass.
- CI passes on GitHub.
- `bbg smoke` passes.
- `bbg smoke --live` passes on a configured Bloomberg deployment.
- README, changelog, and package version are current.
- No real tokens, private keys, env files, logs, or generated build outputs are
  accidentally staged.

Additional public release checks:

- Remove private handoff files, deployment notes, hostnames, usernames, and
  machine paths.
- Audit git history for secrets before changing repository visibility.
- Publish from a scrubbed history or fresh repository when private details ever
  appeared in commits.
- Dry-run a clean-tree export with
  `python scripts/dry_run_public_export.py .runtime_local/public-export-dry-run --force --release-safety`.
- Update `pyproject.toml` package URLs and README clone commands to the final
  public repository URL.
- Keep only generic examples in public docs.
- Confirm Bloomberg licensing and entitlement constraints are documented.
- Confirm package metadata, license, CI, and security guidance are complete.

## Troubleshooting

`bbg home health` times out:

- Check the Bloomberg workstation server is running on `127.0.0.1:8787`.
- Check SSH to the workstation: `ssh <bloomberg-workstation-alias> hostname`.
- Check local port `18787` is not already occupied.
- Run `bbg home ssh-command` and inspect the tunnel command.

`/healthz` works but `/api/v1/health` fails:

- `/healthz` only checks bridge process liveness.
- `/api/v1/health` checks Bloomberg Desktop API readiness and requires auth.
- Confirm Bloomberg Terminal is open and logged in.
- Confirm Desktop API is enabled and reachable on `127.0.0.1:8194`.
- Confirm the client token matches the server token.
- See [Bloomberg Desktop API Troubleshooting](docs/deployment/desktop-api-troubleshooting.md).

Authentication fails:

- Compare the client `BBG_API_TOKEN` with the server `BBG_API_TOKEN`.
- Use `bbg config show`; it redacts secrets but confirms loaded paths.
- Regenerate config with `bbg init ssh-client` or `bbg init local-client`.

MCP client shows no tools:

- Run `bbg-mcp` manually with the `tools/list` smoke request.
- Use an absolute path in the MCP client config.
- Confirm the package was installed after CLI entrypoint changes.
- Check `BBG_PROFILE` or pass `bbg-mcp --profile <name>`.

Bloomberg returns `WORKFLOW_REVIEW_NEEDED` or entitlement errors:

- The bridge reached Bloomberg successfully.
- Resolve the workflow/compliance prompt in Bloomberg Terminal, or choose a
  security/field that the account is entitled to access.
- Preserve the full Bloomberg `responseError` when debugging.

Windows Scheduled Task does not stay running:

- Inspect `build\runtime\logs`.
- Reinstall with `bbg install windows-task --start-now`.
- Confirm `build\Release\bbg2pc-server.exe` exists.
- Confirm `build\runtime\server.env` exists and contains a token.

## Notes For Private Deployments

Keep private deployment details in separate handoff files or a private
operations repo. Those notes may include real paths, SSH aliases, task names,
and validation timestamps. Do not include them in public release docs.
