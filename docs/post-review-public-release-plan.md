# Bloomberg MCP Post-Review Operations Plan

Last updated: 2026-04-29

## Review Inputs

- Claude Code CLI was present locally (`claude --version` returned `2.1.123`), but `claude --print` did not produce a usable review in this session and previously returned local auth failure. Do not treat this plan as Claude-reviewed until Claude auth is fixed and a fresh review is recorded here.
- Four Codex subagents completed read-only reviews covering Bloomberg semantics, install/CI, architecture, and security.
- Baseline before this plan: branch `main`, remote `origin https://github.com/sishuoliu/bbg-2pc-public.git`, working tree clean.

## Non-Negotiable Release Rules

- Do not flip the existing private repository to public. Public release must use a clean-history export or a freshly initialized public repository after current-tree, history, and artifact scans.
- Do not expose Bloomberg bridge or MCP HTTP directly to the public internet. Public access must sit behind an authenticated gateway with TLS, rate limits, logging policy, and Bloomberg licensing controls.
- Do not commit raw Bloomberg payloads, tokens, local env files, runtime logs, support bundles, or host-specific paths.
- Convenience wrappers must remain honest about Bloomberg entitlement/runtime variability. Any unverified field list must be labeled as a candidate, not as verified.
- Generic Desktop API access remains the coverage backstop. First-class tools are for discoverability and safer defaults, not for pretending every Bloomberg function has a fully standardized semantic model.

## Current Critical Findings

1. Windows runtime files such as `server.env` can be created with broad ACLs. This can expose or allow modification of bridge tokens on shared machines.
2. .NET bridge can bind to `0.0.0.0` or another non-local host without a hard opt-in guard equivalent to MCP HTTP.
3. MCP HTTP remote binding is protected by Host/Origin checks, but those are not authentication. Remote HTTP must either require bearer auth at the MCP layer or be explicitly restricted to authenticated gateways.
4. Python fallback HTTP, .NET HTTP, client behavior, and tests do not share one strict response/error contract.
5. Error responses expose raw exception text in several paths, including Python fallback, .NET bridge, SSE hub, and MCP error formatting.
6. `bbg_tool_catalog`/capability registry covers fewer tools than MCP exposes, so agents can get an incomplete picture of available functionality.
7. Total-return field metadata uses `verified_candidate` even when field-info verification was not performed.
8. Freshness metadata is currently advisory; cache serving does not consistently enforce freshness policy.
9. README/examples still over-emphasize CLI/shell token passing and include stale test-count text.
10. CI tests editable installs and builds artifacts, but does not smoke-test the built wheel/sdist or enforce secret/history/artifact scans.

## Architecture Decisions

- Prefer official or mature MCP HTTP transport libraries over hand-rolled SSE/HTTP protocol work. Any custom transport work must explicitly implement MCP initialization, sessions, tools/list, tools/call, errors, and safety boundaries.
- Standardize bridge HTTP around one envelope: success responses use `ok`, `endpoint`, and `data`; errors use stable `error.code`, `error.message`, `error.origin`, `error.retryable`, and optional redacted `request_id`/`details`.
- Keep `raw` Bloomberg payload access available, but every higher-level record/table response must carry provenance: source, cache state, freshness state, raw completeness, and adjustment/time policy.
- Treat timezone conversion as a presentation/user layer. Persist and exchange raw timestamps plus explicit `timestamp_utc` where a source timestamp is timezone-aware. User timezone rendering should be opt-in and visible.
- Treat financial adjustments as explicit policy. The MCP can provide safe wrappers, metadata, and defaults, but it should not silently rewrite prices without returning the adjustment policy and source fields used.

## P0 Tasks To Execute Now

### Task P0-A: Capability Catalog Parity

Description: Make `bbg_tool_catalog` cover every tool exposed by MCP `TOOLS`, including enabled wrappers, disabled/gated tools, diagnostics, and helper tools.

Acceptance criteria:
- Every `mcp_server.TOOLS[*].name` has a capability registry record.
- Tests compare registry tool names against MCP tool names and no longer rely on a stale fixed total.
- Records clearly distinguish semantic tools, pass-through wrappers, diagnostics, local/runtime tools, and gated/unimplemented tools.

Verification:
- `python scripts/run_pytest.py tests/test_capability_registry.py tests/test_mcp_server.py`

### Task P0-B: Field Verification Wording

Description: Stop calling unverified total-return fallback fields `verified_candidate`.

