from __future__ import annotations

from numbers import Real
from typing import Any, Mapping


POLICIES = ("raw", "split", "split_and_dividend")
NUMERIC_ABSOLUTE_TOLERANCE = 1e-9
NUMERIC_RELATIVE_TOLERANCE = 1e-9


def compare_bdh_adjustment_payloads(
    *,
    raw_payload: Mapping[str, Any],
    split_payload: Mapping[str, Any],
    split_and_dividend_payload: Mapping[str, Any],
    fields: list[str] | None = None,
) -> dict[str, Any]:
    """Compare three BDH payloads across raw, split, and split+dividend policies."""

    normalized_payloads = {
        "raw": _normalize_bdh_payload(raw_payload),
        "split": _normalize_bdh_payload(split_payload),
        "split_and_dividend": _normalize_bdh_payload(split_and_dividend_payload),
    }
    securities = _merge_ordered(
        normalized_payloads["raw"]["security_order"],
        normalized_payloads["split"]["security_order"],
        normalized_payloads["split_and_dividend"]["security_order"],
    )

    security_reports: list[dict[str, Any]] = []
    divergence_count = 0
    issue_count = 0

    for security in securities:
        policy_results = {
            policy: normalized_payloads[policy]["results_by_security"].get(security)
            for policy in POLICIES
        }
        security_issues: list[dict[str, Any]] = []
        missing_security_policies = [policy for policy, result in policy_results.items() if result is None]
        if missing_security_policies:
            security_issues.append({"issue": "missing_security", "policies": missing_security_policies})

        security_errors = {
            policy: result["security_error"]
            for policy, result in policy_results.items()
            if result is not None and result["security_error"] is not None
        }
        if security_errors:
            security_issues.append({"issue": "security_error", "policies": sorted(security_errors), "details": security_errors})

        field_names = list(fields) if fields else _merge_ordered(
            *(result["field_order"] for result in policy_results.values() if result is not None)
        )
        field_reports: list[dict[str, Any]] = []

        for field_name in field_names:
            field_report = _compare_field(policy_results, field_name)
            field_reports.append(field_report)
            divergence_count += field_report["divergence_count"]
            issue_count += len(field_report["issues"])

        issue_count += len(security_issues)
        security_reports.append(
            {
                "security": security,
                "issues": security_issues,
                "field_count": len(field_reports),
                "divergence_count": sum(report["divergence_count"] for report in field_reports),
                "fields": field_reports,
            }
        )

    return {
        "policies": list(POLICIES),
        "security_count": len(security_reports),
        "divergence_count": divergence_count,
        "issue_count": issue_count,
        "securities": security_reports,
    }


def _compare_field(policy_results: Mapping[str, Mapping[str, Any] | None], field_name: str) -> dict[str, Any]:
    rows_by_policy = {
        policy: (result["rows_by_date"] if result is not None else {})
        for policy, result in policy_results.items()
    }
    all_dates = sorted(
        {
            date
            for rows_by_date in rows_by_policy.values()
            for date, row in rows_by_date.items()
            if field_name in row
        }
    )
    issues: list[dict[str, Any]] = []
    divergences: list[dict[str, Any]] = []
    impact_counts = {
        "split": 0,
        "dividend": 0,
        "split_and_dividend": 0,
        "unclassified": 0,
    }

    for date in all_dates:
        row_presence = {
            policy: rows_by_policy[policy].get(date)
            for policy in POLICIES
        }
        missing_row_policies = [
            policy
            for policy, row in row_presence.items()
            if row is None or field_name not in row
        ]
        if missing_row_policies:
            issues.append({"date": date, "issue": "missing_row", "policies": missing_row_policies})
            continue

        values = {policy: row_presence[policy][field_name] for policy in POLICIES}
        null_policies = [policy for policy, value in values.items() if value is None]
        if null_policies:
            issues.append({"date": date, "issue": "null_value", "policies": null_policies})
            continue
        if not _values_diverge(values.values()):
            continue

        impact = _classify_impact(values)
        impact_counts[impact] += 1
        divergences.append(
            {
                "date": date,
                "impact": impact,
                "impact_confidence": _impact_confidence(values, impact),
                "values": values,
                "differences": _difference_map(values),
                "difference_tolerances": _difference_tolerance_map(values),
                "split_ratio_estimate": _split_ratio_estimate(values),
                "cash_adjustment_delta": _cash_adjustment_delta(values),
            }
        )

    return {
        "field": field_name,
        "date_count": len(all_dates),
        "divergence_count": len(divergences),
        "divergence_dates": [item["date"] for item in divergences],
        "impact_counts": impact_counts,
        "issues": issues,
        "divergences": divergences,
    }


