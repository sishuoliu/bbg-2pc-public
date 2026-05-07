from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any


def total_return_response_check(payload: Any, field: str) -> dict[str, Any]:
    securities = list(iter_bdh_security_payloads(payload))
    checks = [total_return_security_check(item, field) for item in securities]
    usable = any(item["status"] == "usable" for item in checks)
    return {
        "method": "bdh_response_inspection",
        "field": field,
        "usable": usable,
        "security_count": len(checks),
        "securities": checks,
    }


def iter_bdh_security_payloads(payload: Any) -> Iterable[Mapping[str, Any]]:
    if not isinstance(payload, Mapping):
        return

    results = payload.get("results")
    if isinstance(results, list):
        for item in results:
            if isinstance(item, Mapping):
                yield item
        return

    messages = payload.get("messages")
    if not isinstance(messages, list):
        return
    for message in messages:
        if not isinstance(message, Mapping):
            continue
        message_payload = message.get("payload")
        if not isinstance(message_payload, Mapping):
            continue
        security_data = message_payload.get("securityData")
        if isinstance(security_data, Mapping):
            yield security_data
        elif isinstance(security_data, list):
            for item in security_data:
                if isinstance(item, Mapping):
                    yield item


def total_return_security_check(item: Mapping[str, Any], field: str) -> dict[str, Any]:
    security = str(item.get("security") or "")
    security_error = item.get("security_error") or item.get("securityError")
    field_exceptions = item.get("field_exceptions") or item.get("fieldExceptions") or []
    rows = item.get("rows") or item.get("fieldData") or item.get("field_data") or []
    rows_list = rows if isinstance(rows, list) else []
    values = [row.get(field) for row in rows_list if isinstance(row, Mapping) and field in row]
    non_null_values = [value for value in values if value not in (None, "")]
    if security_error:
        status = "security_error"
    elif field_exceptions:
        status = "field_exception"
    elif not rows_list:
        status = "empty_rows"
    elif not values:
        status = "field_missing"
    elif not non_null_values:
        status = "all_null"
    else:
        status = "usable"
    return {
        "security": security,
        "status": status,
        "row_count": len(rows_list),
        "non_null_value_count": len(non_null_values),
        "has_security_error": bool(security_error),
        "field_exception_count": len(field_exceptions) if isinstance(field_exceptions, list) else 1,
    }


__all__ = [
    "iter_bdh_security_payloads",
    "total_return_response_check",
    "total_return_security_check",
]
