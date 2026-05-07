from __future__ import annotations

from datetime import date, datetime, timezone
import re
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_COMPACT_DATE_RE = re.compile(r"^\d{8}$")
_SESSION_DATE_FIELD_NAMES = {
    "date",
    "session_date",
    "trade_date",
    "business_date",
    "calendar_date",
    "pricing_date",
}


def time_contract_metadata(
    granularity: str,
    *,
    requested_timezone: str | None = None,
    user_timezone: str | None = None,
    exchange_timezone: str | None = None,
    calendar: str | None = None,
    session_date: str | None = None,
) -> dict[str, Any]:
    """Return JSON-serializable metadata for Bloomberg date/time semantics."""

    normalized_granularity = _normalize_granularity(granularity)
    date_fields_are_session_dates = normalized_granularity in {"daily", "session", "historical"}
    notes = [
        "Bloomberg temporal payloads are labeled without mutating raw values.",
        "No timezone conversion is applied by this contract helper.",
    ]
    if date_fields_are_session_dates:
        notes.append("Date-only fields are session-date labels and are not UTC midnight instants.")
    elif normalized_granularity == "intraday":
        notes.append("Intraday timestamp fields preserve their source timezone semantics.")
    else:
        notes.append("Point-in-time temporal fields preserve their source date or timezone semantics.")
    if session_date is not None:
        notes.append("session_date is a workflow label and does not imply timestamp conversion.")
    if user_timezone is not None:
        notes.append("user_timezone is a presentation layer for derived labels; raw Bloomberg timestamps are not mutated.")

    return {
        "contract": "bbg2pc.time_contract",
        "contract_version": 1,
        "granularity": normalized_granularity,
        "requested_timezone": _clean_optional_string(requested_timezone),
        "user_timezone": _clean_optional_string(user_timezone),
        "exchange_timezone": _clean_optional_string(exchange_timezone),
        "calendar": _clean_optional_string(calendar),
        "session_date": _clean_optional_string(session_date),
        "date_fields_are_session_dates": date_fields_are_session_dates,
        "raw_timestamps_mutated": False,
        "timezone_conversion_applied": False,
        "notes": notes,
    }


def classify_temporal_value(
    value: Any,
    *,
    field_name: str | None = None,
    user_timezone: str | None = None,
) -> dict[str, Any]:
    """Classify a possible Bloomberg date/time value without changing it."""

    base = {
        "field_name": _clean_optional_string(field_name),
        "source_value": _json_safe_value(value),
        "source_type": type(value).__name__,
        "raw_timestamps_mutated": False,
        "timezone_conversion_applied": False,
    }

    if isinstance(value, datetime):
        return _classify_datetime(value, base, user_timezone=user_timezone)
    if isinstance(value, date):
        return _date_classification(value, base, field_name=field_name, source_format="date_object")
    if isinstance(value, str):
        return _classify_string(value, base, field_name=field_name, user_timezone=user_timezone)

    return {
        **base,
        "temporal_kind": "unknown",
        "source_timezone_kind": "none",
        "valid": False,
        "notes": ["Value is not recognized as a Bloomberg temporal payload."],
    }


def annotate_record_time_contract(
    record: Mapping[str, Any],
    *,
    granularity: str,
    requested_timezone: str | None = None,
    user_timezone: str | None = None,
    exchange_timezone: str | None = None,
    calendar: str | None = None,
    session_date: str | None = None,
) -> dict[str, Any]:
    """Attach time-contract labels for temporal-looking fields in a record."""

    classifications: dict[str, Any] = {}
    for key, value in record.items():
        classification = classify_temporal_value(value, field_name=str(key), user_timezone=user_timezone)
        if classification["temporal_kind"] != "unknown" or _looks_temporal_field(key):
            classifications[str(key)] = classification

    return {
        "time_contract": time_contract_metadata(
            granularity,
            requested_timezone=requested_timezone,
            user_timezone=user_timezone,
            exchange_timezone=exchange_timezone,
            calendar=calendar,
            session_date=session_date,
        ),
        "temporal_fields": classifications,
        "raw_timestamps_mutated": False,
        "timezone_conversion_applied": False,
    }