def _normalize_bdh_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    results = _bdh_results(payload)
    if not results:
        raise ValueError("BDH payload must contain a list of results.")

    security_order: list[str] = []
    results_by_security: dict[str, dict[str, Any]] = {}

    for result in results:
        if not isinstance(result, Mapping):
            raise ValueError("Each BDH result must be an object.")
        security = str(result.get("security") or "").strip()
        if not security:
            raise ValueError("Each BDH result must include a security.")
        if security in results_by_security:
            raise ValueError(f"Duplicate security in BDH payload: {security}")

        rows = result.get("rows")
        if rows is None:
            rows = []
        if not isinstance(rows, list):
            raise ValueError(f"BDH rows for {security} must be a list.")

        field_order: list[str] = []
        seen_fields: set[str] = set()
        rows_by_date: dict[str, dict[str, Any]] = {}

        for row in rows:
            if not isinstance(row, Mapping):
                raise ValueError(f"Each BDH row for {security} must be an object.")
            date = _normalize_date(row.get("date"))
            if not date:
                raise ValueError(f"Each BDH row for {security} must include a date.")
            if date in rows_by_date:
                raise ValueError(f"Duplicate BDH row date for {security}: {date}")

            normalized_row = {str(key): value for key, value in row.items()}
            rows_by_date[date] = normalized_row
            for key in normalized_row:
                if key == "date" or key in seen_fields:
                    continue
                seen_fields.add(key)
                field_order.append(key)

        security_order.append(security)
        results_by_security[security] = {
            "security_error": result.get("security_error"),
            "rows_by_date": rows_by_date,
            "field_order": field_order,
        }

    return {"security_order": security_order, "results_by_security": results_by_security}