Acceptance criteria:
- If live `field_info` was not checked, fallback/static field candidates are labeled `static_candidate` or equivalent.
- Tests cover checked and unchecked paths.
- Docs or tool descriptions do not imply Bloomberg has verified a candidate field unless the runtime actually did.

Verification:
- `python scripts/run_pytest.py tests/test_mcp_server.py`

### Task P0-C: Windows Runtime ACL Hardening

Description: Ensure runtime env/state/log files that can contain tokens or Bloomberg payloads are private by default on Windows and POSIX.

Acceptance criteria:
- Shared helpers create private directories/files for env/state/cache/result/log paths where practical.
- `config doctor` treats broad ACLs on token-bearing files as a failure or gives a direct repair path.
- Tests cover Windows ACL command construction or helper behavior without requiring admin rights.

Verification:
- `python scripts/run_pytest.py tests/test_config.py tests/test_cli.py tests/test_cli_runtime.py`

### Task P0-D: Remote Bind Safety

Description: Make both .NET bridge and MCP HTTP reject non-localhost binds unless the operator passes an explicit opt-in and understands gateway requirements.

Acceptance criteria:
- .NET bridge rejects `0.0.0.0`, `*`, or non-loopback binds by default.
- Install scripts and CLI expose an explicit `allow remote bind` option only with warnings.
- Example env files default to `127.0.0.1`.
- README explains LAN/public access through SSH tunnel or authenticated gateway, not direct public exposure.

Verification:
- `python scripts/run_pytest.py tests/test_cli_runtime.py tests/test_mcp_server.py`
- `powershell -ExecutionPolicy Bypass -File scripts/build_bloomberg_api_server.ps1`

### Task P0-E: Install/Artifact CI Smoke

Description: Prove that the packaged wheel/sdist install path works, not only editable install.

Acceptance criteria:
- CI builds artifacts and installs the wheel in a clean venv.
- Packaged scripts and package data required by `bbg install windows-task`, watchdog, and runtime verification are present.
- Runtime path resolution works after wheel install.

Verification:
- `python -m build`
- new artifact verification script or CI step passes locally where possible

### Task P0-F: Documentation Hygiene

Description: Remove stale and unsafe release-facing documentation patterns.

Acceptance criteria:
- README no longer advertises stale fixed test count.
- Examples prefer `--from-server-env`/private env files over putting real tokens in shell history or CLI arguments.
- `server.env.example` does not default to `0.0.0.0`.
- `CHANGELOG.md` has an Unreleased entry for the current feature/security work.
- `SECURITY.md` names a concrete reporting path before public release.

Verification:
- `rg -n "232 passed|BBG_API_HOST=0.0.0.0|BBG_API_TOKEN=|--api-token|--print-token" README.md examples docs server.env.example`
- `python scripts/run_pytest.py`

## P1 Tasks After P0

### Task P1-A: Unified HTTP/Error Contract

Description: Align Python fallback, .NET bridge, client, and tests on one response/error envelope while preserving a migration path for older clients.

Acceptance criteria:
- Python fallback and .NET bridge success/error shapes match.
- Client unwrapping logic is strict for the canonical envelope and explicitly compatibility-tested for legacy shapes.
- Raw exception text is logged only in local protected logs, not returned over HTTP/MCP by default.

Verification:
- `python scripts/run_pytest.py tests/test_client.py tests/test_http_api.py tests/test_mcp_server.py`

### Task P1-B: Freshness Enforcement Policy

Description: Convert freshness from metadata-only to explicit cache behavior.

Acceptance criteria:
- Cache hits record whether they are fresh or stale.
- Volatile/recent data can be configured to reject stale cache by default or through a clear option.
- MCP responses expose `freshness`, `cache_hit`, and `stale_hit_served` consistently.

Verification:
- `python scripts/run_pytest.py tests/test_freshness.py tests/test_usage_guard.py`

### Task P1-C: Records/Time Provenance

Description: Prevent non-tabular payloads or error envelopes from being flattened into misleading records.

Acceptance criteria:
- `records` output is only produced for recognized tabular shapes unless explicitly requested.
- Records include provenance and time-contract metadata.
- Time labels distinguish raw value, UTC-derived timestamp, source timezone, and user-display timezone.

Verification:
- `python scripts/run_pytest.py tests/test_time_contract.py tests/test_mcp_server.py`

### Task P1-D: Release Scanners

Description: Add repeatable scans for current tree, git history, and built artifacts.

Acceptance criteria:
- CI or release script fails when required scanners are missing in release mode.
- Artifact inspection checks wheel/sdist contents for env/log/cache/build/private files.
- Release checklist references the machine-enforced commands.

