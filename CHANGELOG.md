# Changelog

## Unreleased

- Added P2 workflow MCP wrappers for market snapshots, FX snapshots, index
  constituents, bond terms, and option contract snapshots, all reusing existing
  BDP/BDS paths with explicit semantic caveats.
- Added conservative P2 workflow MCP wrappers for futures contracts and bond
  cashflows. Futures contracts only cover chain reference data plus optional
  explicit contract metadata fields, not active/continuous/roll/roll-adjusted
  price logic; bond cashflows only retrieve caller-provided BDS cashflow
  schedules, not discounting, accrued, yield, P&L, or reinvestment analytics.
- Added corporate-actions audit diagnostics for tolerance, ratio delta, and
  cash delta, plus adjustment applicability metadata.
- Added `scripts/dry_run_public_export.py` to rehearse clean-history public
  exports from the tracked tree and optionally rewrite repository metadata.
- Added a two-layer time contract label for `user_timezone`/`display_timezone`,
  deriving `timestamp_user` beside `timestamp_utc` without mutating raw
  Bloomberg payloads.
- Added the Windows `tzdata` runtime dependency so IANA display timezones such
  as `Asia/Hong_Kong` are available for derived timestamp labels.
- Added machine-readable gated workflow metadata for BQL, BQR, BTA, technical
  analytics, and recipe helpers, plus catalog filters for gated and service
  queries.
- Fixed SSE parsing so the Python client flushes a final event when a stream
  closes without a trailing blank line.
- Preserved raw Bloomberg security/field exception context in `records` output
  when a security has empty `fieldData`.
- Made usage ledger summaries read only the requested tail of the JSONL ledger
  instead of loading the whole file.
- Added release safety scanning for the current tree and built package
  artifacts, with CI checks and release checklist wiring.
- Added records provenance metadata so tabular output does not flatten arbitrary
  error envelopes or non-tabular payloads into business records.
- Made local cache freshness enforceable by default; stale entries are refetched
  unless `BBG2PC_SERVE_STALE_CACHE=1` is explicitly set, and cache metadata now
  reports `stale_hit_served`.
- Added a legacy-compatible structured HTTP error contract for the Python
  fallback server, .NET bridge, and client SDK while keeping top-level
  `error` strings for older callers.
- Hardened public release documentation so example server env files bind to
  localhost by default and direct private-network client URLs are clearly
  marked advanced/unsupported.
- Reworked setup examples to prefer private client/server env files and
  `from-server-env` flows instead of printing or passing real tokens in shell
  commands.
- Replaced the stale fixed pytest count with command-based verification
  guidance and added a concrete GitHub Security Advisory reporting path.

## 0.5.4 - 2026-04-29

- Added public release procedure and Desktop API troubleshooting docs for the
  final private-to-public handoff.
- Removed obsolete private-only release notes and deprecated unsafe startup
  helper scripts from the public release tree.
- Expanded CI to include Python 3.13 on Windows and a Linux client/MCP-only
  test job.

## 0.5.3 - 2026-04-28

- Added CLI `--output-format raw|records` support for first-class data
  commands so manual CLI workflows can use the same records contract as MCP.
- Added CLI `--override FIELD=VALUE` support for index members, ETF holdings,
  chains, and bond analytics.
- Aligned CLI total-return history with the shared response quality check and
  `data_semantics` metadata used by MCP.
- Tightened raw discovery helper signatures so cache/budget guard arguments are
  not silently accepted where they do nothing.
- Rejected non-local HTTP binds when CORS is wildcard or empty, keeping
  explicit CORS policy mandatory before exposing the HTTP API beyond localhost.
- Hardened the .NET bridge against stale Bloomberg sessions by resetting and
  retrying once when `SendRequest` reports `Session Not Started`.
- Kept the .NET bridge process alive when a client disconnects while an error
  response is being written.

## 0.5.2 - 2026-04-28

- Added `data_semantics` metadata to first-class BDP/BDS-style data tools,
  including BDP, BDS, BEQS, earnings, BSRCH, index members, ETF holdings,
  chains, and bond analytics.
- Added semantic hint schema fields for reference/bulk data tools so callers can
  label asset class, currency, calendar, timezone, and session context.
- Added override pass-through for index members, ETF holdings, chains, and bond
  analytics.
- Improved `output_format=records` so it can flatten common raw Bloomberg
  `messages.securityData.fieldData` payloads as well as simplified `results`.
