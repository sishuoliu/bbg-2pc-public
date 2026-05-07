# Bloomberg MCP Completeness Plan

Status: active documentation plan for the public MCP surface. The P0 metadata
layers and P1 wrappers described below are implemented in the current
development branch; the remaining open items are verification and release
hardening tasks. This plan is intentionally separate from public network
deployment hardening; it does not claim that an internet-facing MCP deployment
is complete or safe to expose directly.

## Goals

- Make MCP coverage inspectable by agents before they choose a Bloomberg
  workflow.
- Preserve raw Bloomberg payloads while offering compact row-oriented output
  for common automation.
- Label time, freshness, cache, and data-semantics caveats explicitly so agents
  do not infer stronger guarantees than the bridge can provide.
- Add P1 workflow wrappers for common Bloomberg tasks without pretending that
  all Bloomberg request families have normalized cross-runtime schemas.

## Non-Goals

- Do not replace Bloomberg entitlement, workflow-review, or Desktop API schema
  checks.
- Do not turn generic Bloomberg requests into normalized portfolio analytics,
  risk, or news products.
- Do not claim BQL support until runtime, entitlement, quota, and error
  semantics are verified.
- Do not claim public internet exposure is production-safe. Public or LAN access
  still requires a separate gateway design with TLS, authentication,
  authorization, rate limits, and log redaction.

## MCP Tool Catalog And Coverage

`bbg_tool_catalog` returns the machine-readable capability registry. The
`bbg_coverage` tool is an alias for clients that ask for coverage rather than a
catalog. Both are intended to expose:

- tool name, category, status, and coverage level;
- Bloomberg service and request type when known;
- whether a tool is semantic, schema-backed, generic, disabled, or gated;
- cacheability and entitlement sensitivity;
- caveats that should be surfaced to agents before live use.

Use `bbg_runtime_capabilities` together with the catalog before making claims
about local coverage. Runtime capabilities describe the local bridge and
feature gates; the catalog describes the intended MCP workflow surface. Neither
is a substitute for a live Bloomberg entitlement check.

## Output Formats

MCP tools keep the raw structured payload by default. `output_format: records`
adds a compact `records` array for BDP/BDH/BDS-style payloads and for common
raw Bloomberg `messages.securityData.fieldData` response shapes.

`output_format: records_with_time_contract` keeps the same raw payload and
records array, then adds `record_time_contracts` beside the records. The time
contract:

- classifies date, timestamp, and timestamp-looking fields;
- records whether date-only fields should be treated as session/calendar labels;
- includes known granularity, requested timezone, user/display timezone,
  exchange timezone, calendar, and session labels;
- derives `timestamp_utc` for timezone-aware timestamps and `timestamp_user`
  when `user_timezone` or `display_timezone` is supplied;
- states that raw timestamps were not mutated and no timezone conversion was
  applied to the raw payload.

This output mode is a labeling layer. Consumers must still inspect the raw
Bloomberg fields and any tool-specific `data_semantics` metadata before using
the data in backtests, return calculations, session alignment, or analytics.

## Freshness And Cache Semantics

Guarded CLI/MCP/SDK paths can attach `bbg2pc_cache` metadata when local cache
state is known. The metadata can include:

- cache enabled/hit/source information;
- whether a cache hit is raw-complete or synthesized;
- request hash and estimated local request units;
- `freshness` policy metadata such as cacheability, maximum age, reason,
  caveats, and volatile fields;
- `fresh`, `age_seconds`, `created_at`, and `expires_at` when timestamped cache
  entries are available.

Freshness metadata is local provenance for cache reuse. It is not a Bloomberg
attestation that a value is still current, and it is not a replacement for
`update: true` when a live refresh is required. Realtime streams remain
non-cacheable. Schema/capability metadata can be long-lived but should be
refreshed after bridge upgrades, Bloomberg API changes, entitlement changes, or
operator suspicion that the runtime shape changed.

## P1 Wrapper Scope

The P1 wrapper set should make common workflows easier to call while preserving
the underlying Bloomberg request semantics.

