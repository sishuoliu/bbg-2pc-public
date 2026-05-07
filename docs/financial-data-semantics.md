# Financial Data Semantics

`bbg-2pc` is a Bloomberg Desktop API bridge for agents and local tools. It
helps users request Bloomberg data with explicit semantics, labels those
semantics in MCP/CLI results, and blocks or warns on common ambiguous workflows.

It is not a portfolio analytics engine, a backtester, or an asset-class-specific
normalization library. Bloomberg data often has multiple valid interpretations.
The correct interpretation depends on the user's workflow, entitlement, asset
class, field choice, override choice, calendar, and reporting convention.

## Core Boundary

The MCP should make the meaning of returned data visible:

- which adjustment policy was requested for historical prices;
- whether a series is a price series or a total-return series;
- which fields, overrides, currency choices, and cache/live paths were used;
- which first-class reference or bulk helper produced the data, and whether the
  MCP only labeled metadata or also requested a semantic Bloomberg field;
- how timestamps and trading sessions should be interpreted;
- which asset-class caveats may apply.

The MCP should not silently turn one type of financial series into another. In
particular, it does not silently compute strategy returns, continuous futures,
fund reinvestment assumptions, FX hedges, bond clean/dirty conversions, option
contract adjustments, or crypto venue normalization. Those decisions belong in
the user's analysis layer.

Generic `bbg_request` is an expert escape hatch for Bloomberg request types that
do not yet have a first-class wrapper. It can send historical requests, but it
does not apply the semantic guardrails or `data_semantics` labels provided by
`bbg_price_history`, `bbg_total_return_history`, `bbg_corporate_action_audit`,
or the other specialized tools. First-class BDP/BDS-style helpers also label
their data shape and source fields, but they do not transform arbitrary
Bloomberg field values into a universal analytics schema. Prefer semantic tools
when they cover the workflow.

## Price History Adjustment Policies

Historical prices can be requested with different adjustment semantics. The same
security and date range can produce materially different values depending on the
policy.

### `raw`

`raw` means request the historical field without asking the MCP to apply a
corporate-action adjustment policy. This is useful for audit, trade support,
market data inspection, and workflows where the observed historical price level
must be preserved.

Do not use raw long-horizon `PX_LAST` as a return series unless you have
separately handled splits, dividends, ticker changes, and other events relevant
to the asset.

### `split`

`split` means prices are adjusted for capital changes such as stock splits and
reverse splits, but not for cash distributions. This is often useful when a user
wants a continuous per-share price chart that removes mechanical split jumps
while still treating dividends as cash events outside the price series.

This is still a price series, not a total-return series.

### `split_and_dividend`

`split_and_dividend` means prices are adjusted for splits and cash dividend
effects according to the Bloomberg request policy used by the tool. This may be
appropriate for some charting or price-comparison workflows where cash
distributions should be reflected in the restated price path.

This is not the same as a total-return index or a reinvested portfolio return.
Dividend-adjusted prices can help remove visible dividend drops, but they do not
by themselves define reinvestment timing, tax treatment, withholding, cash drag,
FX conversion, fees, or a strategy's portfolio weights.

### `terminal_default`

`terminal_default` means the request follows the Bloomberg terminal or request
defaults available to the user's environment. This is useful when a desk
intentionally wants to mirror its existing Bloomberg setup.

It is not recommended for reproducible research unless the default settings are
also recorded. Avoid it for published research unless you separately capture
the relevant Bloomberg default state. Public examples and automated agents
should prefer an explicit policy such as `raw`, `split`, or
`split_and_dividend`.

## Total Return Versus Adjusted Prices

Adjusted prices and total-return series answer different questions.

Adjusted price history restates a price field under an adjustment policy. It can
make charts smoother and can remove some corporate-action discontinuities, but
it remains a transformed price field.

Total-return history is designed to represent performance, usually including
distribution reinvestment under the methodology of the selected Bloomberg field
or index. It is the better starting point when the question is about investment
performance, benchmark comparison, or cumulative returns.

Use the dedicated total-return tools and fields when asking performance
questions. Do not assume that `PX_LAST` with dividend adjustment is equivalent
to total return.

## Corporate-Action Audit

Corporate actions can explain apparent jumps, gaps, or restatements in price
history. The corporate-action audit workflow is intended to help answer
questions such as:

- Did a split or reverse split occur near this date?
- Was there an ordinary or special dividend?
- Did a price jump line up with a known corporate action?
- Does the requested adjustment policy explain the difference between raw and
  adjusted history?

The audit tool provides context for interpreting Bloomberg data. It is not a
complete tax, legal, or accounting treatment of corporate actions. Spin-offs,
rights offerings, merger terms, ticker changes, country-specific rules, and
security master changes may require additional Bloomberg fields and human
review.

## Timezones And Trading Sessions

Time handling depends on the data frequency.