- Added a public Bloomberg coverage comparison against `blpapi-mcp`, `xbbg`,
  and `polars-bloomberg`, documenting why BQL/BQR/BTA remain deferred until
  runtime and entitlement gates are verified.

## 0.5.1 - 2026-04-28

- Removed private handoff and internal planning documents from the public
  release tree and ignored those paths for future public commits.
- Added public gateway deployment guidance that keeps internet exposure outside
  the core runtime and requires TLS/auth/rate limits/log redaction.
- Added financial data semantics metadata for historical, total-return,
  corporate-action, dividend, turnover, and intraday MCP tools, including
  adjustment policy, return policy, timezone/session labels, and asset-class
  caveats.
- Added a public financial data semantics guide covering price adjustments,
  total return, corporate-action audit, intraday timestamps, and multi-asset
  caveats.
- Bypassed system HTTP proxies for loopback bridge URLs by default so corporate
  proxy settings do not break `127.0.0.1` / `localhost` Bloomberg calls.
- Added `bbg init ssh-client --from-remote-server-env` so remote clients can
  import the server token over SSH without printing or manually entering it.
- Made `bbg install windows-task` create `build/runtime/server.env` with a
  generated token when the env file is missing, without putting the token on the
  child process command line.
- Made MCP tool schemas OpenAI-compatible by removing top-level `anyOf`
  combinators from published tool input schemas.
- Added live update-smoke port overrides and automatic local-port rebinding for
  `bbg update client --live`.
- Added `bbg update server` for workstation pull/build/reinstall/smoke workflows and
  `bbg update client --register-only` for MCP registration without git updates.
- Added optional Windows watchdog scheduled-task installer that restarts the
  server task after repeated bridge/Desktop API health failures.
- Added scheduled-task and watchdog log rotation.
- Deprecated unsafe legacy startup installers in favor of the env-file based
  Windows Scheduled Task path.
- Added structured MCP tool errors, summarized large MCP text payloads, field
  search/info and instrument lookup tools, and richer MCP parameter schemas.
- Included runtime PowerShell scripts and C# sources in package data for
  wheel-based helper discovery.
- Added persistent local cache and usage ledger for CLI/MCP non-realtime
  Bloomberg data calls.
- Added `--update` / `update: true` refresh semantics for cached data tools.
- Added a local retry guard for Bloomberg `WORKFLOW_REVIEW_NEEDED` responses.
- Revalidated remote-client/workstation live deployment after restarting the scheduled task.
- Split public setup documentation from private deployment handoff notes.
- Added a private/public GitHub release checklist.

## 0.5.0 - 2026-04-26

- Added `bbg version` for runtime/package metadata.
- Added `bbg smoke` for CI-safe install checks and `bbg smoke --live` for
  optional bridge/Bloomberg health verification.
- Centralized the package and MCP server version through `bbg2pc.version`.
- Added package metadata for release consumers.
- Added CI package build verification for sdist/wheel artifacts.

## 0.4.0 - 2026-04-26

- Added `bbg init server-env` / `bbg init local-server` for Bloomberg
  workstation server env generation with default random token creation.
- Added `bbg token` for explicit token generation.
- Added `bbg install windows-task` and `bbg uninstall windows-task` wrappers for
  the scheduled-task PowerShell scripts.
- Added `--profile` and `--client-env` options to both `bbg mcp` and `bbg-mcp`.
- Added `--from-server-env` to client initializers so local clients can reuse
  the server token without printing it.

## 0.3.0 - 2026-04-26

- Added `bbg init ssh-client`, `bbg init local-client`, and `bbg init
  mcp-config` to reduce fresh-machine setup.
- Added profile-aware client config through `BBG_PROFILE`.
- Added `bbg config paths`, `bbg config show`, and `bbg config doctor` for
  non-secret diagnostics and live health checks.
- Added initial agent setup notes for data-only workflows.

## 0.2.0 - 2026-04-26

- Added the Bloomberg Desktop API HTTP bridge expansion, including richer
  reference, historical, bulk, intraday, schema, and market-data paths.
- Added the home/client CLI with automatic SSH tunnel management.
- Added the MCP stdio server for agent tool access.
- Added Windows scheduled-task scripts for persistent server startup.
- Added pytest bootstrap support for restricted or embedded Python runtimes.
- Added agent setup docs and deployment examples for remote-client/workstation
  setup.
