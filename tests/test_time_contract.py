from __future__ import annotations

from datetime import date, datetime, timezone
import json

from bbg2pc.time_contract import (
    annotate_record_time_contract,
    classify_temporal_value,
    time_contract_metadata,
)


def test_date_only_strings_are_labels_not_utc_instants() -> None:
    classification = classify_temporal_value("2026-04-27", field_name="date")

    assert classification["temporal_kind"] == "session_date"
    assert classification["date"] == "2026-04-27"
    assert classification["source_timezone_kind"] == "none"
    assert "timestamp_utc" not in classification
    assert classification["raw_timestamps_mutated"] is False
    assert classification["timezone_conversion_applied"] is False


def test_iso_z_timestamp_exposes_utc_label_and_source_timezone_kind() -> None:
    classification = classify_temporal_value("2026-04-27T13:45:30Z", field_name="time")

    assert classification["temporal_kind"] == "timestamp"
    assert classification["source_timezone_kind"] == "utc"
    assert classification["timestamp_utc"] == "2026-04-27T13:45:30Z"
    assert classification["source_value"] == "2026-04-27T13:45:30Z"


def test_offset_timestamp_exposes_utc_label_without_mutating_source_value() -> None:
    classification = classify_temporal_value("2026-04-27T09:45:30-04:00", field_name="timestamp")

    assert classification["temporal_kind"] == "timestamp"
    assert classification["source_timezone_kind"] == "offset"
    assert classification["timestamp_utc"] == "2026-04-27T13:45:30Z"
    assert classification["source_value"] == "2026-04-27T09:45:30-04:00"


def test_aware_timestamp_can_expose_user_timezone_display_label() -> None:
    classification = classify_temporal_value(
        "2026-04-27T13:45:30Z",
        field_name="time",
        user_timezone="Asia/Hong_Kong",
    )

    assert classification["timestamp_utc"] == "2026-04-27T13:45:30Z"
    assert classification["timestamp_user"] == "2026-04-27T21:45:30+08:00"
    assert classification["user_timezone"] == "Asia/Hong_Kong"
    assert classification["source_value"] == "2026-04-27T13:45:30Z"
    assert classification["raw_timestamps_mutated"] is False


def test_naive_timestamp_is_local_or_unspecified_not_utc() -> None:
    classification = classify_temporal_value("2026-04-27T09:45:30", field_name="time")

    assert classification["temporal_kind"] == "local_or_unspecified"
    assert classification["source_timezone_kind"] == "naive"
    assert "timestamp_utc" not in classification
    assert "not treated as UTC" in " ".join(classification["notes"])


def test_bloomberg_compact_yyyymmdd_is_a_date_label() -> None:
    classification = classify_temporal_value("20260427", field_name="TRADE_DATE")

    assert classification["temporal_kind"] == "session_date"
    assert classification["date"] == "2026-04-27"
    assert classification["source_format"] == "bloomberg_compact_date"
    assert "timestamp_utc" not in classification


def test_record_annotation_labels_date_and_time_fields_only() -> None:
    record = {
        "date": "2026-04-27",
        "time": "2026-04-27T13:45:30Z",
        "PX_LAST": 189.4,
        "update_time": "2026-04-27T09:45:30",
    }

    annotation = annotate_record_time_contract(
        record,
        granularity="intraday",
        requested_timezone="UTC",
        exchange_timezone="America/New_York",
        calendar="XNYS",
        session_date="2026-04-27",
    )

    assert annotation["time_contract"]["granularity"] == "intraday"
    assert annotation["time_contract"]["user_timezone"] is None
    assert annotation["time_contract"]["raw_timestamps_mutated"] is False
    assert set(annotation["temporal_fields"]) == {"date", "time", "update_time"}
    assert annotation["temporal_fields"]["date"]["temporal_kind"] == "session_date"
    assert annotation["temporal_fields"]["time"]["timestamp_utc"] == "2026-04-27T13:45:30Z"
    assert annotation["temporal_fields"]["update_time"]["temporal_kind"] == "local_or_unspecified"
    assert "PX_LAST" not in annotation["temporal_fields"]


def test_invalid_and_unknown_values_are_json_serializable_labels() -> None:
    invalid = classify_temporal_value("2026-13-99", field_name="date")
    unknown = classify_temporal_value(123.45, field_name="PX_LAST")

    assert invalid["temporal_kind"] == "unknown"
    assert invalid["valid"] is False
    assert unknown["temporal_kind"] == "unknown"
    assert unknown["valid"] is False
    json.dumps(invalid)
    json.dumps(unknown)


def test_datetime_and_date_objects_are_json_serializable() -> None:
    payload = {
        "metadata": time_contract_metadata(
            "daily",
            requested_timezone="exchange",
            user_timezone="Asia/Hong_Kong",
            exchange_timezone="America/New_York",
            calendar="XNYS",
            session_date="2026-04-27",
        ),
        "date": classify_temporal_value(date(2026, 4, 27), field_name="date"),
        "aware": classify_temporal_value(datetime(2026, 4, 27, 13, 45, tzinfo=timezone.utc)),
        "naive": classify_temporal_value(datetime(2026, 4, 27, 9, 45)),
    }

    assert payload["metadata"]["date_fields_are_session_dates"] is True
    assert payload["metadata"]["user_timezone"] == "Asia/Hong_Kong"
    assert payload["aware"]["timestamp_utc"] == "2026-04-27T13:45:00Z"
    assert payload["naive"]["temporal_kind"] == "local_or_unspecified"
    json.dumps(payload)


def test_point_in_time_contract_does_not_use_intraday_note() -> None:
    metadata = time_contract_metadata("point_in_time")

    assert metadata["granularity"] == "point_in_time"
    assert metadata["date_fields_are_session_dates"] is False
    assert any("Point-in-time" in note for note in metadata["notes"])
    assert not any("Intraday" in note for note in metadata["notes"])