| Tool | Intended path | Conservative contract |
| --- | --- | --- |
| `bbg_security_master` | BDP/reference data | Convenience fields and semantic metadata for identifiers and listing attributes. Use point-in-time fields where required. |
| `bbg_fx_history` | BDH/historical data | Retrieves requested FX securities and fields. It does not infer fixing source, pair orientation, settlement calendar, hedge convention, or cross-rate fallback. |
| `bbg_futures_chain` | BDS/chain data | Lists contracts from a Bloomberg chain field. It does not select active contracts or construct continuous futures rolls. |
| `bbg_option_chain` | BDS/chain data | Requires the caller to choose an appropriate Bloomberg option chain or bulk field. It does not assume a universal default field, and consumers must verify multiplier, expiry, exercise style, strike convention, and adjusted contract terms. |
| `bbg_portfolio_data` | Generic request pass-through | Sends a caller-provided service/request/payload with portfolio convenience metadata. It is not a normalized portfolio analytics API and does not compute P&L, risk, attribution, or holdings logic. |
| `bbg_news_search` | Generic request pass-through | Sends a caller-provided service/request/payload. It is not a normalized news API; result shape, sources, language filters, story bodies, and entitlements depend on Bloomberg runtime/schema. |

For portfolio and news workflows, prefer `bbg_capabilities`, `bbg_schema`,
`bbg_request_template`, and `bbg_request_validate` before sending a live
request. Treat these helpers as safer entry points to generic Bloomberg request
payloads, not as stable cross-runtime abstractions.

## P2 Workflow Wrapper Scope

The P2 wrapper set adds first-class names for common agent workflows that would
otherwise require users to remember Bloomberg field presets. These wrappers are
metadata and request-shape conveniences; they do not normalize financial
meaning beyond the selected Bloomberg fields.

| Tool | Intended path | Conservative contract |
| --- | --- | --- |
| `bbg_market_snapshot` | BDP/reference data | Retrieves caller-selected or static quote/identity fields. It does not define official close, consolidate venues, or guarantee realtime entitlement. |
| `bbg_fx_snapshot` | BDP/reference data | Retrieves requested FX quote fields. It does not infer fixing source, direct/inverse pair orientation, settlement calendar, hedge convention, or cross-rate fallback. |
| `bbg_index_constituents` | BDS/bulk data | Retrieves a membership field, defaulting to `INDX_MEMBERS`. It does not compute index weights, divisor effects, or point-in-time benchmark returns. |
| `bbg_bond_terms` | BDP/reference data | Retrieves conservative bond term fields. It does not convert clean/dirty prices, accrued interest, yield conventions, settlement dates, or curve assumptions. |
| `bbg_option_contract_snapshot` | BDP/reference data | Retrieves explicit option securities and fields. It does not expand chains or normalize Greeks, implied volatility, multiplier, expiry, settlement, or corporate-action terms. |
| `bbg_futures_contracts` | BDS/BDP chain reference data | Retrieves futures chain reference data and optional explicit caller-selected contract metadata fields. It does not select active contracts, construct continuous futures, calculate roll schedules, or produce roll-adjusted prices. |
| `bbg_bond_cashflows` | BDS/bulk data | Retrieves a caller-provided Bloomberg BDS field containing a bond cashflow schedule. It does not discount cashflows, calculate accrued interest or yield, compute P&L, or model reinvestment. |

The registry also includes disabled, registry-only gates for `bbg_bqr`,
`bbg_bta`, `bbg_technical_analytics`, `bbg_active_futures_recipe`,
`bbg_cdx_recipe`, and `bbg_currency_recipe`. These records are intentionally
not exposed as callable MCP tools until runtime, entitlement, schema, quota,
error, and cache semantics are verified.

Corporate-action audit metadata is also part of the P2 semantics surface. Audit
responses should expose tolerance, ratio-delta, and cash-delta diagnostics so
callers can see how raw and adjusted paths compare. Adjustment metadata should
label applicability, distinguishing policies meant for price-history
adjustment from descriptive or not-applicable policies for a field/workflow.

## Open Verification Items

- Confirm every advertised P1/P2 wrapper is included in the MCP `tools/list`
  schema before release tagging.
- Add live runtime examples only when they can be written without leaking
  securities, portfolio IDs, private screens, hostnames, usernames, tokens, or
  raw licensed Bloomberg data.
- Keep `bbg_bql`, BQR, BTA, and recipe helpers disabled until their runtime and
  entitlement gates pass.
- Keep Streamable HTTP local by default and document public access only through
  the separate gateway guidance.
