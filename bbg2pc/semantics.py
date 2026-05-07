from __future__ import annotations

from typing import Any, Mapping, Sequence

from bbg2pc.adjustment import historical_adjustment_flags, normalize_historical_adjustment
from bbg2pc.time_contract import time_contract_metadata


_ASSET_CLASS_ALIASES: dict[str, str] = {
    "stock": "equity",
    "stocks": "equity",
    "equity": "equity",
    "equities": "equity",
    "etf": "etf",
    "exchange_traded_fund": "etf",
    "exchange-traded fund": "etf",
    "fund": "fund",
    "mutual_fund": "fund",
    "mutual fund": "fund",
    "index": "index",
    "idx": "index",
    "future": "futures",
    "futures": "futures",
    "commodity_future": "futures",
    "bond": "bond",
    "fixed_income": "bond",
    "fixed income": "bond",
    "corp": "bond",
    "govt": "bond",
    "fx": "fx",
    "foreign_exchange": "fx",
    "foreign exchange": "fx",
    "currency": "fx",
    "curncy": "fx",
    "option": "option",
    "options": "option",
    "crypto": "crypto",
    "cryptocurrency": "crypto",
    "digital_asset": "crypto",
    "digital asset": "crypto",
    "unknown": "unknown",
}


_ASSET_CLASS_CAVEATS: dict[str, list[str]] = {
    "equity": [
        "Equity price history can be affected by splits, reverse splits, cash dividends, special dividends, spin-offs, ticker changes, and delistings.",
        "Split-and-dividend adjusted price history is still not the same as a total return series; use explicit total-return fields for performance workflows.",
    ],
    "etf": [
        "ETF workflows may need both exchange-traded market prices and NAV; verify which field is being used before comparing performance.",
        "ETF price history can be affected by splits, distributions, capital gains distributions, ticker changes, and fund closures.",
        "Adjusted ETF prices do not automatically document distribution reinvestment assumptions; prefer explicit total-return series for returns.",
    ],
    "fund": [
        "Fund workflows often require NAV, distribution, reinvestment, ex-date, and valuation-date conventions to be explicit.",
        "Fund distribution reinvestment assumptions are not inferred by generic price history helpers.",
    ],
    "index": [
        "Index series can be price return, gross total return, or net total return; choose fields that match the return convention needed.",
        "Index levels may reflect constituent, divisor, currency, and tax-treatment methodology changes.",
    ],
    "futures": [
        "Futures history is contract-specific unless a continuous contract and roll rule are explicitly chosen.",
        "Continuous futures workflows must define roll schedule, roll price, settlement versus last price, and contract multiplier assumptions.",
    ],
    "bond": [
        "Bond price and yield workflows must distinguish clean price, dirty price, accrued interest, day-count convention, and yield convention.",
        "Callable, inflation-linked, amortizing, and defaulted bonds can require additional convention checks before analytics use.",
    ],
    "fx": [
        "FX workflows must define fixing time, source, settlement convention, holidays, daylight-saving handling, and direct versus inverse pair orientation.",
        "Generic FX history does not apply hedging, cross-rate, or fallback calculation logic.",
    ],
    "option": [
        "Option workflows must verify contract multiplier, strike, expiration, exercise style, settlement type, and corporate-action contract adjustments.",
        "Option Greeks and implied-volatility fields depend on model inputs and should not be treated as normalized across vendors without checks.",
    ],
    "crypto": [
        "Crypto assets can trade 24/7 and may not share an exchange close, fixing time, or canonical consolidated price.",
        "Crypto workflows should verify venue, quote currency, funding-rate, and perpetual-versus-spot conventions.",
    ],
    "unknown": [
        "Unknown instrument type: verify asset class, field definitions, adjustment rules, calendar, timezone, currency, and return convention before analytics use.",
    ],
}


