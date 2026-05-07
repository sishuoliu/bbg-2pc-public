---
name: bloomberg-data-access
description: Use whenever a task needs Bloomberg market data, reference data, historical prices, intraday data, index members, ETF holdings, chains, bond analytics, field metadata, instrument lookup, or other live/current finance data through the private bbg-2pc MCP bridge.
---

# Bloomberg Data Access

## Rule

Use the registered `bbg-2pc` MCP server first for Bloomberg market data. Do not
substitute web search, stale model knowledge, or public quote sites unless
Bloomberg is unavailable or the user explicitly asks for another source.

Never read, print, edit, or commit `BBG_API_TOKEN`. Do not ask the user to paste
or type a token. Normal client use should load the token from private config or
from the Bloomberg workstation server env through the documented setup workflow.

If the current agent session cannot see the `bbg-2pc` MCP server or this skill
was updated while the session was already running, tell the user the session
should be restarted so Codex reloads MCP and skill configuration.

## Cheapest Correct Tool Ladder

1. Call `bbg_health` once before live Bloomberg work.
2. Call `bbg_runtime_capabilities` when the task asks about BQL, unsupported
   Bloomberg interfaces, bridge coverage, or why a tool is unavailable.
3. Reuse a prior `result_handle` with `bbg_result_get` when the needed payload
   was already returned. Use `mode: path` or `mode: slice` to avoid reloading a
   huge payload into context.
4. Use cached non-realtime tools by default; pass `update: true` only when
   freshness or validation matters.
5. Use discovery tools when syntax is uncertain:
   `bbg_field_search`, `bbg_field_info`, `bbg_instrument_lookup`.
6. Use semantic tools when they fit:
   `bbg_price_history`, `bbg_corporate_action_audit`,
   `bbg_total_return_history`, `bbg_index_members`, `bbg_etf_holdings`,
   `bbg_chain`, `bbg_bond_analytics`, `bbg_dividend`, `bbg_turnover`,
   `bbg_beqs`, `bbg_earning`, `bbg_bsrch`.
   Use `bbg_bdib` and `bbg_bdtick` as xbbg-compatible aliases for intraday
   bars and ticks when that naming helps the user.
7. Use `bbg_bdp` for scalar/current reference fields.
8. Use `bbg_bds` for bulk tables.
9. Use `bbg_bdh` only when the field and adjustment policy are explicit.
10. For expert Bloomberg requests not covered by wrappers, call
   `bbg_capabilities`, then `bbg_schema` when the shape is uncertain, then
   `bbg_request_template`, then `bbg_request_validate`, then `bbg_request`.
11. Use `bbg_watch` only for bounded realtime needs; keep slim output unless raw
    SSE envelopes matter.
12. Use `bbg_cache_preflight` before a broad or uncertain request to check exact
    cache availability, synthetic cache coverage, and any required
    `budget_confirm` token without sending to Bloomberg.

For multi-security tools, pass `securities` as an array even for one security,
for example `["AAPL US Equity"]`.

## Response And Error Handling

MCP tools keep legacy `structuredContent` by default for compatibility, and the
legacy payload includes `bbg2pc_meta` provenance. When an agent needs the new
machine-readable response envelope, pass:

```text
response_format: envelope_v1
```

The envelope schema is `bbg2pc.response.v1` and includes `ok`, `data`,
`issues`, `error`, and `meta`. Errors also keep legacy root fields where
possible, but the envelope is the preferred source for origin/provenance. Error
details include `where`, `ids`, Bloomberg raw details when available, and a
`user_action` hint.

Distinguish:

- client/config errors: missing token, stale config, MCP args;
- SSH/network errors: tunnel or connection failure;
- bridge errors: local workstation HTTP/.NET/Python bridge issue;
- Bloomberg errors: session, service, request, entitlement, field, or security;
- quota/cache guard errors: budget blocks or workflow retry guard;
- workflow review: `WORKFLOW_REVIEW_NEEDED`.

`bbg_capabilities`, `bbg_schema`, and `bbg_request_template` are discovery tools
with estimated Bloomberg data units of zero. `bbg_request_template` returns a
minimal skeleton plus required/optional path metadata. `bbg_request_validate`
validates the bridge-side service/request/payload shape without sending the
request to Bloomberg. It catches unknown/path/type request construction failures
and checks required/min/max schema constraints when the local Desktop API
exposes the request definition. A validation error is usually a local request
construction issue; a later `bbg_request` response error is a sent Bloomberg
request outcome.

If Bloomberg returns `WORKFLOW_REVIEW_NEEDED`, stop retrying and tell the user
to contact Bloomberg Help Desk with the structured `bloomberg_helpdesk_contact`
details returned by the tool.

## BQL And Coverage Boundaries

There is intentionally no `bbg_bql` tool unless the runtime and entitlement
gates are passed. Use `bbg_runtime_capabilities` to inspect the current BQL
decision:

- `NO_GO`: no supported local BQL runtime is available;
- `NO_GO_ENTITLEMENT_UNVERIFIED`: a BQL module is present, but no entitled smoke
  query and error/quota contract has been verified yet.

When BQL is disabled, use semantic Desktop API tools first, then
schema-validated `bbg_request` for Desktop API request types. Do not pretend BQL
was used, and do not ask the user for a token to enable it.

## Historical Prices And Returns

For `bbg_bdh` on equities, ETFs, and funds, always state the corporate-action
adjustment policy for price history:

- `raw`: unadjusted traded prices;
- `split`: split/consolidation adjusted prices;
- `split_and_dividend`: split plus normal/abnormal cash dividend adjustment;
- `terminal_default`: follow Bloomberg DPDF.

For performance, backtests, or fund/ETF comparisons, prefer
`bbg_total_return_history`. Do not treat raw `PX_LAST` as a total-return series.
If a price jump may be caused by split, reverse split, consolidation, dividend,
or adjusted-history policy, call `bbg_corporate_action_audit` to compare `raw`,
`split`, and `split_and_dividend` over the same window.

Adjustment metadata is currently from static request-element mappings unless
`schema_verified: true` explicitly says a live Bloomberg schema/introspection
check happened. Treat `schema_verified: false` with
`verification_method: static_mapping_unverified` as an honest caveat, not as a
data failure.

`bbg_total_return_history` default fields come from a static candidate table and
the helper inspects the BDH response for field exceptions, security errors,
empty rows, missing fields, and all-null values. It should fail closed when no
usable non-null values are returned. Use `bbg_field_info` first for custom
total-return fields.

## Large Results And Cache

Large MCP results may return `result_handle` instead of full inline JSON. Use
`bbg_result_get` with that handle for the exact stored payload. The data is not
truncated; only the chat-facing response is shortened.
For large stored payloads, prefer `bbg_result_get` with `mode: metadata`,
`mode: path`, or `mode: slice` before requesting `mode: full`.

Cache hits avoid repeated Bloomberg requests. For audit-sensitive workflows,
check response metadata for whether the payload is exact raw Bloomberg output or
a synthesized cache response before treating it as raw-complete.
Use `bbg_usage_summary` to inspect recent estimated units, cache hit ratio, and
active workflow-review blocks.

## Budget Guard

If a tool returns a budget error, do not blindly retry. Explain the estimated
request size and only pass `budget_confirm` with the returned `confirm_token`
when the user intentionally wants that Bloomberg request.