For daily historical data, dates should be treated as market/session dates, not
as UTC midnight timestamps. A daily row labelled `2026-04-28` means the relevant
Bloomberg historical date for that security and field. It should not be
converted blindly into an intraday timestamp.

For intraday bars and ticks, timestamps should be interpreted with explicit
timezone metadata. The MCP should preserve raw Bloomberg payloads and label the
requested output timezone semantics, such as `UTC`, `exchange`, or a specific
IANA timezone when supported by the workflow. Users who align intraday data to a
trading day should also track the intended `session_date`.

The MCP uses a two-layer model for display time. Raw Bloomberg values remain
unchanged; timezone-aware timestamp fields can be labeled with a derived
`timestamp_utc`, and callers may pass `user_timezone` or `display_timezone` to
derive a parallel `timestamp_user` for presentation. Date-only daily rows remain
session labels and are not converted into UTC or user-local midnight timestamps.

Important timezone and session issues include:

- exchange-local holidays and half days;
- daylight saving time changes;
- overnight sessions;
- securities listed in one timezone but traded or reported in another;
- fields whose fixing or valuation time is not the exchange close;
- 24-hour assets where "close" is a vendor or venue convention.

The MCP labels timezone/session semantics. It does not replace a dedicated
market calendar or sessionization library for production analytics.

## Asset-Class Caveats

Different asset classes have different semantic traps. The MCP surfaces caveats
where it can, but the user remains responsible for choosing the right fields and
normalization logic.

| Asset class | Common issues | MCP boundary |
| --- | --- | --- |
| Equities | Splits, reverse splits, ordinary dividends, special dividends, spin-offs, ticker changes, delistings, currency, primary listing versus ADR/local line. | Use explicit price adjustment, total-return tools for performance, and corporate-action audit for jumps. The MCP does not infer tax treatment, spin-off economics, or point-in-time security master logic. |
| ETFs and funds | Market price versus NAV, distributions, reinvestment assumptions, stale NAVs, fund holidays, share class currency, creation/redemption effects. | The MCP can label fields and adjustment policy. It does not silently choose NAV over market price or compute fund distribution reinvestment. |
| Indexes | Price return versus gross total return versus net total return, withholding assumptions, local versus hedged currency, index methodology changes. | Use the appropriate Bloomberg index field or ticker. The MCP does not convert a price-return index into a total-return index. |
| Futures | Individual contracts versus continuous contracts, roll schedule, roll price, settlement versus last trade, contract multiplier, exchange session. | The MCP can retrieve requested contracts and label caveats. It does not build continuous futures or choose a roll methodology. |
| Bonds | Clean price versus dirty price, accrued interest, day count, yield convention, callable features, inflation index lag, settlement date. | The MCP does not convert clean/dirty/yield measures unless a dedicated Bloomberg field/request provides that value. Users must choose conventions explicitly. |
| FX | Spot versus forward, fixing source and time, settlement calendar, inverse/cross rates, holidays, daylight saving time, base currency. | The MCP does not silently hedge or convert portfolio currency. Users must specify the FX source, pair direction, and fixing convention. |
| Options | Contract multiplier, adjusted options after corporate actions, strike adjustment, expiry style, AM/PM settlement, model inputs for Greeks. | The MCP can retrieve requested option fields. It does not normalize contracts or recompute Greeks under a user model. |
| Crypto | Venue fragmentation, 24/7 trading, vendor close convention, stablecoin pair choice, funding/perpetual rates, forks and token migrations. | The MCP labels source fields and timestamps. It does not create a universal crypto close, consolidate venues, or normalize funding. |

## Recommended Usage Patterns

For charting price levels over time, choose a price history adjustment policy
explicitly and record it with the output.

For performance or benchmark comparison, use total-return fields or
`bbg_total_return_history` where available. Treat adjusted prices as a separate
data type unless your analysis has deliberately defined how to convert them into
returns.

For unexplained jumps, compare raw and adjusted history around the event window
and run a corporate-action audit.

For intraday analysis, keep timezone-aware timestamps, record exchange/session
context, and avoid mixing daily session dates with intraday instants.

For multi-asset analytics, perform asset-specific normalization outside the MCP
in user-owned analysis code. The MCP's role is to make the raw data, selected
fields, overrides, and semantic labels clear enough for that code to be
auditable.

For project-level coverage decisions, see
[Bloomberg Coverage Comparison](bloomberg-coverage-comparison.md).

## Public-Safe Result Expectations

Public examples should avoid private hostnames, usernames, local paths, tokens,
entitlement details, and proprietary payloads. Example outputs should show
semantic metadata shape and field names without exposing credentials or private
Bloomberg response content.

When in doubt, prefer explicit semantics over convenience. Ambiguous data is
more dangerous than a request that asks the user to choose an adjustment,
timezone, field, or asset-specific convention.