def _classify_string(
    value: str,
    base: dict[str, Any],
    *,
    field_name: str | None,
    user_timezone: str | None,
) -> dict[str, Any]:
    text = value.strip()
    if not text:
        return {
            **base,
            "temporal_kind": "unknown",
            "source_timezone_kind": "none",
            "valid": False,
            "notes": ["Empty string is not a temporal value."],
        }

    if _DATE_ONLY_RE.fullmatch(text):
        try:
            parsed = date.fromisoformat(text)
        except ValueError:
            return _invalid_classification(base, source_timezone_kind="none", reason="Invalid ISO date.")
        return _date_classification(parsed, base, field_name=field_name, source_format="iso_date")

    if _COMPACT_DATE_RE.fullmatch(text):
        try:
            parsed = datetime.strptime(text, "%Y%m%d").date()
        except ValueError:
            return _invalid_classification(base, source_timezone_kind="none", reason="Invalid Bloomberg compact date.")
        return _date_classification(parsed, base, field_name=field_name, source_format="bloomberg_compact_date")

    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed_dt = datetime.fromisoformat(normalized)
    except ValueError:
        return _invalid_classification(base, source_timezone_kind="unknown", reason="String is not a supported ISO date/time.")
    return _classify_datetime(parsed_dt, base, user_timezone=user_timezone)


def _classify_datetime(value: datetime, base: dict[str, Any], *, user_timezone: str | None) -> dict[str, Any]:
    iso_value = value.isoformat()
    if value.tzinfo is None or value.utcoffset() is None:
        return {
            **base,
            "temporal_kind": "local_or_unspecified",
            "source_timezone_kind": "naive",
            "timestamp": iso_value,
            "valid": True,
            "notes": ["Naive datetime is local or unspecified; it is not treated as UTC."],
        }

    utc_value = value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    user_zone, user_timestamp, user_note = _user_timestamp(value, user_timezone)
    offset = value.utcoffset()
    source_timezone_kind = "utc" if offset is not None and offset.total_seconds() == 0 else "offset"
    classification = {
        **base,
        "temporal_kind": "timestamp",
        "source_timezone_kind": source_timezone_kind,
        "timestamp": iso_value,
        "timestamp_utc": utc_value,
        "valid": True,
        "notes": ["UTC timestamp is derived only for labeling; the source value is unchanged."],
    }
    if user_zone is not None:
        classification["user_timezone"] = user_zone
    if user_timestamp is not None:
        classification["timestamp_user"] = user_timestamp
        classification["notes"].append("User-timezone timestamp is derived for display only; the source value is unchanged.")
    if user_note is not None:
        classification["notes"].append(user_note)
    return classification


def _user_timestamp(value: datetime, user_timezone: str | None) -> tuple[str | None, str | None, str | None]:
    zone_name = _clean_optional_string(user_timezone)
    if zone_name is None:
        return None, None, None
    try:
        zone = ZoneInfo(zone_name)
    except ZoneInfoNotFoundError:
        return zone_name, None, "user_timezone is not a recognized IANA timezone in this Python environment."
    return zone_name, value.astimezone(zone).isoformat(), None


def _date_classification(
    value: date,
    base: dict[str, Any],
    *,
    field_name: str | None,
    source_format: str,
) -> dict[str, Any]:
    temporal_kind = "session_date" if _is_session_date_field(field_name) else "date"
    return {
        **base,
        "temporal_kind": temporal_kind,
        "source_timezone_kind": "none",
        "date": value.isoformat(),
        "source_format": source_format,
        "valid": True,
        "notes": ["Date-only values are calendar/session labels, not UTC instants."],
    }


def _invalid_classification(base: dict[str, Any], *, source_timezone_kind: str, reason: str) -> dict[str, Any]:
    return {
        **base,
        "temporal_kind": "unknown",
        "source_timezone_kind": source_timezone_kind,
        "valid": False,
        "notes": [reason],
    }


def _normalize_granularity(value: Any) -> str:
    text = str(value).strip().lower().replace("-", "_")
    text = "_".join(text.split())
    if not text:
        raise ValueError("granularity is required.")
    return text


def _is_session_date_field(field_name: str | None) -> bool:
    text = _clean_optional_string(field_name)
    if text is None:
        return False
    normalized = text.lower()
    return normalized in _SESSION_DATE_FIELD_NAMES or normalized.endswith("_date")


def _looks_temporal_field(field_name: Any) -> bool:
    text = str(field_name).strip().lower()
    return "date" in text or "time" in text or "timestamp" in text


def _clean_optional_string(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _json_safe_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _json_safe_value(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_json_safe_value(item) for item in value]
    return str(value)


__all__ = [
    "annotate_record_time_contract",
    "classify_temporal_value",
    "time_contract_metadata",
]
