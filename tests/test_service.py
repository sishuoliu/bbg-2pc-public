from __future__ import annotations

from pathlib import Path

import pytest

from bbg2pc import service


def test_bloomberg_service_health_reports_ok_when_session_is_ready(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(service, "resolve_bloomberg_subprocess_python", lambda: (Path(__file__), "test"))
    monkeypatch.setattr(
        service,
        "_run_bqnt_json_script",
        lambda script, *, timeout_seconds: {
            "session_ok": True,
            "import_ok": True,
            "services": {"//blp/refdata": True},
        },
    )

    payload = service.bloomberg_service_health()

    assert payload["ok"] is True
    assert payload["session_ok"] is True


def test_bloomberg_service_health_reports_not_ok_when_python_is_missing(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        service,
        "resolve_bloomberg_subprocess_python",
        lambda: (Path("Z:/missing/bqnt/python.exe"), "test"),
    )

    payload = service.bloomberg_service_health()

    assert payload["ok"] is False
    assert payload["session_ok"] is False


def test_run_intraday_bar_request_builds_expected_payload(monkeypatch: pytest.MonkeyPatch):
    captured: dict = {}

    def fake_run_request(request_payload: dict, *, timeout_seconds: int) -> dict:
        captured["request_payload"] = request_payload
        captured["timeout_seconds"] = timeout_seconds
        return {"status": "success", "operation": "intraday_bar", "results": []}

    monkeypatch.setattr(service, "_run_request", fake_run_request)

    payload = service.run_intraday_bar_request(
        security="AAPL US Equity",
        event_type="trade",
        interval=5,
        start_datetime="2026-03-27T09:30:00",
        end_datetime="2026-03-27T16:00:00",
        gap_fill_initial_bar=True,
        timeout_seconds=90,
    )

    assert payload["operation"] == "intraday_bar"
    assert captured["request_payload"]["operation"] == "intraday_bar"
    assert captured["request_payload"]["event_type"] == "TRADE"
    assert captured["request_payload"]["interval"] == 5
    assert captured["request_payload"]["gap_fill_initial_bar"] is True
    assert captured["timeout_seconds"] == 90


def test_run_bdh_request_builds_adjustment_request_elements(monkeypatch: pytest.MonkeyPatch):
    captured: dict = {}

    def fake_run_request(request_payload: dict, *, timeout_seconds: int) -> dict:
        captured["request_payload"] = request_payload
        captured["timeout_seconds"] = timeout_seconds
        return {"status": "success", "operation": "bdh", "results": []}

    monkeypatch.setattr(service, "_run_request", fake_run_request)

    service.run_bdh_request(
        securities=["AAPL US Equity"],
        fields=["PX_LAST"],
        start_date="2026-01-01",
        end_date="2026-01-31",
        adjustment="split_and_dividend",
        timeout_seconds=90,
    )

    assert captured["request_payload"]["adjustment"] == "split_and_dividend"
    assert captured["request_payload"]["adjustment_request_elements"] == {
        "adjustmentNormal": True,
        "adjustmentAbnormal": True,
        "adjustmentSplit": True,
        "adjustmentFollowDPDF": False,
    }
    assert captured["timeout_seconds"] == 90


def test_run_bond_analytics_request_uses_default_fields(monkeypatch: pytest.MonkeyPatch):
    captured: dict = {}

    def fake_bdp_request(**kwargs) -> dict:
        captured.update(kwargs)
        return {"status": "success", "operation": "bdp", "results": []}

    monkeypatch.setattr(service, "run_bdp_request", fake_bdp_request)

    service.run_bond_analytics_request(securities=["US91282CKV27 Govt"])

    assert captured["securities"] == ["US91282CKV27 Govt"]
    assert captured["fields"] == service.DEFAULT_BOND_ANALYTICS_FIELDS


def test_run_chain_request_uses_default_field(monkeypatch: pytest.MonkeyPatch):
    captured: dict = {}

    def fake_bds_request(**kwargs) -> dict:
        captured.update(kwargs)
        return {"status": "success", "operation": "bds", "results": []}

    monkeypatch.setattr(service, "run_bds_request", fake_bds_request)

    service.run_chain_request(securities=["ES1 Index"])

    assert captured["field"] == service.DEFAULT_CHAIN_FIELD


def test_run_validate_request_builds_validate_operation(monkeypatch: pytest.MonkeyPatch):
    captured: dict = {}

    def fake_run_request(request_payload: dict, *, timeout_seconds: int) -> dict:
        captured["request_payload"] = request_payload
        captured["timeout_seconds"] = timeout_seconds
        return {"status": "success", "operation": "validate", "valid": True}

    monkeypatch.setattr(service, "_run_request", fake_run_request)

    payload = service.run_validate_request(
        service="//blp/refdata",
        request_type="ReferenceDataRequest",
        payload={"securities": ["AAPL US Equity"], "fields": ["PX_LAST"]},
        timeout_seconds=45,
    )

    assert payload["operation"] == "validate"
    assert captured["request_payload"]["operation"] == "validate"
    assert captured["request_payload"]["service"] == "//blp/refdata"
    assert captured["request_payload"]["request_type"] == "ReferenceDataRequest"
    assert captured["request_payload"]["payload"]["fields"] == ["PX_LAST"]
    assert captured["timeout_seconds"] == 45


def test_run_capabilities_request_builds_capabilities_operation(monkeypatch: pytest.MonkeyPatch):
    captured: dict = {}

    def fake_run_request(request_payload: dict, *, timeout_seconds: int) -> dict:
        captured["request_payload"] = request_payload
        captured["timeout_seconds"] = timeout_seconds
        return {"status": "success", "operation": "capabilities", "services": []}

    monkeypatch.setattr(service, "_run_request", fake_run_request)

    payload = service.run_capabilities_request(
        service="//blp/refdata",
        services=["//blp/apiflds", "//blp/refdata"],
        timeout_seconds=45,
    )

    assert payload["operation"] == "capabilities"
    assert captured["request_payload"]["operation"] == "capabilities"
    assert captured["request_payload"]["services"] == ["//blp/refdata", "//blp/apiflds"]
    assert captured["timeout_seconds"] == 45


def test_template_from_schema_payload_builds_required_skeleton():
    schema_payload = {
        "operations": [
            {
                "name": "ReferenceDataRequest",
                "requestDefinition": {
                    "name": "ReferenceDataRequest",
                    "minValues": 1,
                    "maxValues": 1,
                    "datatype": "SEQUENCE",
                    "typeName": "ReferenceDataRequest",
                    "isComplex": True,
                    "children": [
                        {
                            "name": "securities",
                            "minValues": 1,
                            "maxValues": 2147483647,
                            "datatype": "STRING",
                            "typeName": "string",
                            "isComplex": False,
                            "description": "",
                            "status": "ACTIVE",
                            "children": [],
                        },
                        {
                            "name": "fields",
                            "minValues": 1,
                            "maxValues": 2147483647,
                            "datatype": "STRING",
                            "typeName": "string",
                            "isComplex": False,
                            "description": "",
                            "status": "ACTIVE",
                            "children": [],
                        },
                        {
                            "name": "returnEids",
                            "minValues": 0,
                            "maxValues": 1,
                            "datatype": "BOOL",
                            "typeName": "bool",
                            "isComplex": False,
                            "description": "",
                            "status": "ACTIVE",
                            "children": [],
                        },
                    ],
                },
            }
        ]
    }

    template = service._template_from_schema_payload(
        schema_payload,
        service="//blp/refdata",
        request_type="ReferenceDataRequest",
        include_optional=False,
    )

    assert template["operation"] == "template"
    assert template["schema_version"] == "bbg2pc.request_template.v1"
    assert template["payload"] == {"securities": ["<security>"], "fields": ["<field>"]}
    assert template["required_paths"] == ["$.securities", "$.fields"]
    assert "$.returnEids" in template["optional_paths"]
    assert template["schema_digest"].startswith("sha256:")


def test_validate_request_script_includes_schema_required_validation():
    script = service._build_request_script(
        {
            "operation": "validate",
            "service": "//blp/refdata",
            "request_type": "ReferenceDataRequest",
            "payload": {},
        }
    )

    assert "_find_request_definition" in script
    assert "_validate_complex_payload" in script
    assert "MISSING_REQUIRED_ELEMENT" in script
    assert "schema_validation" in script
    compile(script, "<validate-request-script>", "exec")


def test_capabilities_request_script_dispatches_capabilities_operation():
    script = service._build_request_script(
        {
            "operation": "capabilities",
            "service": "",
            "services": ["//blp/refdata"],
        }
    )

    assert "_run_capabilities" in script
    assert 'REQUEST.get("operation") == "capabilities"' in script
    compile(script, "<capabilities-request-script>", "exec")


def test_normalize_iso_datetime_rejects_invalid_value():
    with pytest.raises(ValueError):
        service._normalize_iso_datetime("20260327", field_name="start_datetime")
