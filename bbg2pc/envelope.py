from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping

SCHEMA_VERSION = "bbg2pc.response.v1"


def _clone_payload(value: Any) -> Any:
    try:
        return deepcopy(value)
    except Exception:
        if isinstance(value, Mapping):
            return dict(value)
        return list(value) if isinstance(value, list) else value


def _normalize_issues(issues: Any) -> list[Any]:
    if issues is None:
        return []
    if isinstance(issues, list):
        return _clone_payload(issues)
    if isinstance(issues, tuple):
        return _clone_payload(list(issues))
    return _clone_payload([issues])


def _normalize_meta(meta: Any) -> dict[str, Any]:
    if meta is None:
        return {}
    if isinstance(meta, Mapping):
        return _clone_payload(meta)
    return {"value": _clone_payload(meta)}


def success_envelope(data: Any, *, meta: Any = None, issues: Any = None) -> dict[str, Any]:
    return {
        "ok": True,
        "schema_version": SCHEMA_VERSION,
        "data": _clone_payload(data),
        "issues": _normalize_issues(issues),
        "meta": _normalize_meta(meta),
    }


def error_envelope(
    message: str,
    *,
    code: str = "UNKNOWN",
    origin: str = "unknown",
    retryable: bool = False,
    http_status: int | None = None,
    details: Any = None,
    helpdesk_contact: Any = None,
    meta: Any = None,
    raw_error: Any = None,
) -> dict[str, Any]:
    return {
        "ok": False,
        "schema_version": SCHEMA_VERSION,
        "data": None,
        "issues": [],
        "error": {
            "message": str(message),
            "code": str(code),
            "origin": str(origin),
            "retryable": bool(retryable),
            "http_status": http_status,
            "details": _clone_payload(details),
            "helpdesk_contact": _clone_payload(helpdesk_contact),
            "raw_error": _clone_payload(raw_error),
        },
        "meta": _normalize_meta(meta),
    }