Verification:
- `python -m build`
- release scan script passes on a clean tree

## P2 Deferred Work

- BQL/BQR/BTA direct support after live entitlement, schema, quota, and error behavior are verified.
- Continuous futures roll helpers after fields, roll calendars, and adjustment semantics are validated against Bloomberg runtime.
- Fund reinvestment/total-return convenience wrappers beyond conservative candidates after Bloomberg field definitions are live-checked.
- Option Greeks/vol surface convenience wrappers after entitlement and pricing-source semantics are verified.
- Large `usage_guard.py` modular refactor after P0/P1 behavior is locked by tests.
- Full official MCP HTTP/SSE transport migration if the current dependency set exposes a stable server transport we can rely on.

## Parallel Work Assignment

- Worker 1 owns `capability_registry.py` and registry tests only.
- Worker 2 owns `mcp_server.py` total-return wording and focused MCP tests only.
- Worker 3 owns Windows runtime path/ACL/install artifact behavior in `config.py`, `cli_config.py`, `cli_runtime.py`, scripts, and related tests.
- Worker 4 owns package artifact verification and CI smoke automation.
- Worker 5 owns docs/examples/changelog/security release text only.
- Main coordinator owns integration review, conflict resolution, final full test/build, commit, and push.

## Execution Status For This Round

- P0-A capability catalog parity: implemented; registry covers all 44 MCP-exposed tools plus gated `bbg_bql`.
- P0-B field verification wording: implemented; unchecked static total-return candidates are no longer labeled as verified.
- P0-C Windows runtime ACL hardening: implemented for env/runtime output helpers and installer/start scripts.
- P0-D remote bind safety: implemented for the .NET bridge and installer/start paths; remote bind now requires explicit opt-in.
- P0-E install/artifact CI smoke: implemented with `scripts/verify_package_artifact.py` and CI artifact verification.
- P0-F documentation hygiene: implemented; public-facing examples now prefer private env files and localhost defaults.
- P1-A unified HTTP/error contract: implemented as a legacy-compatible error envelope for Python HTTP, .NET HTTP/SSE, and the Python client. Success payloads remain backward-compatible.
- P1-B freshness enforcement policy: implemented; stale cache entries are refetched by default and only served when `BBG2PC_SERVE_STALE_CACHE=1`.
- P1-C records/time provenance: implemented; records output now only flattens recognized tabular shapes and includes provenance metadata.
- P1-D release scanners: implemented for current tree and artifact scans, with release mode requiring a history scanner.
- P1-E public export dry-run: implemented with `scripts/dry_run_public_export.py`
  so a clean tracked tree can be exported into a fresh git repo and checked
  before creating the real public repository.
- P2-A workflow wrapper expansion: implemented for `bbg_market_snapshot`, `bbg_fx_snapshot`, `bbg_index_constituents`, `bbg_bond_terms`, and `bbg_option_contract_snapshot` as conservative BDP/BDS wrappers.
- P2-A follow-up workflow wrappers: implemented for `bbg_futures_contracts`
  and `bbg_bond_cashflows` as conservative P2 wrappers. Futures contracts are
  limited to chain reference data and optional explicit contract metadata; they
  do not implement active contract selection, continuous futures, roll logic,
  or roll-adjusted prices. Bond cashflows are limited to caller-provided BDS
  cashflow schedule fields; they do not perform discounting, accrued-interest,
  yield, P&L, or reinvestment analytics.
- P2-B deferred workflow gates: implemented registry/runtime metadata for BQL, BQR, BTA, technical analytics, active futures, CDX, and currency recipes.
- P2-E corporate-actions audit semantics: implemented tolerance, ratio-delta,
  and cash-delta diagnostics plus adjustment applicability metadata for callers
  that need to audit raw versus adjusted price paths.
- P2-C client stream correctness: implemented final SSE event flushing when a stream closes without a trailing blank line.
- P2-D two-layer timezone labels: implemented optional `user_timezone`/`display_timezone` labels that derive `timestamp_user` beside `timestamp_utc` without mutating raw Bloomberg payloads.

## Final Release Gate

Before a public release branch is created:

- `git status --short` is clean.
- `python scripts/run_pytest.py` passes.
- `python -m pytest -q` passes.
- `python -m build` succeeds.
- Wheel/sdist artifact verification passes.
- Secret/current-tree/history scans pass.
- `git diff --check` is clean.
- `bbg home health` or equivalent Bloomberg Desktop API smoke is run on a Bloomberg workstation.
- A clean-history public export procedure is documented and dry-run once.
