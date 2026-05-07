from __future__ import annotations

from copy import deepcopy

from bbg2pc.envelope import SCHEMA_VERSION, error_envelope, success_envelope


def test_success_envelope_shape() -> None:
    data = {"security": "AAPL US Equity", "rows": [1, 2, 3]}
    issues = [{"code": "cache_miss"}]
    meta = {"source": "unit_test"}

    payload = success_envelope(data, meta=meta, issues=issues)

    assert payload["ok"] is True
    assert payload["schema_version"] == SCHEMA_VERSION
    assert payload["data"] == data
    assert payload["issues"] == issues
    assert payload["meta"] == meta
    assert set(payload.keys()) == {"ok", "schema_version", "data", "issues", "meta"}


def test_success_envelope_defaults_and_input_isolation() -> None:
    original_data = {"security": "MSFT US Equity", "rows": [{"value": 1}]}
    issues = [{"code": "seed"}]
    meta = {"request_id": "abc"}
    original_data_snapshot = deepcopy(original_data)
    issues_snapshot = deepcopy(issues)
    meta_snapshot = deepcopy(meta)

    payload = success_envelope(original_data, issues=issues, meta=meta)

    assert payload["data"] == original_data_snapshot
    assert payload["issues"] == issues_snapshot
    assert payload["meta"] == meta_snapshot

    payload["data"]["rows"][0]["value"] = 99
    payload["issues"].append({"code": "new_issue"})
    payload["meta"]["request_id"] = "response"

    assert original_data == original_data_snapshot
    assert issues == issues_snapshot
    assert meta == meta_snapshot

    original_data["rows"].append({"value": 2})
    issues.append({"code": "extra"})
    meta["request_id"] = "changed"

    assert payload["data"] == {"security": "MSFT US Equity", "rows": [{"value": 99}]}
    assert payload["issues"] == [{"code": "seed"}, {"code": "new_issue"}]
    assert payload["meta"] == {"request_id": "response"}


def test_error_envelope_shape() -> None:
    envelope = error_envelope(
        "workflow_review",
        code="WORKFLOW_REVIEW_NEEDED",
        origin="bbg",
        retryable=False,
        http_status=429,
        details={"status": "retry"},
        helpdesk_contact={"phone": "123"},
        raw_error={"source": "bbg"},
        meta={"tool": "bbg_request"},
    )

    assert envelope["ok"] is False
    assert envelope["schema_version"] == SCHEMA_VERSION
    assert envelope["data"] is None
    assert envelope["issues"] == []
    assert envelope["error"] == {
        "message": "workflow_review",
        "code": "WORKFLOW_REVIEW_NEEDED",
        "origin": "bbg",
        "retryable": False,
        "http_status": 429,
        "details": {"status": "retry"},
        "helpdesk_contact": {"phone": "123"},
        "raw_error": {"source": "bbg"},
    }
    assert envelope["meta"] == {"tool": "bbg_request"}


def test_error_envelope_defaults_and_no_mutation() -> None:
    original_meta = {"retryable": True}
    details = {"list": [1, 2, 3]}
    envelope = error_envelope(
        "x",
        details=details,
        meta=original_meta,
    )

    details["list"].append(4)
    original_meta["retryable"] = False

    assert envelope["error"]["details"] == {"list": [1, 2, 3]}
    assert envelope["meta"] == {"retryable": True}

    envelope["error"]["details"]["list"].append(5)
    envelope["meta"]["retryable"] = "changed"

    assert details == {"list": [1, 2, 3, 4]}
    assert original_meta == {"retryable": False}
