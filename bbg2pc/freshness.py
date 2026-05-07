"""Cache freshness policy helpers for Bloomberg request semantics."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Mapping, Sequence


_LONG_LIVED_SECONDS = 30 * 24 * 60 * 60
_STATIC_REFERENCE_SECONDS = 24 * 60 * 60
_MEDIUM_SECONDS = 6 * 60 * 60
_SHORT_SECONDS = 5 * 60
_VOLATILE_SECONDS = 60
_NO_CACHE_SECONDS = 0

_VOLATILE_FIELD_NAMES = {
    "ASK",
    "ASK_PRICE",
    "BID",
    "BID_PRICE",
    "CHG_PCT_1D",
    "LAST_PRICE",
    "PX_ASK",
    "PX_BID",
    "PX_LAST",
    "PX_MID",
    "PX_OPEN",
    "PX_VOLUME",
    "RT_PX_LAST",
    "VOLUME",
}

_REALTIME_MARKERS = ("realtime", "real_time", "stream", "subscription", "subscribe")
_SCHEMA_MARKERS = (
    "capabilities",
    "capability",
    "schema",
    "service",
    "services",
    "template",
    "validate",
)
_INTRADAY_MARKERS = ("intraday", "tick", "ticks", "bar", "bars")
_BULK_MEDIUM_MARKERS = (
    "bds",
    "bulk",
    "holding",
    "holdings",
    "dividend",
    "dividends",
    "corporate_action",
    "corporate_actions",
)


def freshness_policy(
    operation: str,
    *,
    fields: Sequence[str] | None = None,
    semantic_type: str | None = None,
    asset_class: str | None = None,
) -> dict[str, Any]:
    """Return an auditable JSON-safe cache policy for a Bloomberg operation."""

    normalized_operation = _normalize_text(operation)
    normalized_semantic_type = _normalize_text(semantic_type)
    field_names = _clean_fields(fields)
    volatile_fields = _volatile_fields(field_names)
    context = " ".join(part for part in (normalized_operation, normalized_semantic_type) if part)

    if _contains_any(context, _REALTIME_MARKERS):
        return _policy(
            cacheable=False,
            max_age_seconds=_NO_CACHE_SECONDS,
            policy="no_cache_realtime",
            reason="Realtime streams and subscriptions are event flows, not reusable point-in-time payloads.",
            volatile_fields=volatile_fields,
            caveats=[
                "Do not satisfy realtime or subscription requests from cache.",
                "Consumers should use the live stream metadata timestamps for event freshness.",
            ],
        )

    if _contains_any(context, _SCHEMA_MARKERS):
        return _policy(
            cacheable=True,
            max_age_seconds=_LONG_LIVED_SECONDS,
            policy="long_lived_metadata",
            reason="Schema, service, capability, and request-template metadata changes infrequently.",
            volatile_fields=volatile_fields,
            caveats=[
                "Refresh after bridge upgrades, Bloomberg API changes, entitlement changes, or operator suspicion that advertised capabilities changed.",
            ],
        )

    if _is_bdh(normalized_operation) or normalized_semantic_type in {"historical_data", "price_history", "total_return_history"}:
        return _history_policy(fields=field_names)

    if _contains_any(context, _INTRADAY_MARKERS):
        return _policy(
            cacheable=True,
            max_age_seconds=_SHORT_SECONDS,
            policy="short_lived_intraday",
            reason="Intraday bar and tick requests are cacheable only briefly because late prints and session updates can change recent data.",
            volatile_fields=volatile_fields,
            caveats=[
                "Use shorter freshness for active sessions and rerun live requests when exact market-state reconstruction matters.",
            ],
        )

    if _is_bdp(normalized_operation) or normalized_semantic_type == "reference_data":
        if volatile_fields:
            return _policy(
                cacheable=True,
                max_age_seconds=_VOLATILE_SECONDS,
                policy="volatile_reference",
                reason="BDP/reference requests include price-like fields that can change during the trading session.",
                volatile_fields=volatile_fields,
                caveats=[
                    "Mixed static and volatile field requests inherit the volatile freshness policy.",
                    "A cached hit is only as current as the request timestamp attached by the caller.",
                ],
            )
        return _policy(
            cacheable=True,
            max_age_seconds=_STATIC_REFERENCE_SECONDS,
            policy="static_reference",
            reason="BDP/reference requests with no known volatile fields usually describe identifiers, names, classifications, or other slow-moving attributes.",
            volatile_fields=[],
            caveats=[
                "Corporate events, ticker changes, index rebalances, and entitlement changes can still update static-looking reference data.",
            ],
        )

    if _contains_any(context, _BULK_MEDIUM_MARKERS):
        return _policy(
            cacheable=True,
            max_age_seconds=_MEDIUM_SECONDS,
            policy="medium_lived_bulk_events",
            reason="Bulk, holdings, dividend, and corporate-action style data is cacheable but can be revised or restated.",
            volatile_fields=volatile_fields,
            caveats=[
                "Holdings may lag sponsor publication schedules and can change after rebalance or creation/redemption activity.",
                "Dividend and corporate-action records can be amended; rerun when audit-grade event detail is required.",
            ],
        )

    return _policy(
        cacheable=True,
        max_age_seconds=_SHORT_SECONDS,
        policy="conservative_default",
        reason="Unknown Bloomberg operation; using a short conservative cache window until explicit semantics are supplied.",
        volatile_fields=volatile_fields,
        caveats=[
            "Integrator should add a specific freshness policy before relying on cache behavior for this operation.",
        ],
    )


def freshness_policy_for_request(key_or_payload: Mapping[str, Any]) -> dict[str, Any]:
    """Derive a freshness policy from a request key or payload mapping."""

    operation = _first_string(
        key_or_payload,
        "operation",
        "tool",
        "tool_name",
        "name",
        "request_type",
        "requestType",
    )
    arguments = key_or_payload.get("arguments")
    nested = arguments if isinstance(arguments, Mapping) else {}
    fields = _extract_fields(key_or_payload, nested)
    semantic_type = _first_string(key_or_payload, "semantic_type", "semanticType")
    if semantic_type is None:
        semantic_type = _first_string(nested, "semantic_type", "semanticType")
    asset_class = _first_string(key_or_payload, "asset_class", "assetClass")
    if asset_class is None:
        asset_class = _first_string(nested, "asset_class", "assetClass")

    policy = freshness_policy(
        operation or "unknown",
        fields=fields,
        semantic_type=semantic_type,
        asset_class=asset_class,
    )

    normalized_operation = _normalize_text(operation)
    normalized_semantic_type = _normalize_text(semantic_type)
    if _is_bdh(normalized_operation) or normalized_semantic_type in {"historical_data", "price_history", "total_return_history"}:
        return _history_policy(
            fields=fields,
            start_date=_extract_date(key_or_payload, nested, "start_date", "startDate", "start"),
            end_date=_extract_date(key_or_payload, nested, "end_date", "endDate", "end"),
        )

    return policy


def _history_policy(
    *,
    fields: Sequence[str] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, Any]:
    volatile_fields = _volatile_fields(_clean_fields(fields))
    today = datetime.now(timezone.utc).date()
    effective_end = end_date or today
    recent_cutoff = today.toordinal() - 31
    is_recent = effective_end.toordinal() >= recent_cutoff
    includes_current_window = start_date is None or start_date.toordinal() >= recent_cutoff

    if is_recent or includes_current_window:
        return _policy(
            cacheable=True,
            max_age_seconds=_SHORT_SECONDS,
            policy="recent_history",
            reason="Historical requests that include current or recent dates can be revised by late prices, corrections, corporate actions, or adjustment changes.",
            volatile_fields=volatile_fields,
            caveats=[
                "Recent BDH/history windows should be refreshed more often than archived ranges.",
                "Adjusted price history is not total return unless the requesting tool explicitly provides total-return semantics.",
            ],
        )

    return _policy(
        cacheable=True,
        max_age_seconds=_STATIC_REFERENCE_SECONDS,
        policy="historical_archive",
        reason="Old historical windows are generally stable but can still change after corrections, restatements, or adjustment-policy changes.",
        volatile_fields=volatile_fields,
        caveats=[
            "Archive cache hits should be invalidated after split/dividend adjustment policy changes or when audit reconciliation disagrees with Bloomberg.",
            "Adjusted price history is not total return unless the requesting tool explicitly provides total-return semantics.",
        ],
    )


def _policy(
    *,
    cacheable: bool,
    max_age_seconds: int,
    policy: str,
    reason: str,
    volatile_fields: Sequence[str],
    caveats: Sequence[str],
) -> dict[str, Any]:
    return {
        "cacheable": bool(cacheable),
        "max_age_seconds": int(max_age_seconds),
        "policy": str(policy),
        "reason": str(reason),
        "volatile_fields": list(volatile_fields),
        "caveats": list(caveats),
    }


def _normalize_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip().lower().replace("-", "_")


def _contains_any(text: str, markers: Sequence[str]) -> bool:
    return any(marker in text for marker in markers)


def _is_bdp(operation: str) -> bool:
    return operation in {"bdp", "bbg_bdp", "reference_data"}


def _is_bdh(operation: str) -> bool:
    return operation in {"bdh", "bbg_bdh", "historical_data", "price_history"}


def _clean_fields(fields: Sequence[str] | None) -> list[str]:
    if fields is None:
        return []
    return [str(field).strip().upper() for field in fields if str(field).strip()]


def _volatile_fields(fields: Sequence[str]) -> list[str]:
    return [field for field in fields if field in _VOLATILE_FIELD_NAMES]


def _first_string(mapping: Mapping[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = mapping.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _extract_fields(primary: Mapping[str, Any], nested: Mapping[str, Any]) -> list[str]:
    for mapping in (primary, nested):
        value = mapping.get("fields")
        if isinstance(value, str):
            return [value]
        if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray, str)):
            return [str(field) for field in value]
    return []


def _extract_date(primary: Mapping[str, Any], nested: Mapping[str, Any], *keys: str) -> date | None:
    for mapping in (primary, nested):
        for key in keys:
            parsed = _parse_date(mapping.get(key))
            if parsed is not None:
                return parsed
    return None


def _parse_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    return None
