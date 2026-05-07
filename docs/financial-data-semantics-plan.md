# Financial Data Semantics Plan

Date: 2026-04-28

Status: P0/P1 implemented for the public-release branch. The follow-up
reference/bulk data standardization pass is implemented. P2 remains deferred
until live user demand.

## Objective

Make `bbg-2pc` safer for public use by making financial data semantics explicit
in MCP/CLI outputs. The project should prevent common misuse of Bloomberg price
history, corporate-action adjusted data, total-return series, intraday
timestamps, and asset-specific conventions without becoming a full portfolio
analytics or backtesting engine.

## Product Boundary

`bbg-2pc` should handle:

- explicit adjustment policies for price history;
- total-return vs price-return distinction;
- corporate-action audit helpers;
- timestamp/timezone metadata;
- asset-class caveats and common convention warnings;
- field/override/currency/cache provenance;
- reference and bulk data shape labels for first-class BDP/BDS-style helpers;
- fail-closed behavior when an agent is about to use ambiguous historical
  prices.

`bbg-2pc` should not silently handle:

- strategy return construction;
- futures continuous-contract rolls;
- FX hedging or base-currency conversion;
- fund distribution reinvestment assumptions;
- bond clean/dirty/yield convention conversions;
- option contract adjustment or Greek model normalization.

Those workflows belong in user analysis code. The MCP should expose raw data,
semantic metadata, and safer specialized tools so users can make those choices
explicitly.

## External Patterns Reviewed

- Bloomberg historical requests expose adjustment parameters such as
  `adjustmentNormal`, `adjustmentAbnormal`, `adjustmentSplit`, and
  `adjustmentFollowDPDF`. Public wrapper documentation around Bloomberg Desktop
  API points to the same adjustment model.
- `xbbg` exposes a simplified `adjust` argument for BDH so users choose
  dividend/split adjustment behavior explicitly.
- OpenBB's historical equity data model exposes adjustment and corporate-action
  fields such as adjusted close, split ratio, and dividend.
- Market calendar libraries treat timezones and sessions as first-class data,
  especially for intraday data.

References:

- `https://data.bloomberglp.com/professional/sites/4/blpapi-developers-guide-2.54.pdf`
- `https://xbbg.readthedocs.io/en/latest`
- `https://docs.openbb.co/odp/python/data_models/EquityHistorical`
- `https://pandas-market-calendars.readthedocs.io/en/stable/pandas_market_calendars.html`

## P0: Public-Ready Semantics Metadata

### Task P0.1: Central Semantics Helpers

Add a small internal helper module for common metadata:

- `history_semantics_metadata(...)`
- `intraday_semantics_metadata(...)`
- `asset_class_caveats(...)`
- `timezone_semantics(...)`

Acceptance criteria:

- No new mandatory dependencies.
- Helpers return JSON-serializable dictionaries.
- Tests cover equity/ETF/fund, index, futures, bond, FX, option, crypto, and
  unknown asset hints.

Files:

- `bbg2pc/semantics.py`
- `tests/test_semantics.py`

### Task P0.2: Attach Metadata To Existing Tools

Attach `data_semantics` metadata to relevant MCP results:

- `bbg_bdh`
- `bbg_price_history`
- `bbg_total_return_history`
- `bbg_corporate_action_audit`
- `bbg_intraday_bars` / `bbg_bdib`
- `bbg_intraday_ticks` / `bbg_bdtick`
- `bbg_dividend`
- `bbg_turnover`

Acceptance criteria:

- Existing response shapes remain backward compatible.
- Metadata includes semantic type, adjustment/return policy when relevant,
  calendar/timezone notes, source fields, and caveats.
- Existing `history_helper` and `convenience_tool` metadata is preserved.

Files:

- `bbg2pc/mcp_server.py`
- `tests/test_mcp_server.py`

### Task P0.3: Timezone Parameters For Intraday Tools

Add optional intraday arguments:

- `timezone`: output timezone hint such as `UTC`, `exchange`, or an IANA name.
- `session_date`: optional date label for user workflows that need to align
  bars/ticks to a trading session.

The bridge should not rewrite raw Bloomberg timestamps in P0. It should label
requested timezone semantics and preserve raw payloads.

Acceptance criteria:

- Tool schemas expose `timezone` and `session_date`.
- Tool handlers include requested timezone metadata.
- Tests prove arguments are accepted and metadata is returned.

Files:

- `bbg2pc/mcp_server.py`
- `tests/test_mcp_server.py`

## P1: User-Facing Documentation

### Task P1.1: Financial Data Semantics Guide

Add a public guide that explains:

- raw/split/split-and-dividend/terminal-default price history;
- total-return fields vs adjusted prices;
- corporate-action audit;
- timezone/session handling;
- asset-class caveats;
- what the MCP does and does not normalize.

Files:

- `docs/financial-data-semantics.md`
- `README.md`

### Task P1.2: Release Checklist

Add release checks for semantic metadata and docs.

Files:

- `RELEASE_CHECKLIST.md`

### Task P1.3: Coverage Comparison And Reference Data Standardization

Add a public comparison against common Bloomberg Python/MCP projects and extend
`data_semantics` beyond history/intraday tools to BDP/BDS-style first-class
data helpers.

Acceptance criteria:

- BDP/BDS, BEQS, BSRCH, earnings, index members, ETF holdings, chains, and bond
  analytics include `data_semantics`.
- `output_format=records` can flatten common raw Bloomberg
  `messages.securityData.fieldData` payloads.
- Docs explain that standardized metadata is not the same as silently
  normalizing every Bloomberg field or financial convention.

Files:

- `bbg2pc/semantics.py`
- `bbg2pc/mcp_server.py`
- `tests/test_semantics.py`
- `tests/test_mcp_server.py`
- `docs/bloomberg-coverage-comparison.md`
- `README.md`

## P2: Future Enhancements

Defer until live user demand:

- Optional exchange calendar package integration.
- Point-in-time adjustment policy support if Bloomberg request fields are
  verified and documented.
- Continuous futures roll helpers.
- Bond clean/dirty/accrued-interest helpers.
- Currency conversion wrappers with explicit FX source and fixing time.
- Fund NAV/distribution reinvestment helpers.

## Verification

- `python scripts/run_pytest.py`
- `python -m build`
- `bbg smoke`
- `bbg smoke --live` on a Bloomberg workstation
- MCP stdio smoke: initialize, tools/list, `bbg_health`, one small data call
- Current-tree sensitive scan before committing

## Parallel Work Plan

- Worker A owns `bbg2pc/semantics.py` and `tests/test_semantics.py`.
- Worker B owns `docs/financial-data-semantics.md`.
- Coordinator owns `bbg2pc/mcp_server.py`, `tests/test_mcp_server.py`,
  `README.md`, `CHANGELOG.md`, `RELEASE_CHECKLIST.md`, final integration, tests,
  and release push.