def _bdh_results(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    results = payload.get("results")
    if isinstance(results, list):
        return [item for item in results if isinstance(item, Mapping)]

    messages = payload.get("messages")
    if not isinstance(messages, list):
        return []
    extracted: list[Mapping[str, Any]] = []
    for message in messages:
        if not isinstance(message, Mapping):
            continue
        message_payload = message.get("payload")
        if not isinstance(message_payload, Mapping):
            continue
        security_data = message_payload.get("securityData")
        items = security_data if isinstance(security_data, list) else [security_data]
        for item in items:
            if not isinstance(item, Mapping):
                continue
            rows = item.get("fieldData") or item.get("field_data") or []
            extracted.append(
                {
                    "security": item.get("security"),
                    "rows": rows if isinstance(rows, list) else [],
                    "field_exceptions": item.get("fieldExceptions") or item.get("field_exceptions") or [],
                    "security_error": item.get("securityError") or item.get("security_error"),
                }
            )
    return extracted


def _normalize_date(value: Any) -> str:
    text = str(value or "").strip()
    if "T" in text:
        text = text.split("T", 1)[0]
    return text


def _difference_map(values: Mapping[str, Any]) -> dict[str, dict[str, float | None]]:
    pairs = (
        ("raw_to_split", "raw", "split"),
        ("split_to_split_and_dividend", "split", "split_and_dividend"),
        ("raw_to_split_and_dividend", "raw", "split_and_dividend"),
    )
    differences: dict[str, dict[str, float | None]] = {}
    for key, left_policy, right_policy in pairs:
        difference = _difference(values[left_policy], values[right_policy])
        if difference is not None:
            differences[key] = difference
    return differences


def _difference(left: Any, right: Any) -> dict[str, float | None] | None:
    if not (_is_numeric(left) and _is_numeric(right)):
        return None
    absolute = round(float(right) - float(left), 12)
    percent = None if float(left) == 0.0 else round(absolute / float(left), 12)
    return {"absolute": absolute, "percent": percent}


def _classify_impact(values: Mapping[str, Any]) -> str:
    if not all(_is_numeric(values[policy]) for policy in POLICIES):
        return "unclassified"

    raw_value = values["raw"]
    split_value = values["split"]
    split_and_dividend_value = values["split_and_dividend"]
    raw_matches_split = _numeric_within_tolerance(raw_value, split_value)
    split_matches_adjusted = _numeric_within_tolerance(split_value, split_and_dividend_value)

    if not raw_matches_split and split_matches_adjusted:
        return "split"
    if raw_matches_split and not split_matches_adjusted:
        return "dividend"
    if not raw_matches_split and not split_matches_adjusted:
        return "split_and_dividend"
    return "unclassified"


def _impact_confidence(values: Mapping[str, Any], impact: str) -> str:
    if not all(_is_numeric(values[policy]) for policy in POLICIES):
        return "low"

    meaningful_differences = [
        not _numeric_within_tolerance(values[left_policy], values[right_policy])
        for left_policy, right_policy in (
            ("raw", "split"),
            ("split", "split_and_dividend"),
            ("raw", "split_and_dividend"),
        )
    ]
    if not any(meaningful_differences):
        return "low"
    if impact == "unclassified":
        return "medium"
    return "high"


def _difference_tolerance_map(values: Mapping[str, Any]) -> dict[str, dict[str, float | bool]]:
    pairs = (
        ("raw_to_split", "raw", "split"),
        ("split_to_split_and_dividend", "split", "split_and_dividend"),
        ("raw_to_split_and_dividend", "raw", "split_and_dividend"),
    )
    tolerances: dict[str, dict[str, float | bool]] = {}
    for key, left_policy, right_policy in pairs:
        left = values[left_policy]
        right = values[right_policy]
        if not (_is_numeric(left) and _is_numeric(right)):
            continue
        tolerances[key] = {
            "absolute_tolerance": NUMERIC_ABSOLUTE_TOLERANCE,
            "relative_tolerance": NUMERIC_RELATIVE_TOLERANCE,
            "within_tolerance": _numeric_within_tolerance(left, right),
        }
    return tolerances


def _split_ratio_estimate(values: Mapping[str, Any]) -> float | None:
    raw_value = values["raw"]
    split_value = values["split"]
    if not (_is_numeric(raw_value) and _is_numeric(split_value)):
        return None
    if _numeric_within_tolerance(raw_value, split_value) or float(split_value) == 0.0:
        return None
    return round(float(raw_value) / float(split_value), 12)


def _cash_adjustment_delta(values: Mapping[str, Any]) -> float | None:
    split_value = values["split"]
    split_and_dividend_value = values["split_and_dividend"]
    if not (_is_numeric(split_value) and _is_numeric(split_and_dividend_value)):
        return None
    difference = float(split_and_dividend_value) - float(split_value)
    if _numeric_within_tolerance(split_value, split_and_dividend_value):
        return 0.0
    return round(difference, 12)


def _numeric_within_tolerance(left: Any, right: Any) -> bool:
    if not (_is_numeric(left) and _is_numeric(right)):
        return left == right
    left_value = float(left)
    right_value = float(right)
    absolute_difference = abs(right_value - left_value)
    relative_limit = NUMERIC_RELATIVE_TOLERANCE * max(abs(left_value), abs(right_value), 1.0)
    return absolute_difference <= max(NUMERIC_ABSOLUTE_TOLERANCE, relative_limit)


def _values_diverge(values: Any) -> bool:
    value_list = list(values)
    first = value_list[0]
    return any(value != first for value in value_list[1:])


def _is_numeric(value: Any) -> bool:
    return isinstance(value, Real) and not isinstance(value, bool)


def _merge_ordered(*groups: list[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for item in group:
            if item in seen:
                continue
            seen.add(item)
            merged.append(item)
    return merged


__all__ = ["compare_bdh_adjustment_payloads"]