_CORPORATE_ACTION_ADJUSTMENT_ASSET_CLASSES = {"equity", "etf", "fund"}
_PRICE_ADJUSTMENT_WARNING_ASSET_CLASSES = {"bond", "futures", "fx", "option", "crypto", "index", "unknown"}
_PRICE_ADJUSTMENT_WARNING_POLICIES = {"split", "split_and_dividend", "terminal_default"}


def asset_class_caveats(asset_hint: str | None = None, asset_class: str | None = None) -> dict[str, Any]:
    """Return JSON-serializable asset-class caveats for financial data users."""

    normalized = _normalize_asset_class(asset_class) or _infer_asset_class(asset_hint)
    return {
        "asset_class": normalized,
        "asset_hint": _clean_optional_string(asset_hint),
        "caveats": list(_ASSET_CLASS_CAVEATS[normalized]),
    }


def timezone_semantics(
    *,
    granularity: str,
    requested_timezone: str | None = None,
    user_timezone: str | None = None,
    exchange_timezone: str | None = None,
    calendar: str | None = None,
    session_date: str | None = None,
    raw_timestamp_fields: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Label timezone/session semantics without rewriting raw Bloomberg timestamps."""

    normalized_granularity = str(granularity).strip().lower().replace("-", "_")
    if normalized_granularity not in {"daily", "intraday"}:
        raise ValueError("granularity must be one of: daily, intraday.")

    requested = _clean_optional_string(requested_timezone)
    if requested is None:
        requested = "exchange" if normalized_granularity == "daily" else "raw"

    metadata: dict[str, Any] = {
        "granularity": normalized_granularity,
        "requested_timezone": requested,
        "user_timezone": _clean_optional_string(user_timezone),
        "exchange_timezone": _clean_optional_string(exchange_timezone),
        "calendar": _clean_optional_string(calendar),
        "session_date": _clean_optional_string(session_date),
        "raw_timestamp_fields": _clean_string_list(raw_timestamp_fields),
        "raw_timestamps_mutated": False,
        "timezone_conversion_applied": False,
        "notes": [],
    }
    metadata["time_contract"] = time_contract_metadata(
        normalized_granularity,
        requested_timezone=requested,
        user_timezone=user_timezone,
        exchange_timezone=exchange_timezone,
        calendar=calendar,
        session_date=session_date,
    )

    notes: list[str] = []
    if normalized_granularity == "daily":
        metadata["date_fields_are_session_dates"] = True
        notes.append("Daily date fields are session-date labels and should not be interpreted as UTC midnight timestamps.")
    else:
        metadata["date_fields_are_session_dates"] = False
        notes.append("Intraday raw timestamp fields are preserved; timezone metadata labels requested semantics only.")
        notes.append("Consumers that need local display times should convert timestamps outside the raw Bloomberg payload.")
    if session_date is not None:
        notes.append("session_date is a workflow label for alignment and does not imply timestamp conversion.")
    if user_timezone is not None:
        notes.append("user_timezone is a display layer for derived labels; raw Bloomberg timestamps are preserved.")
    metadata["notes"] = notes
    return metadata


def history_semantics_metadata(
    *,
    semantic_type: str,
    securities: Sequence[str] | None = None,
    fields: Sequence[str] | None = None,
    adjustment: Any = None,
    asset_hint: str | None = None,
    asset_class: str | None = None,
    currency: str | None = None,
    calendar: str | None = None,
    exchange_timezone: str | None = None,
    requested_timezone: str | None = None,
    user_timezone: str | None = None,
    source_fields: Sequence[str] | None = None,
    overrides: Mapping[str, Any] | None = None,
    is_total_return: bool = False,
    return_policy: str | None = None,
    session_date: str | None = None,
    adjustment_required_for_price_history: bool | None = None,
) -> dict[str, Any]:
    """Build metadata for daily historical data semantics."""

    normalized_adjustment = normalize_historical_adjustment(adjustment)
    asset = asset_class_caveats(asset_hint=asset_hint or _first_or_none(securities), asset_class=asset_class)
    total_return = bool(is_total_return)
    policy = _clean_optional_string(return_policy) or ("total_return" if total_return else "price_return")
    adjustment_required = (not total_return) if adjustment_required_for_price_history is None else bool(adjustment_required_for_price_history)
    adjustment_metadata = _adjustment_metadata(
        normalized_adjustment,
        required_for_price_history=adjustment_required,
        is_total_return=total_return,
        asset_class=str(asset["asset_class"]),
    )
    time = timezone_semantics(
        granularity="daily",
        requested_timezone=requested_timezone,
        user_timezone=user_timezone,
        exchange_timezone=exchange_timezone,
        calendar=calendar,
        session_date=session_date,
    )

    caveats = list(asset["caveats"])
    if total_return:
        caveats.append("Total-return fields encode return convention in the selected Bloomberg field; verify gross, net, or reinvestment methodology.")
    elif normalized_adjustment is not None or _metadata_is_price_history(semantic_type):
        caveats.append("Adjusted price history is not a total return series; use explicit total-return fields for performance calculations.")

    metadata: dict[str, Any] = {
        "semantic_type": _clean_optional_string(semantic_type) or "history",
        "granularity": "daily",
        "securities": _clean_string_list(securities),
        "fields": _clean_string_list(fields),
        "source_fields": _clean_string_list(source_fields if source_fields is not None else fields),
        "currency": _clean_optional_string(currency),
        "is_total_return": total_return,
        "return_policy": policy,
        "adjustment": adjustment_metadata,
        "asset": asset,
        "time": time,
        "overrides": _json_safe_mapping(overrides),
        "caveats": _dedupe(caveats),
        "raw_timestamps_mutated": False,
    }
    return metadata


def intraday_semantics_metadata(
    *,
    semantic_type: str,
    securities: Sequence[str] | None = None,
    fields: Sequence[str] | None = None,
    asset_hint: str | None = None,
    asset_class: str | None = None,
    currency: str | None = None,
    calendar: str | None = None,
    requested_timezone: str | None = None,
    user_timezone: str | None = None,
    exchange_timezone: str | None = None,
    session_date: str | None = None,
    source_fields: Sequence[str] | None = None,
    raw_timestamp_fields: Sequence[str] | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build metadata for intraday bars/ticks without altering raw timestamps."""

    asset = asset_class_caveats(asset_hint=asset_hint or _first_or_none(securities), asset_class=asset_class)
    time = timezone_semantics(
        granularity="intraday",
        requested_timezone=requested_timezone,
        user_timezone=user_timezone,
        exchange_timezone=exchange_timezone,
        calendar=calendar,
        session_date=session_date,
        raw_timestamp_fields=raw_timestamp_fields,
    )
    caveats = list(asset["caveats"])
    caveats.append("Intraday bars and ticks preserve Bloomberg timestamp payloads; downstream code must choose display timezone and session alignment.")

    return {
        "semantic_type": _clean_optional_string(semantic_type) or "intraday",
        "granularity": "intraday",
        "is_intraday": True,
        "securities": _clean_string_list(securities),
        "fields": _clean_string_list(fields),
        "source_fields": _clean_string_list(source_fields if source_fields is not None else fields),
        "currency": _clean_optional_string(currency),
        "asset": asset,
        "time": time,
        "overrides": _json_safe_mapping(overrides),
        "caveats": _dedupe(caveats),
        "raw_timestamps_mutated": False,
    }


def reference_semantics_metadata(
    *,
    semantic_type: str,
    securities: Sequence[str] | None = None,
    fields: Sequence[str] | None = None,
    data_shape: str = "reference",
    asset_hint: str | None = None,
    asset_class: str | None = None,
    currency: str | None = None,
    calendar: str | None = None,
    requested_timezone: str | None = None,
    user_timezone: str | None = None,
    exchange_timezone: str | None = None,
    session_date: str | None = None,
    source_fields: Sequence[str] | None = None,
    overrides: Mapping[str, Any] | None = None,
    notes: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Build metadata for point-in-time reference, bulk, and derived helper data."""

    asset = asset_class_caveats(asset_hint=asset_hint or _first_or_none(securities), asset_class=asset_class)
    shape = _clean_optional_string(data_shape) or "reference"
    base_notes = [
        "Reference and bulk data are returned as Bloomberg reports them for the selected fields, overrides, entitlement, and request time.",
        "bbg-2pc labels field, override, currency, and asset-class semantics; it does not normalize arbitrary Bloomberg fields into a universal analytics model.",
    ]
    caveats = list(asset["caveats"])
    caveats.extend(_clean_string_list(notes))

    return {
        "semantic_type": _clean_optional_string(semantic_type) or "reference_data",
        "granularity": "point_in_time",
        "data_shape": shape,
        "securities": _clean_string_list(securities),
        "fields": _clean_string_list(fields),
        "source_fields": _clean_string_list(source_fields if source_fields is not None else fields),
        "currency": _clean_optional_string(currency),
        "asset": asset,
        "time": {
            "granularity": "point_in_time",
            "requested_timezone": _clean_optional_string(requested_timezone),
            "user_timezone": _clean_optional_string(user_timezone),
            "calendar": _clean_optional_string(calendar),
            "exchange_timezone": _clean_optional_string(exchange_timezone),
            "session_date": _clean_optional_string(session_date),
            "raw_timestamps_mutated": False,
            "timezone_conversion_applied": False,
            "notes": base_notes,
        },
        "overrides": _json_safe_mapping(overrides),
        "normalization": {
            "applied": False,
            "scope": "metadata_only",
            "notes": [
                "Consumers should use output_format=records for a compact row view when supported.",
                "Financial transformations such as return construction, FX conversion, continuous futures rolls, and bond convention conversion remain caller-owned.",
            ],
        },
        "caveats": _dedupe(caveats),
        "raw_timestamps_mutated": False,
    }


def _adjustment_metadata(
    policy: str | None,
    *,
    required_for_price_history: bool,
    is_total_return: bool,
    asset_class: str,
) -> dict[str, Any]:
    applicability = _adjustment_applicability(
        asset_class,
        warning_requested=_adjustment_warning_requested(
            policy,
            required_for_price_history=required_for_price_history,
            is_total_return=is_total_return,
        ),
    )
    return {
        "policy": policy,
        "required_for_price_history": bool(required_for_price_history),
        "request_elements": historical_adjustment_flags(policy),
        "is_total_return_adjustment": False,
        "applicability": applicability,
        "notes": _adjustment_notes(
            policy,
            required_for_price_history=required_for_price_history,
            is_total_return=is_total_return,
        )
        + applicability["warnings"],
    }


def _adjustment_applicability(asset_class: str, *, warning_requested: bool) -> dict[str, Any]:
    normalized = asset_class if asset_class in _ASSET_CLASS_CAVEATS else "unknown"
    allowed = normalized in _CORPORATE_ACTION_ADJUSTMENT_ASSET_CLASSES
    warning_required = warning_requested and normalized in _PRICE_ADJUSTMENT_WARNING_ASSET_CLASSES
    warnings: list[str] = []
    if warning_required:
        warnings.append(
            f"Split/dividend corporate-action price adjustment is not generally applicable to {normalized} workflows; verify the Bloomberg field, override, and instrument convention before using adjusted prices."
        )

    return {
        "asset_class": normalized,
        "corporate_action_price_adjustment": {
            "allowed": allowed,
            "applies_to": ["equity", "etf", "fund"],
            "description": "Corporate-action price adjustment for split and dividend effects on exchange-traded equity-like price history.",
        },
        "split_price_adjustment": {
            "applicable": allowed,
            "warning_required": warning_required,
        },
        "dividend_price_adjustment": {
            "applicable": allowed,
            "warning_required": warning_required,
        },
        "warning_required": warning_required,
        "warnings": warnings,
    }


def _adjustment_warning_requested(
    policy: str | None,
    *,
    required_for_price_history: bool,
    is_total_return: bool,
) -> bool:
    if is_total_return or not required_for_price_history:
        return False
    return policy in _PRICE_ADJUSTMENT_WARNING_POLICIES


def _adjustment_notes(policy: str | None, *, required_for_price_history: bool, is_total_return: bool) -> list[str]:
    if not required_for_price_history:
        if is_total_return:
            return ["Price-history adjustment is not required for total-return field workflows."]
        return ["Price-history adjustment is not required for this non-price semantic workflow."]
    if policy is None:
        return ["No explicit adjustment policy was provided; long-horizon price workflows should choose raw, split, split_and_dividend, or terminal_default."]
    if policy == "raw":
        return ["Raw history does not apply split or dividend adjustment."]
    if policy == "split":
        return ["Split-adjusted history handles split/consolidation effects but not cash dividends."]
    if policy == "split_and_dividend":
        return ["Split-and-dividend adjusted history handles split and cash-dividend adjustment flags but remains a price-history series."]
    if policy == "terminal_default":
        return ["terminal_default delegates adjustment behavior to Bloomberg DPDF/default terminal settings."]
    return []


def _metadata_is_price_history(semantic_type: Any) -> bool:
    normalized = (_clean_optional_string(semantic_type) or "").lower()
    return normalized in {"price_history", "historical_data", "corporate_action_audit"}


def _normalize_asset_class(value: str | None) -> str | None:
    text = _clean_optional_string(value)
    if text is None:
        return None
    normalized = text.lower().replace("-", "_")
    normalized = "_".join(normalized.split())
    return _ASSET_CLASS_ALIASES.get(normalized) or _ASSET_CLASS_ALIASES.get(text.lower())


def _infer_asset_class(asset_hint: str | None) -> str:
    text = (_clean_optional_string(asset_hint) or "").lower()
    if not text:
        return "unknown"

    if " option" in text or " opt" in text or any(token in text for token in [" curncy option", " equity option"]):
        return "option"
    if " crypto" in text or " xbt" in text or " btc" in text or " eth" in text or text.endswith("crypto"):
        return "crypto"
    if " curncy" in text or " fx" in text or "forex" in text:
        return "fx"
    if " index" in text or text.endswith(" idx"):
        return "index"
    if " comdty" in text or " future" in text or " futures" in text:
        return "futures"
    if " corp" in text or " govt" in text or " mtge" in text or " muni" in text or " bond" in text:
        return "bond"
    if " etf" in text:
        return "etf"
    if " fund" in text or " mutual fund" in text:
        return "fund"
    if " equity" in text:
        return "equity"
    return "unknown"


def _clean_optional_string(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _clean_string_list(values: Sequence[Any] | None) -> list[str]:
    if values is None:
        return []
    if isinstance(values, (str, bytes)):
        values = [values]
    return [text for value in values if (text := _clean_optional_string(value)) is not None]


def _first_or_none(values: Sequence[Any] | None) -> str | None:
    cleaned = _clean_string_list(values)
    return cleaned[0] if cleaned else None


def _json_safe_mapping(values: Mapping[str, Any] | None) -> dict[str, Any]:
    if not values:
        return {}
    return {str(key): _json_safe_value(value) for key, value in values.items()}


def _json_safe_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_safe_value(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_json_safe_value(item) for item in value]
    return str(value)


def _dedupe(values: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


__all__ = [
    "asset_class_caveats",
    "history_semantics_metadata",
    "intraday_semantics_metadata",
    "reference_semantics_metadata",
    "timezone_semantics",
]
