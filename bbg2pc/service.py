from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import hashlib
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping

from bbg2pc.adjustment import historical_adjustment_flags, normalize_historical_adjustment

DEFAULT_TIMEOUT_SECONDS = 300
DEFAULT_BQNT_PYTHON = Path(r"C:\blp\bqnt\environments\bqnt-3\python.exe")
DEFAULT_INDEX_MEMBERS_FIELD = "INDX_MEMBERS"
DEFAULT_ETF_HOLDINGS_FIELD = "ETF_UNDL_HOLDINGS"
DEFAULT_CHAIN_FIELD = "CHAIN_TICKERS"
DEFAULT_BOND_ANALYTICS_FIELDS = [
    "PX_LAST",
    "YLD_YTM_MID",
    "DUR_ADJ_MID",
    "CONVEXITY",
    "OAS_SPREAD_MID",
    "Z_SPRD_MID",
    "ASW_SPREAD_MID",
    "CRNCY",
]
KNOWN_BLOOMBERG_SERVICES = [
    "//blp/refdata",
    "//blp/apiflds",
    "//blp/instruments",
    "//blp/mktdata",
    "//blp/mktbar",
    "//blp/news",
    "//blp/mktnews",
]


def resolve_bloomberg_subprocess_python() -> tuple[Path, str]:
    """Pick the interpreter that runs blpapi subprocess scripts.

    Order: ``BLOOMBERG_BQNT_PYTHON`` (if path exists) → default BQNT install →
    ``sys.executable`` (same Python as the HTTP server), so a pip-installed
    ``blpapi`` on the server machine works without BQuant.
    """
    env_raw = str(os.environ.get("BLOOMBERG_BQNT_PYTHON") or "").strip()
    if env_raw:
        candidate = Path(env_raw)
        if candidate.exists():
            return candidate, "env"
    if DEFAULT_BQNT_PYTHON.exists():
        return DEFAULT_BQNT_PYTHON, "default_bqnt"
    return Path(sys.executable), "server_interpreter"


def default_bqnt_python() -> Path:
    return resolve_bloomberg_subprocess_python()[0]


def bloomberg_service_health() -> dict[str, Any]:
    python_exe, source = resolve_bloomberg_subprocess_python()
    payload: dict[str, Any] = {
        "bqnt_python": str(python_exe),
        "bqnt_python_exists": python_exe.exists(),
        "subprocess_python_source": source,
    }
    if not python_exe.exists():
        payload["ok"] = False
        payload["session_ok"] = False
        return payload

    script = """
import json

try:
    import blpapi
except Exception as exc:
    print(json.dumps({
        "session_ok": False,
        "import_ok": False,
        "import_error": str(exc),
        "services": {},
    }, ensure_ascii=False))
    raise SystemExit(0)

session = blpapi.Session()
session_ok = False
services = {}
try:
    session_ok = bool(session.start())
    for service_name in ("//blp/refdata", "//blp/mktdata", "//blp/mktnews"):
        try:
            services[service_name] = bool(session.openService(service_name))
        except Exception:
            services[service_name] = False
finally:
    try:
        session.stop()
    except Exception:
        pass

print(json.dumps({
    "session_ok": session_ok,
    "import_ok": True,
    "services": services,
}, ensure_ascii=False))
"""
    payload.update(_run_bqnt_json_script(script, timeout_seconds=60))
    payload["ok"] = bool(payload.get("session_ok") and payload.get("import_ok", True))
    return payload


