from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from bbg2pc.time_contract import annotate_record_time_contract


def apply_output_format(structured: dict[str, Any], *, output_format: str) -> dict[str, Any]:
    fmt = output_format.strip().lower()
    if fmt in {"", "raw"}:
        return structured
    if fmt not in {"records", "records_with_time_contract"}:
        raise ValueError("output_format must be raw, records, or records_with_time_contract.")
    updated = dict(structured)
    records = extract_records(structured)
    updated["output_format"] = fmt
    updated["records"] = records
    updated["records_metadata"] = records_metadata(structured, records)
    updated["record_provenance"] = record_provenance(structured, records)
    if fmt == "records_with_time_contract":
        updated["record_time_contracts"] = annotate_records_time_contracts(structured, records)
    return updated


def extract_records(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    existing_records = payload.get("records")
    if isinstance(existing_records, list):
        return [dict(item) for item in existing_records if isinstance(item, Mapping)]
    results = payload.get("results")
    if isinstance(results, list):
        return records_from_results(results)
    messages = payload.get("messages")
    if isinstance(messages, list):
        return records_from_messages(messages)
    return []


def records_metadata(payload: Mapping[str, Any], records: list[dict[str, Any]]) -> dict[str, Any]:
    source_shape = records_source_shape(payload)
    notes = [
        "records is a tabular projection for agent ergonomics; raw structured payload remains available.",
        "records extraction does not mutate Bloomberg raw values.",
    ]
    if source_shape == "none":
        notes.append("No recognized tabular payload shape was found, so records is empty.")
    return {
        "schema_version": "bbg2pc.records.v1",
        "source_shape": source_shape,
        "recognized_tabular_shape": source_shape != "none",
        "record_count": len(records),
        "raw_payload_mutated": False,
        "notes": notes,
    }


def record_provenance(payload: Mapping[str, Any], records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    source_shape = records_source_shape(payload)
    return [
        {
            "source_shape": source_shape,
            "record_index": index,
            "raw_payload_mutated": False,
            "projection": "tabular_records",
        }
        for index, _record in enumerate(records)
    ]


def records_source_shape(payload: Mapping[str, Any]) -> str:
    if isinstance(payload.get("records"), list):
        return "records"
    if isinstance(payload.get("results"), list):
        return "results"
    if isinstance(payload.get("messages"), list):
        return "messages"
    return "none"


def annotate_records_time_contracts(payload: Mapping[str, Any], records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    semantics = payload.get("data_semantics")
    time_metadata: Mapping[str, Any] = {}
    if isinstance(semantics, Mapping):
        candidate = semantics.get("time")
        if isinstance(candidate, Mapping):
            time_metadata = candidate
    granularity = str(
        time_metadata.get("granularity")
        or (semantics.get("granularity") if isinstance(semantics, Mapping) else "")
        or "point_in_time"
    )
    return [
        annotate_record_time_contract(
            record,
            granularity=granularity,
            requested_timezone=_optional_str(time_metadata.get("requested_timezone")),
            user_timezone=_optional_str(time_metadata.get("user_timezone") or time_metadata.get("display_timezone")),
            exchange_timezone=_optional_str(time_metadata.get("exchange_timezone")),
            calendar=_optional_str(time_metadata.get("calendar")),
            session_date=_optional_str(time_metadata.get("session_date")),
        )
        for record in records
    ]


def records_from_messages(messages: list[Any]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, Mapping):
            continue
        payload = message.get("payload")
        if not isinstance(payload, Mapping):
            continue
        base = {
            key: message.get(key)
            for key in ("eventType", "event_type", "messageType", "message_type")
            if message.get(key) is not None
        }
        security_data = payload.get("securityData")
        if security_data is None:
            security_data = payload.get("security_data")
        if isinstance(security_data, list):
            for item in security_data:
                if isinstance(item, Mapping):
                    records.extend(records_from_security_data(item, base))
            continue
        if isinstance(security_data, Mapping):
            records.extend(records_from_security_data(security_data, base))
    return records


def records_from_security_data(item: Mapping[str, Any], base: Mapping[str, Any]) -> list[dict[str, Any]]:
    record_base = dict(base)
    for key in ("security", "sequenceNumber", "sequence_number"):
        if item.get(key) is not None:
            record_base[key] = item.get(key)
    for key in ("eidData", "eid_data", "fieldExceptions", "field_exceptions", "securityError", "security_error"):
        value = item.get(key)
        if value not in (None, [], {}):
            record_base[key] = value

    field_data = item.get("fieldData")
    if field_data is None:
        field_data = item.get("field_data")
    if isinstance(field_data, list):
        records = []
        for row in field_data:
            record = dict(record_base)
            if isinstance(row, Mapping):
                record.update(row)
            else:
                record["value"] = row
            records.append(record)
        return records or [dict(record_base)]

    if not isinstance(field_data, Mapping):
        return [dict(record_base)]

    if not field_data:
        return [dict(record_base)] if record_base else []

    records: list[dict[str, Any]] = []
    scalar_fields: dict[str, Any] = {}
    for field, value in field_data.items():
        if isinstance(value, list):
            if not value:
                record = dict(record_base)
                record["field"] = field
                records.append(record)
                continue
            for row in value:
                record = dict(record_base)
                record["field"] = field
                if isinstance(row, Mapping):
                    record.update(row)
                else:
                    record["value"] = row
                records.append(record)
        else:
            scalar_fields[str(field)] = value
    if scalar_fields:
        record = dict(record_base)
        record.update(scalar_fields)
        records.append(record)
    return records


def records_from_results(results: list[Any]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for item in results:
        if not isinstance(item, Mapping):
            continue
        base = {
            key: item.get(key)
            for key in ("security", "field", "sequence_number", "sequenceNumber")
            if item.get(key) is not None
        }
        for key in ("eidData", "eid_data", "fieldExceptions", "field_exceptions", "securityError", "security_error"):
            value = item.get(key)
            if value not in (None, [], {}):
                base[key] = value
        rows = item.get("rows")
        if isinstance(rows, list):
            if rows:
                for row in rows:
                    record = dict(base)
                    if isinstance(row, Mapping):
                        record.update(row)
                    else:
                        record["value"] = row
                    records.append(record)
            else:
                records.append(dict(base))
            continue
        field_data = item.get("field_data") or item.get("fieldData")
        if isinstance(field_data, Mapping):
            record = dict(base)
            record.update(field_data)
            records.append(record)
            continue
        records.append(dict(item))
    return records


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


__all__ = [
    "annotate_records_time_contracts",
    "apply_output_format",
    "extract_records",
    "record_provenance",
    "records_metadata",
    "records_from_messages",
    "records_from_results",
    "records_from_security_data",
    "records_source_shape",
]
