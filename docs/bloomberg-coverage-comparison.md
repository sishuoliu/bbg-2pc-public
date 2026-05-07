# Bloomberg Coverage Comparison

Date: 2026-04-28

This note compares `bbg-2pc` with common Bloomberg Python/MCP projects and
defines what should be standardized in the public MCP surface.

## Sources Reviewed

- `blpapi-mcp`: `https://github.com/djsamseng/blpapi-mcp`
- `xbbg` docs and current package surface: `https://xbbg.readthedocs.io/`
- `polars-bloomberg`: `https://pypi.org/project/polars-bloomberg/`
- Bloomberg API library landing page: `https://www.bloomberg.com/professional/support/api-library/`

## Product Positioning

`bbg-2pc` is not trying to be a faster local DataFrame wrapper. Its public
advantage is the two-PC bridge, SSH tunnel workflow, token auth, local cache,
usage guard, schema discovery, MCP interface, and explicit financial data
semantics.

Use a direct local `blpapi`/`xbbg` wrapper when the agent runs on the Bloomberg
workstation and only needs low-latency local calls. Use `bbg-2pc` when the
agent may run on another machine, when tool calls need guardrails, or when
responses need provenance and semantic metadata.

## Function Coverage Matrix

| Area | `blpapi-mcp` | `xbbg` | `polars-bloomberg` | `bbg-2pc` |
| --- | --- | --- | --- | --- |
| BDP/reference data | Yes, via xbbg | Yes | Yes | Yes, with cache, budget guard, records output, and `data_semantics` |
| BDH/history | Yes, via xbbg | Yes, with simplified adjustment option | Yes | Yes, with explicit adjustment guardrails and semantic tools |
| BDS/bulk data | Yes, via xbbg | Yes | Not the primary public surface in 0.5.2 docs | Yes, with records output and `data_semantics` |
| Intraday bars/ticks | `bdib`, `bdtick` | `bdib`, `bdtick`, session helpers | `bdib` | Bars/ticks plus xbbg aliases, timezone/session metadata |
| Realtime subscriptions | No first-class MCP tool observed | Yes | Not primary | Bounded SSE/MCP `bbg_watch` plus status/reset |
| BEQS/search | `beqs` | `beqs`, `bsrch` | `bsrch` | `bbg_beqs`, `bbg_bsrch`, plus generic validated request |
| Earnings/dividend/turnover | Yes | Yes | Not primary | Yes, with semantic metadata and raw-payload preservation |
| Field/instrument discovery | No first-class tool observed | Some helper surface in newer package | Not primary | `bbg_field_search`, `bbg_field_info`, `bbg_instrument_lookup` |
| Bloomberg schema discovery | No | No general MCP schema flow | No general MCP schema flow | `bbg_services`, `bbg_capabilities`, `bbg_schema`, `bbg_request_template`, `bbg_request_validate` |
| Generic Bloomberg request | No | Lower-level request support in current package | No general MCP pass-through | Yes, schema-validated expert escape hatch |
| BQL | No first-class MCP tool observed | Current package exposes BQL APIs | Yes, via `BQuery.bql()` | Runtime-gated and intentionally disabled until entitlement smoke passes |
| BQR / trade/tick recipes | No first-class MCP tool observed | Current package exposes BQR-style APIs | No | Not first-class yet; generic request may cover verified schemas |
| Technical analytics / BTA | No first-class MCP tool observed | Current package exposes technical-analysis APIs | No | Deferred; belongs behind verified schema/runtime support |
| Futures/CDX/currency recipes | No first-class MCP tool observed | Current package has recipes/helpers | No | Partly covered by chain/generic request; first-class helpers deferred |
| DataFrame output | pandas DataFrame | pandas/Polars-oriented current package | Polars | JSON first, optional records view; no mandatory pandas/Polars dependency |
| Remote/two-PC security | No | No | No | Core feature: localhost bridge, SSH tunnel, token auth, public-gateway guidance |
| Financial semantics metadata | No | Limited to wrapper behavior | DataFrame schema focus | Core feature: `data_semantics`, envelope, cache/freshness metadata |

## Data Surface Decision