def run_bdp_request(
    *,
    securities: list[str],
    fields: list[str],
    overrides: Mapping[str, Any] | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    request_payload = {
        "operation": "bdp",
        "securities": _clean_string_list(securities, field_name="securities"),
        "fields": _clean_string_list(fields, field_name="fields"),
        "overrides": _normalize_overrides(overrides),
    }
    return _run_request(request_payload, timeout_seconds=timeout_seconds)


def run_bdh_request(
    *,
    securities: list[str],
    fields: list[str],
    start_date: str,
    end_date: str,
    periodicity: str = "DAILY",
    overrides: Mapping[str, Any] | None = None,
    adjustment: str | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    normalized_adjustment = normalize_historical_adjustment(adjustment)
    adjustment_flags = historical_adjustment_flags(normalized_adjustment)
    request_payload = {
        "operation": "bdh",
        "securities": _clean_string_list(securities, field_name="securities"),
        "fields": _clean_string_list(fields, field_name="fields"),
        "start_date": _normalize_iso_date(start_date, field_name="start_date"),
        "end_date": _normalize_iso_date(end_date, field_name="end_date"),
        "periodicity": str(periodicity or "DAILY").upper(),
        "overrides": _normalize_overrides(overrides),
    }
    if normalized_adjustment is not None:
        request_payload["adjustment"] = normalized_adjustment
        request_payload["adjustment_request_elements"] = adjustment_flags
    return _run_request(request_payload, timeout_seconds=timeout_seconds)


def run_bds_request(
    *,
    securities: list[str],
    field: str,
    overrides: Mapping[str, Any] | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    field_name = str(field or "").strip()
    if not field_name:
        raise ValueError("field must be provided.")
    request_payload = {
        "operation": "bds",
        "securities": _clean_string_list(securities, field_name="securities"),
        "fields": [field_name],
        "overrides": _normalize_overrides(overrides),
    }
    return _run_request(request_payload, timeout_seconds=timeout_seconds)


def run_intraday_bar_request(
    *,
    security: str,
    event_type: str,
    interval: int,
    start_datetime: str,
    end_datetime: str,
    gap_fill_initial_bar: bool = False,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    security_name = str(security or "").strip()
    if not security_name:
        raise ValueError("security must be provided.")
    event_name = str(event_type or "").strip().upper()
    if not event_name:
        raise ValueError("event_type must be provided.")
    request_payload = {
        "operation": "intraday_bar",
        "security": security_name,
        "event_type": event_name,
        "interval": _normalize_positive_int(interval, field_name="interval"),
        "start_datetime": _normalize_iso_datetime(start_datetime, field_name="start_datetime"),
        "end_datetime": _normalize_iso_datetime(end_datetime, field_name="end_datetime"),
        "gap_fill_initial_bar": bool(gap_fill_initial_bar),
    }
    return _run_request(request_payload, timeout_seconds=timeout_seconds)


def run_generic_request(
    *,
    service: str,
    request_type: str,
    payload: Mapping[str, Any] | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    service_name = str(service or "").strip()
    request_name = str(request_type or "").strip()
    if not service_name:
        raise ValueError("service must be provided.")
    if not request_name:
        raise ValueError("request_type must be provided.")
    if payload is not None and not isinstance(payload, Mapping):
        raise ValueError("payload must be a JSON object.")
    request_payload = {
        "operation": "request",
        "service": service_name,
        "request_type": request_name,
        "payload": dict(payload or {}),
    }
    return _run_request(request_payload, timeout_seconds=timeout_seconds)


def run_validate_request(
    *,
    service: str,
    request_type: str,
    payload: Mapping[str, Any] | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    service_name = str(service or "").strip()
    request_name = str(request_type or "").strip()
    if not service_name:
        raise ValueError("service must be provided.")
    if not request_name:
        raise ValueError("request_type must be provided.")
    if payload is not None and not isinstance(payload, Mapping):
        raise ValueError("payload must be a JSON object.")
    request_payload = {
        "operation": "validate",
        "service": service_name,
        "request_type": request_name,
        "payload": dict(payload or {}),
    }
    return _run_request(request_payload, timeout_seconds=timeout_seconds)


def run_capabilities_request(
    *,
    service: str | None = None,
    services: list[str] | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    requested_services = _capability_service_list(service=service, services=services)
    request_payload = {
        "operation": "capabilities",
        "service": str(service or "").strip(),
        "services": requested_services,
    }
    return _run_request(request_payload, timeout_seconds=timeout_seconds)


def run_template_request(
    *,
    service: str,
    request_type: str,
    include_optional: bool = False,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    service_name = str(service or "").strip()
    request_name = str(request_type or "").strip()
    if not service_name:
        raise ValueError("service must be provided.")
    if not request_name:
        raise ValueError("request_type must be provided.")
    schema_payload = run_schema_request(service=service_name, request_type=request_name, timeout_seconds=timeout_seconds)
    return _template_from_schema_payload(
        schema_payload,
        service=service_name,
        request_type=request_name,
        include_optional=include_optional,
    )


def run_schema_request(
    *,
    service: str,
    request_type: str | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    service_name = str(service or "").strip()
    if not service_name:
        raise ValueError("service must be provided.")
    request_payload = {
        "operation": "schema",
        "service": service_name,
        "request_type": str(request_type or "").strip(),
    }
    return _run_request(request_payload, timeout_seconds=timeout_seconds)


def run_index_members_request(
    *,
    securities: list[str],
    field: str = DEFAULT_INDEX_MEMBERS_FIELD,
    overrides: Mapping[str, Any] | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    return run_bds_request(
        securities=securities,
        field=str(field or DEFAULT_INDEX_MEMBERS_FIELD),
        overrides=overrides,
        timeout_seconds=timeout_seconds,
    )


def run_etf_holdings_request(
    *,
    securities: list[str],
    field: str = DEFAULT_ETF_HOLDINGS_FIELD,
    overrides: Mapping[str, Any] | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    return run_bds_request(
        securities=securities,
        field=str(field or DEFAULT_ETF_HOLDINGS_FIELD),
        overrides=overrides,
        timeout_seconds=timeout_seconds,
    )


def run_chain_request(
    *,
    securities: list[str],
    field: str = DEFAULT_CHAIN_FIELD,
    overrides: Mapping[str, Any] | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    return run_bds_request(
        securities=securities,
        field=str(field or DEFAULT_CHAIN_FIELD),
        overrides=overrides,
        timeout_seconds=timeout_seconds,
    )


def run_bond_analytics_request(
    *,
    securities: list[str],
    fields: list[str] | None = None,
    overrides: Mapping[str, Any] | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    return run_bdp_request(
        securities=securities,
        fields=_clean_string_list(fields or DEFAULT_BOND_ANALYTICS_FIELDS, field_name="fields"),
        overrides=overrides,
        timeout_seconds=timeout_seconds,
    )


def _run_request(request_payload: dict[str, Any], *, timeout_seconds: int) -> dict[str, Any]:
    script = _build_request_script(request_payload)
    result = _run_bqnt_json_script(script, timeout_seconds=timeout_seconds)
    if result.get("status") == "error":
        raise RuntimeError(str(result.get("message") or "Bloomberg request failed."))
    return result


def _template_from_schema_payload(
    schema_payload: Mapping[str, Any],
    *,
    service: str,
    request_type: str,
    include_optional: bool,
) -> dict[str, Any]:
    operations = schema_payload.get("operations") if isinstance(schema_payload, Mapping) else None
    if not isinstance(operations, list) or not operations:
        raise RuntimeError(f"Bloomberg request schema not found: {service} {request_type}")
    operation = operations[0]
    if not isinstance(operation, Mapping):
        raise RuntimeError(f"Bloomberg request schema not found: {service} {request_type}")
    definition = operation.get("requestDefinition")
    if not isinstance(definition, Mapping):
        raise RuntimeError(f"Bloomberg request definition not found: {service} {request_type}")

    payload, elements = _template_payload_for_definition(definition, "$", include_optional=include_optional)
    if not isinstance(payload, dict):
        payload = {}
    required_paths = [str(item["path"]) for item in elements if item.get("required")]
    optional_paths = [str(item["path"]) for item in elements if not item.get("required")]
    return {
        "status": "success",
        "operation": "template",
        "schema_version": "bbg2pc.request_template.v1",
        "service": service,
        "request_type": request_type,
        "requestType": request_type,
        "include_optional": bool(include_optional),
        "payload": payload,
        "elements": elements,
        "required_paths": required_paths,
        "optional_paths": optional_paths,
        "schema_digest": "sha256:" + _stable_digest(definition),
        "source": "Bloomberg Desktop API requestDefinition",
        "note": "Replace placeholder values before calling bbg_request_validate or bbg_request.",
    }


def _template_payload_for_definition(
    definition: Mapping[str, Any],
    path: str,
    *,
    include_optional: bool,
) -> tuple[Any, list[dict[str, Any]]]:
    children = definition.get("children")
    if not isinstance(children, list):
        children = []
    payload: dict[str, Any] = {}
    elements: list[dict[str, Any]] = []
    for child in children:
        if not isinstance(child, Mapping):
            continue
        name = str(child.get("name") or "")
        if not name:
            continue
        child_path = f"{path}.{name}" if path else name
        min_values = _int_or_zero(child.get("minValues"))
        max_values = _int_or_zero(child.get("maxValues"))
        required = min_values > 0
        elements.append(_template_element_metadata(child, child_path, required=required))
        if required or include_optional:
            child_payload, child_elements = _template_value_for_element(
                child,
                child_path,
                include_optional=include_optional,
            )
            elements.extend(child_elements)
            payload[name] = child_payload
    return payload, elements


def _template_value_for_element(
    definition: Mapping[str, Any],
    path: str,
    *,
    include_optional: bool,
) -> tuple[Any, list[dict[str, Any]]]:
    min_values = _int_or_zero(definition.get("minValues"))
    max_values = _int_or_zero(definition.get("maxValues"))
    is_array = _schema_element_is_array(definition)
    is_complex = bool(definition.get("isComplex"))
    if is_complex:
        child_payload, child_elements = _template_payload_for_definition(definition, path, include_optional=include_optional)
        value: Any = child_payload
    else:
        child_elements = []
        value = _scalar_placeholder(str(definition.get("name") or ""), str(definition.get("datatype") or ""))
    if is_array:
        count = max(1, min_values)
        return [value for _ in range(count)], child_elements
    return value, child_elements


def _template_element_metadata(definition: Mapping[str, Any], path: str, *, required: bool) -> dict[str, Any]:
    min_values = _int_or_zero(definition.get("minValues"))
    max_values = _int_or_zero(definition.get("maxValues"))
    return {
        "path": path,
        "name": str(definition.get("name") or ""),
        "required": bool(required),
        "minValues": min_values,
        "maxValues": max_values,
        "datatype": str(definition.get("datatype") or ""),
        "typeName": str(definition.get("typeName") or ""),
        "isComplex": bool(definition.get("isComplex")),
        "isArray": _schema_element_is_array(definition),
        "description": str(definition.get("description") or ""),
        "status": str(definition.get("status") or ""),
    }


def _scalar_placeholder(name: str, datatype: str) -> Any:
    upper_name = name.upper()
    upper_type = datatype.upper()
    if upper_name in {"SECURITY", "SECURITIES"}:
        return "<security>"
    if upper_name in {"FIELD", "FIELDS", "FIELDID", "ID"}:
        return "<field>"
    if "BOOL" in upper_type:
        return False
    if "INT" in upper_type:
        return 0
    if "FLOAT" in upper_type or "DECIMAL" in upper_type:
        return 0.0
    if upper_type == "DATE":
        return "YYYY-MM-DD"
    if upper_type in {"DATETIME", "TIME"}:
        return "YYYY-MM-DDTHH:MM:SS"
    return f"<{name or 'value'}>"


def _schema_element_is_array(definition: Mapping[str, Any]) -> bool:
    min_values = _int_or_zero(definition.get("minValues"))
    max_values = _int_or_zero(definition.get("maxValues"))
    name = str(definition.get("name") or "")
    if max_values > 1 or min_values > 1:
        return True
    return name in {"securities", "fields", "id", "overrides", "tableOverrides"}


def _stable_digest(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _int_or_zero(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _run_bqnt_json_script(script: str, *, timeout_seconds: int) -> dict[str, Any]:
    python_exe = default_bqnt_python()
    if not python_exe.exists():
        raise FileNotFoundError(f"Bloomberg bqnt python not found: {python_exe}")
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as handle:
        handle.write(script)
        temp_script = Path(handle.name)
    try:
        completed = subprocess.run(
            [str(python_exe), str(temp_script)],
            capture_output=True,
            text=True,
            check=True,
            timeout=max(int(timeout_seconds), 1),
        )
    except subprocess.CalledProcessError as exc:
        stderr = (exc.stderr or "").strip()
        stdout = (exc.stdout or "").strip()
        details = stderr or stdout or str(exc)
        raise RuntimeError(f"Bloomberg subprocess failed: {details}") from exc
    finally:
        temp_script.unlink(missing_ok=True)
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError("Bloomberg subprocess returned empty stdout.")
    return json.loads(lines[-1])


def _normalize_overrides(overrides: Mapping[str, Any] | None) -> dict[str, str]:
    if not overrides:
        return {}
    cleaned: dict[str, str] = {}
    for key, value in overrides.items():
        field_name = str(key or "").strip()
        if field_name:
            cleaned[field_name] = "" if value is None else str(value)
    return cleaned


def _capability_service_list(*, service: str | None, services: list[str] | None) -> list[str]:
    candidates: list[str] = []
    if service:
        candidates.append(str(service))
    candidates.extend(str(item) for item in services or [])
    if not candidates:
        candidates = list(KNOWN_BLOOMBERG_SERVICES)
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in candidates:
        name = str(item or "").strip()
        key = name.lower()
        if not name or key in seen:
            continue
        seen.add(key)
        cleaned.append(name)
    if len(cleaned) > 25:
        raise ValueError("services may contain at most 25 service names.")
    return cleaned


def _clean_string_list(values: list[str], *, field_name: str) -> list[str]:
    cleaned = [str(item).strip() for item in values if str(item).strip()]
    if not cleaned:
        raise ValueError(f"{field_name} must contain at least one non-empty value.")
    return cleaned


def _normalize_iso_date(value: str, *, field_name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{field_name} is required.")
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError as exc:
        raise ValueError(f"{field_name} must be ISO format YYYY-MM-DD.") from exc


def _normalize_iso_datetime(value: str, *, field_name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{field_name} is required.")
    if "T" not in text:
        raise ValueError(f"{field_name} must be ISO format YYYY-MM-DDTHH:MM:SS.")
    normalized = text.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized).isoformat()
    except ValueError as exc:
        raise ValueError(f"{field_name} must be ISO format YYYY-MM-DDTHH:MM:SS.") from exc


def _normalize_positive_int(value: int, *, field_name: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be an integer.") from exc
    if parsed <= 0:
        raise ValueError(f"{field_name} must be greater than 0.")
    return parsed


def _build_request_script(request_payload: dict[str, Any]) -> str:
    request_json = json.dumps(request_payload, ensure_ascii=False)
    return f"""
import json
import hashlib
from datetime import date, datetime

REQUEST = json.loads({request_json!r})

try:
    import blpapi
except Exception as exc:
    print(json.dumps({{
        "status": "error",
        "message": f"Unable to import blpapi: {{exc}}",
        "results": [],
        "response_errors": [],
    }}, ensure_ascii=False))
    raise SystemExit(0)


def _scalar_to_python(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _element_to_python(element):
    try:
        if element.isNull():
            return None
    except Exception:
        pass

    try:
        if element.isArray():
            items = []
            for index in range(element.numValues()):
                try:
                    items.append(_element_to_python(element.getValueAsElement(index)))
                    continue
                except Exception:
                    pass
                for getter_name in (
                    "getValueAsBool",
                    "getValueAsInteger",
                    "getValueAsFloat",
                    "getValueAsString",
                    "getValueAsDatetime",
                ):
                    getter = getattr(element, getter_name, None)
                    if getter is None:
                        continue
                    try:
                        items.append(_scalar_to_python(getter(index)))
                        break
                    except Exception:
                        continue
                else:
                    items.append(str(element))
            return items
    except Exception:
        pass

    try:
        child_count = element.numElements()
    except Exception:
        child_count = 0
    if child_count:
        payload = {{}}
        for index in range(child_count):
            child = element.getElement(index)
            payload[str(child.name())] = _element_to_python(child)
        return payload

    for getter_name in (
        "getValueAsBool",
        "getValueAsInteger",
        "getValueAsFloat",
        "getValueAsString",
        "getValueAsDatetime",
    ):
        getter = getattr(element, getter_name, None)
        if getter is None:
            continue
        try:
            return _scalar_to_python(getter())
        except Exception:
            continue
    return str(element)


def _append_overrides(request):
    overrides = REQUEST.get("overrides") or {{}}
    if not overrides:
        return
    overrides_element = request.getElement("overrides")
    for key, value in overrides.items():
        override = overrides_element.appendElement()
        override.setElement("fieldId", str(key))
        override.setElement("value", "" if value is None else str(value))


def _append_historical_adjustment(request):
    for key, value in (REQUEST.get("adjustment_request_elements") or {{}}).items():
        request.set(str(key), bool(value))


def _parse_reference_message(message):
    results = []
    errors = []
    if message.hasElement("responseError"):
        errors.append(_element_to_python(message.getElement("responseError")))
        return results, errors
    if not message.hasElement("securityData"):
        return results, errors

    security_data = message.getElement("securityData")
    for index in range(security_data.numValues()):
        security_item = security_data.getValueAsElement(index)
        result = {{
            "security": security_item.getElementAsString("security") if security_item.hasElement("security") else "",
            "sequence_number": security_item.getElementAsInteger("sequenceNumber") if security_item.hasElement("sequenceNumber") else None,
            "field_data": {{}},
            "field_exceptions": [],
            "security_error": None,
        }}
        if security_item.hasElement("securityError"):
            result["security_error"] = _element_to_python(security_item.getElement("securityError"))
        if security_item.hasElement("fieldData"):
            field_data = security_item.getElement("fieldData")
            for field_index in range(field_data.numElements()):
                field_item = field_data.getElement(field_index)
                result["field_data"][str(field_item.name())] = _element_to_python(field_item)
        if security_item.hasElement("fieldExceptions"):
            field_exceptions = security_item.getElement("fieldExceptions")
            for field_index in range(field_exceptions.numValues()):
                result["field_exceptions"].append(_element_to_python(field_exceptions.getValueAsElement(field_index)))
        results.append(result)
    return results, errors


def _run_reference(session, service):
    request = service.createRequest("ReferenceDataRequest")
    for security in REQUEST.get("securities", []):
        request.getElement("securities").appendValue(str(security))
    for field_name in REQUEST.get("fields", []):
        request.getElement("fields").appendValue(str(field_name))
    _append_overrides(request)

    session.sendRequest(request)
    results = []
    response_errors = []
    while True:
        event = session.nextEvent(500)
        for message in event:
            parsed_results, parsed_errors = _parse_reference_message(message)
            results.extend(parsed_results)
            response_errors.extend(parsed_errors)
        if event.eventType() == blpapi.Event.RESPONSE:
            break

    if REQUEST.get("operation") == "bds":
        bulk_field = str((REQUEST.get("fields") or [""])[0])
        reshaped = []
        for item in results:
            raw_rows = item.get("field_data", {{}}).get(bulk_field)
            rows = raw_rows if isinstance(raw_rows, list) else ([] if raw_rows in (None, "") else [{{"value": raw_rows}}])
            reshaped.append({{
                "security": item.get("security"),
                "sequence_number": item.get("sequence_number"),
                "field": bulk_field,
                "rows": rows,
                "row_count": len(rows),
                "field_exceptions": item.get("field_exceptions", []),
                "security_error": item.get("security_error"),
            }})
        results = reshaped

    return {{
        "status": "success",
        "operation": REQUEST.get("operation"),
        "results": results,
        "response_errors": response_errors,
    }}


def _to_bbg_date(text):
    return str(text).replace("-", "")


def _run_historical(session, service):
    results = []
    response_errors = []
    for security in REQUEST.get("securities", []):
        request = service.createRequest("HistoricalDataRequest")
        request.getElement("securities").appendValue(str(security))
        for field_name in REQUEST.get("fields", []):
            request.getElement("fields").appendValue(str(field_name))
        request.set("startDate", _to_bbg_date(REQUEST.get("start_date")))
        request.set("endDate", _to_bbg_date(REQUEST.get("end_date")))
        request.set("periodicitySelection", str(REQUEST.get("periodicity") or "DAILY").upper())
        _append_historical_adjustment(request)
        _append_overrides(request)

        session.sendRequest(request)
        result = {{
            "security": str(security),
            "rows": [],
            "field_exceptions": [],
            "security_error": None,
        }}
        while True:
            event = session.nextEvent(500)
            for message in event:
                if message.hasElement("responseError"):
                    response_errors.append(_element_to_python(message.getElement("responseError")))
                    continue
                if not message.hasElement("securityData"):
                    continue
                security_data = message.getElement("securityData")
                if security_data.hasElement("securityError"):
                    result["security_error"] = _element_to_python(security_data.getElement("securityError"))
                if security_data.hasElement("fieldExceptions"):
                    field_exceptions = security_data.getElement("fieldExceptions")
                    for index in range(field_exceptions.numValues()):
                        result["field_exceptions"].append(_element_to_python(field_exceptions.getValueAsElement(index)))
                if security_data.hasElement("fieldData"):
                    field_data = security_data.getElement("fieldData")
                    for index in range(field_data.numValues()):
                        row_element = field_data.getValueAsElement(index)
                        row = {{}}
                        for field_index in range(row_element.numElements()):
                            field_item = row_element.getElement(field_index)
                            row[str(field_item.name())] = _element_to_python(field_item)
                        result["rows"].append(row)
            if event.eventType() == blpapi.Event.RESPONSE:
                break
        results.append(result)
    payload = {{
        "status": "success",
        "operation": REQUEST.get("operation"),
        "results": results,
        "response_errors": response_errors,
    }}
    if REQUEST.get("adjustment"):
        payload["adjustment"] = {{
            "policy": REQUEST.get("adjustment"),
            "source": "HistoricalDataRequest",
            "request_elements": REQUEST.get("adjustment_request_elements") or {{}},
            "schema_verified": False,
            "verification_method": "static_mapping_unverified",
        }}
    else:
        payload["adjustment"] = {{
            "policy": "bloomberg_default_unspecified",
            "source": "HistoricalDataRequest",
            "request_elements": {{}},
            "schema_verified": False,
            "verification_method": "static_mapping_unverified",
        }}
    return payload

def _to_bbg_datetime(text):
    value = str(text or "")
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    return datetime.fromisoformat(value)


def _run_intraday_bar(session, service):
    request = service.createRequest("IntradayBarRequest")
    request.set("security", str(REQUEST.get("security")))
    request.set("eventType", str(REQUEST.get("event_type") or "TRADE").upper())
    request.set("interval", int(REQUEST.get("interval") or 5))
    request.set("startDateTime", _to_bbg_datetime(REQUEST.get("start_datetime")))
    request.set("endDateTime", _to_bbg_datetime(REQUEST.get("end_datetime")))
    request.set("gapFillInitialBar", bool(REQUEST.get("gap_fill_initial_bar")))

    session.sendRequest(request)
    result = {{
        "security": str(REQUEST.get("security") or ""),
        "event_type": str(REQUEST.get("event_type") or "TRADE").upper(),
        "interval": int(REQUEST.get("interval") or 5),
        "rows": [],
    }}
    response_errors = []
    while True:
        event = session.nextEvent(500)
        for message in event:
            if message.hasElement("responseError"):
                response_errors.append(_element_to_python(message.getElement("responseError")))
                continue
            if not message.hasElement("barData"):
                continue
            bar_data = message.getElement("barData")
            if not bar_data.hasElement("barTickData"):
                continue
            bars = bar_data.getElement("barTickData")
            for index in range(bars.numValues()):
                bar_element = bars.getValueAsElement(index)
                row = {{}}
                for field_index in range(bar_element.numElements()):
                    field_item = bar_element.getElement(field_index)
                    row[str(field_item.name())] = _element_to_python(field_item)
                result["rows"].append(row)
        if event.eventType() == blpapi.Event.RESPONSE:
            break

    return {{
        "status": "success",
        "operation": REQUEST.get("operation"),
        "results": [result],
        "response_errors": response_errors,
    }}


def _request_scalar(value):
    if value is None:
        return ""
    return value


def _apply_complex_request_element(element, value, path):
    if not isinstance(value, dict):
        raise ValueError(path + " must be an object.")
    for key, child_value in value.items():
        if not element.hasElement(str(key)):
            raise ValueError("Unknown request element: " + path + "." + str(key))
        _apply_request_element(element.getElement(str(key)), child_value, path + "." + str(key))


def _apply_request_element(element, value, path):
    if value is None:
        return
    try:
        is_array = element.isArray()
    except Exception:
        is_array = False
    if is_array:
        if not isinstance(value, list):
            raise ValueError(path + " must be an array.")
        for item in value:
            if isinstance(item, dict):
                child = element.appendElement()
                _apply_complex_request_element(child, item, path + "[]")
            else:
                element.appendValue(_request_scalar(item))
        return

    if isinstance(value, dict):
        _apply_complex_request_element(element, value, path)
        return

    element.setValue(_request_scalar(value))


def _apply_generic_payload(request):
    payload = REQUEST.get("payload") or {{}}
    if not isinstance(payload, dict):
        raise ValueError("payload must be an object.")
    for key, value in payload.items():
        if not request.hasElement(str(key)):
            raise ValueError("Unknown request element: " + str(key))
        _apply_request_element(request.getElement(str(key)), value, str(key))


def _validation_error(code, message, path="", element="", error_type="BloombergRequestValidationError"):
    error = {{
        "code": code,
        "type": error_type,
        "message": message,
    }}
    if path:
        error["path"] = path
    if element:
        error["element"] = element
    return error


def _validation_error_from_exception(exc):
    message = str(exc)
    path = ""
    element = ""
    code = "REQUEST_APPLY_FAILED"
    marker = "Unknown request element: "
    if marker in message:
        path = message.split(marker, 1)[1].strip()
        element = path.split(".")[-1].replace("[]", "")
        code = "UNKNOWN_ELEMENT"
    elif " must be an object." in message or " must be an array." in message:
        path = message.split(" must be ", 1)[0].strip()
        element = path.split(".")[-1].replace("[]", "")
        code = "TYPE_MISMATCH"
    return _validation_error(
        code,
        message,
        path=path,
        element=element,
        error_type=exc.__class__.__name__,
    )


def _definition_min_values(definition):
    try:
        value = definition.minValues()
    except Exception:
        return 0
    try:
        return int(value)
    except Exception:
        return 0


def _definition_max_values(definition):
    try:
        value = definition.maxValues()
    except Exception:
        return 0
    try:
        return int(value)
    except Exception:
        return 0


def _definition_children(definition):
    try:
        type_definition = definition.typeDefinition()
    except Exception:
        return []
    children = []
    try:
        child_count = type_definition.numElementDefinitions()
    except Exception:
        child_count = 0
    for index in range(child_count):
        try:
            children.append(type_definition.getElementDefinition(index))
        except Exception:
            pass
    return children


def _definition_is_complex(definition):
    try:
        return bool(definition.typeDefinition().isComplexType())
    except Exception:
        return bool(_definition_children(definition))


def _payload_value_count(value):
    if value is None:
        return 0
    if isinstance(value, str):
        return 0 if value.strip() == "" else 1
    if isinstance(value, (list, tuple)):
        return len(value)
    return 1


def _validate_complex_payload(definition, payload, path):
    if payload is None:
        payload = {{}}
    if not isinstance(payload, dict):
        return [_validation_error(
            "TYPE_MISMATCH",
            path + " must be an object.",
            path=path,
        )]

    errors = []
    for child in _definition_children(definition):
        name = str(child.name())
        child_path = path + "." + name if path else name
        present = name in payload and payload.get(name) is not None
        value = payload.get(name)
        count = _payload_value_count(value) if present else 0
        min_values = _definition_min_values(child)
        max_values = _definition_max_values(child)
        if min_values > 0 and count < min_values:
            errors.append(_validation_error(
                "MISSING_REQUIRED_ELEMENT",
                child_path + " requires at least " + str(min_values) + " value(s).",
                path=child_path,
                element=name,
            ))
            continue
        if max_values > 0 and max_values < 2147483647 and count > max_values:
            errors.append(_validation_error(
                "TOO_MANY_VALUES",
                child_path + " allows at most " + str(max_values) + " value(s).",
                path=child_path,
                element=name,
            ))

        if present and _definition_is_complex(child):
            if isinstance(value, list):
                for index, item in enumerate(value):
                    errors.extend(_validate_complex_payload(child, item, child_path + "[" + str(index) + "]"))
            elif isinstance(value, dict):
                errors.extend(_validate_complex_payload(child, value, child_path))
    return errors


def _find_request_definition(service, request_type):
    try:
        operation_count = service.numOperations()
    except Exception:
        operation_count = 0
    for index in range(operation_count):
        try:
            operation = service.getOperation(index)
        except Exception:
            continue
        if str(operation.name()).lower() == str(request_type).lower():
            return operation.requestDefinition()
    return None


def _event_type_name(event_type):
    names = {{
        blpapi.Event.ADMIN: "ADMIN",
        blpapi.Event.SESSION_STATUS: "SESSION_STATUS",
        blpapi.Event.SUBSCRIPTION_STATUS: "SUBSCRIPTION_STATUS",
        blpapi.Event.REQUEST_STATUS: "REQUEST_STATUS",
        blpapi.Event.RESPONSE: "RESPONSE",
        blpapi.Event.PARTIAL_RESPONSE: "PARTIAL_RESPONSE",
        blpapi.Event.SUBSCRIPTION_DATA: "SUBSCRIPTION_DATA",
        blpapi.Event.TIMEOUT: "TIMEOUT",
    }}
    return names.get(event_type, str(event_type))


def _run_generic(session):
    service_name = str(REQUEST.get("service") or "")
    request_type = str(REQUEST.get("request_type") or "")
    if not session.openService(service_name):
        return {{
            "status": "error",
            "operation": "request",
            "service": service_name,
            "request_type": request_type,
            "message": "Unable to open Bloomberg service: " + service_name,
            "messages": [],
            "response_errors": [],
        }}

    service = session.getService(service_name)
    request = service.createRequest(request_type)
    _apply_generic_payload(request)

    session.sendRequest(request)
    messages = []
    response_errors = []
    while True:
        event = session.nextEvent(500)
        for message in event:
            payload = _element_to_python(message.asElement())
            if isinstance(payload, dict) and "responseError" in payload:
                response_errors.append(payload["responseError"])
            messages.append({{
                "eventType": _event_type_name(event.eventType()),
                "messageType": str(message.messageType()),
                "payload": payload,
            }})
        if event.eventType() == blpapi.Event.RESPONSE:
            break

    return {{
        "status": "success",
        "operation": "request",
        "service": service_name,
        "request_type": request_type,
        "messages": messages,
        "response_errors": response_errors,
    }}


def _run_validate(session):
    service_name = str(REQUEST.get("service") or "")
    request_type = str(REQUEST.get("request_type") or "")
    payload_keys = sorted((REQUEST.get("payload") or {{}}).keys())
    if not session.openService(service_name):
        error = _validation_error(
            "SERVICE_OPEN_FAILED",
            "Unable to open Bloomberg service: " + service_name,
            path="service",
            element=service_name,
            error_type="BloombergServiceOpenError",
        )
        return {{
            "status": "success",
            "operation": "validate",
            "service": service_name,
            "request_type": request_type,
            "requestType": request_type,
            "valid": False,
            "error": error,
            "errors": [error],
            "payload_keys": payload_keys,
            "payloadKeys": payload_keys,
        }}

    try:
        service = session.getService(service_name)
        request = service.createRequest(request_type)
        _apply_generic_payload(request)
    except Exception as exc:
        error = _validation_error_from_exception(exc)
        return {{
            "status": "success",
            "operation": "validate",
            "service": service_name,
            "request_type": request_type,
            "requestType": request_type,
            "valid": False,
            "error": error,
            "errors": [error],
            "payload_keys": payload_keys,
            "payloadKeys": payload_keys,
        }}

    request_definition = _find_request_definition(service, request_type)
    schema_errors = []
    if request_definition is not None:
        schema_errors = _validate_complex_payload(request_definition, REQUEST.get("payload") or {{}}, "$")
    if schema_errors:
        return {{
            "status": "success",
            "operation": "validate",
            "service": service_name,
            "request_type": request_type,
            "requestType": request_type,
            "valid": False,
            "error": schema_errors[0],
            "errors": schema_errors,
            "payload_keys": payload_keys,
            "payloadKeys": payload_keys,
            "schema_validation": {{
                "required_checked": True,
                "source": "Bloomberg Desktop API requestDefinition",
            }},
        }}

    return {{
        "status": "success",
        "operation": "validate",
        "service": service_name,
        "request_type": request_type,
        "requestType": request_type,
        "valid": True,
        "errors": [],
        "payload_keys": payload_keys,
        "payloadKeys": payload_keys,
        "schema_validation": {{
            "required_checked": request_definition is not None,
            "source": "Bloomberg Desktop API requestDefinition" if request_definition is not None else "unavailable",
        }},
    }}


def _describe_schema_element(definition, depth=0, path="$"):
    name = str(definition.name()) if hasattr(definition, "name") else ""
    type_definition = definition.typeDefinition()
    children = []
    if depth < 8:
        try:
            child_count = type_definition.numElementDefinitions()
        except Exception:
            child_count = 0
        for index in range(child_count):
            child_definition = type_definition.getElementDefinition(index)
            child_name = str(child_definition.name()) if hasattr(child_definition, "name") else ""
            child_path = path + "." + child_name if path else child_name
            children.append(_describe_schema_element(child_definition, depth + 1, child_path))
    try:
        min_values = definition.minValues()
    except Exception:
        min_values = None
    try:
        max_values = definition.maxValues()
    except Exception:
        max_values = None
    try:
        description = definition.description()
    except Exception:
        description = ""
    try:
        status = str(definition.status())
    except Exception:
        status = ""
    try:
        datatype = str(type_definition.datatype())
    except Exception:
        datatype = ""
    try:
        type_name = str(type_definition.name())
    except Exception:
        type_name = ""
    try:
        is_complex = bool(type_definition.isComplexType())
    except Exception:
        is_complex = bool(children)
    is_array = bool(max_values and max_values > 1) or bool(min_values and min_values > 1) or name in {"securities", "fields", "id", "overrides", "tableOverrides"}
    return {{
        "name": name,
        "path": path,
        "required": bool(min_values and min_values > 0),
        "description": description,
        "status": status,
        "minValues": min_values,
        "maxValues": max_values,
        "datatype": datatype,
        "typeName": type_name,
        "isComplex": is_complex,
        "isArray": is_array,
        "childPaths": [str(child.get("path")) for child in children if isinstance(child, dict) and child.get("path")],
        "children": children,
    }}


def _describe_operation(operation):
    response_definitions = []
    try:
        response_count = operation.numResponseDefinitions()
    except Exception:
        response_count = 0
    for index in range(response_count):
        response_definitions.append(_describe_schema_element(operation.getResponseDefinition(index)))
    return {{
        "name": str(operation.name()),
        "description": operation.description(),
        "requestDefinition": _describe_schema_element(operation.requestDefinition()),
        "responseDefinitions": response_definitions,
    }}


def _schema_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def _summarize_operation(operation):
    request_definition = _describe_schema_element(operation.requestDefinition())
    response_definitions = []
    try:
        response_count = operation.numResponseDefinitions()
    except Exception:
        response_count = 0
    for index in range(response_count):
        response_definitions.append(_describe_schema_element(operation.getResponseDefinition(index)))
    return {{
        "name": str(operation.name()),
        "description": operation.description(),
        "request_definition_digest": "sha256:" + _schema_digest(request_definition),
        "requestDefinitionDigest": _schema_digest(request_definition),
        "response_definition_digests": ["sha256:" + _schema_digest(item) for item in response_definitions],
        "responseDefinitionDigests": [_schema_digest(item) for item in response_definitions],
    }}


def _summarize_event_definition(definition):
    described = _describe_schema_element(definition)
    return {{
        "name": str(definition.name()) if hasattr(definition, "name") else str(described.get("name") or ""),
        "definition_digest": "sha256:" + _schema_digest(described),
        "digest": _schema_digest(described),
    }}


def _run_capabilities(session):
    requested_service = str(REQUEST.get("service") or "")
    services = [requested_service] if requested_service else list(REQUEST.get("services") or [])
    payload_services = []
    for service_name in services:
        service_name = str(service_name or "").strip()
        if not service_name:
            continue
        opened = False
        operations = []
        event_definitions = []
        message = ""
        try:
            opened = bool(session.openService(service_name))
            if opened:
                service = session.getService(service_name)
                try:
                    operation_count = service.numOperations()
                except Exception:
                    operation_count = 0
                for index in range(operation_count):
                    operations.append(_summarize_operation(service.getOperation(index)))
                try:
                    event_count = service.numEventDefinitions()
                except Exception:
                    event_count = 0
                for index in range(event_count):
                    event_definitions.append(_summarize_event_definition(service.getEventDefinition(index)))
            else:
                message = "Unable to open Bloomberg service: " + service_name
        except Exception as exc:
            opened = False
            message = str(exc)
        service_payload = {{
            "service": service_name,
            "open": opened,
            "openable": opened,
            "open_status": "open" if opened else "not_open",
            "runtime_cache": {{"hit": False, "age_seconds": None}},
            "operationCount": len(operations),
            "eventDefinitionCount": len(event_definitions),
            "operations": operations,
            "eventDefinitions": event_definitions,
            "event_definitions": event_definitions,
            "issues": [],
        }}
        if message:
            service_payload["message"] = message
            service_payload["issues"].append({{"code": "SERVICE_OPEN_FAILED", "message": message}})
        service_payload["schemaDigest"] = _schema_digest({{
            "operations": operations,
            "eventDefinitions": event_definitions,
        }})
        service_payload["schema_digest"] = "sha256:" + service_payload["schemaDigest"]
        payload_services.append(service_payload)

    return {{
        "status": "success",
        "operation": "capabilities",
        "schema_version": "bbg2pc.capabilities.v1",
        "runtime": {{
            "bridge_runtime": "python_fallback",
            "supports_request": True,
            "supports_validate": True,
            "supports_schema": True,
            "supports_template": True,
            "supports_subscription": False,
        }},
        "services": payload_services,
        "service_count": len(payload_services),
        "issues": [],
        "runtime_name": "python-blpapi",
        "source": "Bloomberg Desktop API service introspection",
    }}


def _run_schema(session):
    service_name = str(REQUEST.get("service") or "")
    request_type = str(REQUEST.get("request_type") or "")
    if not session.openService(service_name):
        return {{
            "status": "error",
            "operation": "schema",
            "service": service_name,
            "request_type": request_type or None,
            "message": "Unable to open Bloomberg service: " + service_name,
            "operations": [],
            "eventDefinitions": [],
        }}

    service = session.getService(service_name)
    operations = []
    try:
        operation_count = service.numOperations()
    except Exception:
        operation_count = 0
    for index in range(operation_count):
        operation = service.getOperation(index)
        if request_type and str(operation.name()).lower() != request_type.lower():
            continue
        operations.append(_describe_operation(operation))

    event_definitions = []
    try:
        event_count = service.numEventDefinitions()
    except Exception:
        event_count = 0
    for index in range(event_count):
        event_definitions.append(_describe_schema_element(service.getEventDefinition(index)))

    return {{
        "status": "success",
        "operation": "schema",
        "service": service_name,
        "request_type": request_type or None,
        "operations": operations,
        "eventDefinitions": event_definitions,
    }}


session = blpapi.Session()
try:
    if not session.start():
        print(json.dumps({{
            "status": "error",
            "message": "Unable to start Bloomberg session.",
            "results": [],
            "response_errors": [],
        }}, ensure_ascii=False))
        raise SystemExit(0)
    if REQUEST.get("operation") == "request":
        payload = _run_generic(session)
    elif REQUEST.get("operation") == "validate":
        payload = _run_validate(session)
    elif REQUEST.get("operation") == "capabilities":
        payload = _run_capabilities(session)
    elif REQUEST.get("operation") == "schema":
        payload = _run_schema(session)
    else:
        if not session.openService("//blp/refdata"):
            print(json.dumps({{
                "status": "error",
                "message": "Unable to open Bloomberg //blp/refdata service.",
                "results": [],
                "response_errors": [],
            }}, ensure_ascii=False))
            raise SystemExit(0)

        service = session.getService("//blp/refdata")
        if REQUEST.get("operation") in ("bdp", "bds"):
            payload = _run_reference(session, service)
        elif REQUEST.get("operation") == "intraday_bar":
            payload = _run_intraday_bar(session, service)
        else:
            payload = _run_historical(session, service)
    print(json.dumps(payload, ensure_ascii=False))
finally:
    try:
        session.stop()
    except Exception:
        pass
"""