Do standardize data returned by first-class tools, but do not create a separate
MCP tool for every Bloomberg field.

The public rule is:

- first-class tools should have stable input schemas, cache/provenance metadata,
  `data_semantics`, and optional `output_format=records`;
- high-risk financial workflows should get named semantic tools, such as price
  history, total return, corporate-action audit, dividend, turnover, intraday,
  holdings, chains, and bond analytics;
- arbitrary Bloomberg fields and request types should remain available through
  `bbg_bdp`, `bbg_bdh`, `bbg_bds`, and schema-validated `bbg_request`;
- the MCP should not silently perform financial transformations such as FX
  conversion, continuous futures rolls, fund reinvestment, clean/dirty bond
  conversion, or option contract normalization.

This keeps the public API understandable without pretending that Bloomberg's
entire field universe can be normalized by one generic MCP layer.

## Equivalent Function Data Contract

For functions that overlap with `blpapi-mcp`, `xbbg`, or `polars-bloomberg`,
`bbg-2pc` should standardize the public MCP data contract even when it does not
copy the exact pandas or Polars shape.

| Function family | Other projects typically return | `bbg-2pc` public contract |
| --- | --- | --- |
| `bdp` / reference data | DataFrame row/column cells or raw xbbg objects | Preserve raw bridge payload, add cache/provenance metadata, add `data_semantics`, and expose `output_format=records` rows keyed by security and field values. |
| `bdh` / history | Date-indexed DataFrame | Preserve raw rows, require or label adjustment policy for price workflows, add timezone/calendar metadata, and expose records without mutating Bloomberg timestamps. |
| `bds` / bulk data | DataFrame expanded from a bulk field | Preserve raw bulk rows, label the source field and shape, keep security/field exceptions visible, and expose records for table-like consumers. |
| `bdib` / `bdtick` | Intraday DataFrame with session handling | Use explicit request windows, label timezone/session intent, preserve raw timestamps, and expose xbbg-compatible aliases without silently recreating xbbg calendar logic. |
| BEQS / BSRCH / earnings / dividend / turnover | Convenience DataFrames after xbbg postprocessing | Provide first-class MCP tools with stable input schemas, raw payload preservation, `convenience_tool` metadata, and `data_semantics`; keep advanced reshaping caller-owned unless the rule is verified and documented. |
| BQL / BQR / BTA / recipes | Query-specific DataFrame or helper output | Defer first-class tools until runtime support, entitlement behavior, schema shape, quota semantics, and examples are verified; keep `bbg_request` as the expert escape hatch. |

The practical rule is: normalize transport shape, metadata, provenance, and
records; do not normalize financial meaning unless the tool name explicitly
promises that semantic workflow.

## Current `bbg-2pc` Coverage After This Review

Implemented:

- `data_semantics` on BDP/BDS, price history, total return, corporate-action
  audit, dividend, turnover, BEQS, earnings, BSRCH, intraday bars/ticks, index
  members, ETF holdings, chains, and bond analytics;
- `output_format=records` for simplified `results` and raw Bloomberg
  `messages.securityData.fieldData` payloads;
- semantic hints in tool schemas for asset class, currency, calendar, exchange
  timezone, and session date where relevant;
- override pass-through for index members, ETF holdings, chains, and bond
  analytics.

Not implemented on purpose:

- `bbg_bql` until the local BQL runtime is present and an entitled smoke query
  succeeds;
- BQR/BTA and xbbg recipe tools until request schemas, entitlement behavior,
  quota semantics, and useful public examples are verified;
- mandatory pandas/Polars output dependencies;
- direct public exposure of the bridge or MCP HTTP endpoint.

## Recommended Next Priorities

1. Add a gated `bbg_bql` only after `bbg_runtime_capabilities` can show runtime
   and entitlement success.
2. Add recipe-style helpers where they reduce ambiguity: active futures,
   futures ticker construction, CDX series resolution, currency conversion,
   ETF holdings via BQL, corporate/preferred bond discovery.
3. Add optional Arrow/Polars export outside the core dependency set, preferably
   as an extra, without changing the canonical JSON/MCP payload.
4. Keep expanding semantic metadata before adding more convenience wrappers.
