from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

import pytest

from bbg2pc.quota_guard import BloombergBudgetExceededError
from bbg2pc.usage_guard import (
    BloombergUsageGuardBlockedError,
    BloombergWorkflowReviewError,
    GuardedBloombergClient,
    UsageGuardConfig,
    contains_workflow_review,
    _estimate_payload_hits,
    _read_recent_ledger_records,
)


class FakeBloombergClient:
    def __init__(self, payload: dict[str, Any] | None = None) -> None:
        self.payload = payload
        self.bdp_calls = 0
        self.schema_calls = 0
        self.capabilities_calls = 0
        self.template_calls = 0

    def bdp(
        self,
        securities: list[str],
        fields: list[str],
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any]:
        self.bdp_calls += 1
        if self.payload is not None:
            return self.payload
        return {
            "operation": "bdp",
            "call": self.bdp_calls,
            "securities": list(securities),
            "fields": list(fields),
        }

    def schema(
        self,
        service: str,
        request_type: str | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any]:
        self.schema_calls += 1
        return {"operation": "schema", "call": self.schema_calls, "service": service, "request_type": request_type}

    def capabilities(
        self,
        service: str | None = None,
        services: list[str] | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any]:
        self.capabilities_calls += 1
        return {
            "operation": "capabilities",
            "call": self.capabilities_calls,
            "service": service,
            "services": list(services or []),
        }

    def request_template(
        self,
        service: str,
        request_type: str,
        include_optional: bool = False,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any]:
        self.template_calls += 1
        return {
            "operation": "template",
            "call": self.template_calls,
            "service": service,
            "request_type": request_type,
            "include_optional": include_optional,
        }


class FakeReferenceDataClient:
    def __init__(self) -> None:
        self.bdp_calls: list[dict[str, Any]] = []
        self.bds_calls: list[dict[str, Any]] = []

    def bdp(
        self,
        securities: list[str],
        fields: list[str],
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any]:
        self.bdp_calls.append({"securities": list(securities), "fields": list(fields)})
        return {
            "service": "//blp/refdata",
            "requestType": "ReferenceDataRequest",
            "messages": [
                {
                    "eventType": "RESPONSE",
                    "messageType": "ReferenceDataResponse",
                    "payload": {
                        "securityData": [
                            {
                                "security": security,
                                "eidData": [],
                                "fieldExceptions": [],
                                "fieldData": {field: f"{security}:{field}" for field in fields},
                                "sequenceNumber": index,
                            }
                            for index, security in enumerate(securities)
                        ]
                    },
                }
            ],
        }

    def bds(
        self,
        securities: list[str],
        field: str,
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any]:
        self.bds_calls.append({"securities": list(securities), "field": field})
        return {
            "service": "//blp/refdata",
            "requestType": "ReferenceDataRequest",
            "messages": [
                {
                    "eventType": "RESPONSE",
                    "messageType": "ReferenceDataResponse",
                    "payload": {
                        "securityData": [
                            {
                                "security": security,
                                "eidData": [],
                                "fieldExceptions": [],
                                "fieldData": {
                                    field: [
                                        {"member": f"{security}:member-1"},
                                        {"member": f"{security}:member-2"},
                                    ]
                                },
                                "sequenceNumber": index,
                            }
                            for index, security in enumerate(securities)
                        ]
                    },
                }
            ],
        }

    def bdh(
        self,
        securities: list[str],
        fields: list[str],
        start_date: str,
        end_date: str,
        periodicity: str = "DAILY",
        overrides: Mapping[str, Any] | None = None,
        adjustment: str | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any]:
        self.bdp_calls.append({"operation": "bdh", "securities": list(securities), "fields": list(fields), "adjustment": adjustment})
        rows = [
            {"date": "2026-04-20", **{field: f"{field}-0420" for field in fields}},
            {"date": "2026-04-21", **{field: f"{field}-0421" for field in fields}},
            {"date": "2026-04-22", **{field: f"{field}-0422" for field in fields}},
        ]
        return {
            "status": "success",
            "operation": "bdh",
            "results": [
                {
                    "security": security,
                    "rows": [dict(row) for row in rows],
                    "field_exceptions": [],
                    "security_error": None,
                }
                for security in securities
            ],
            "response_errors": [],
            "adjustment": {"policy": adjustment or "bloomberg_default_unspecified"},
        }


def guard_config(tmp_path: Path) -> UsageGuardConfig:
    return UsageGuardConfig(
        state_dir=tmp_path,
        cache_enabled=True,
        guard_enabled=True,
        cache_ttl_seconds=0,
        workflow_block_seconds=60,
    )


def guard_config_with_stale_policy(tmp_path: Path, *, serve_stale_cache: bool) -> UsageGuardConfig:
    return UsageGuardConfig(
        state_dir=tmp_path,
        cache_enabled=True,
        guard_enabled=True,
        cache_ttl_seconds=0,
        workflow_block_seconds=60,
        serve_stale_cache=serve_stale_cache,
    )


def test_guarded_client_persists_cache_until_update_requested(tmp_path: Path) -> None:
    raw = FakeBloombergClient()
    guard = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1000.0)

    first = guard.bdp(["AAPL US Equity"], ["PX_LAST"])
    second = guard.bdp(["AAPL US Equity"], ["PX_LAST"])
    refreshed = guard.bdp(["AAPL US Equity"], ["PX_LAST"], update=True)
    third = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1001.0).bdp(
        ["AAPL US Equity"],
        ["PX_LAST"],
    )

    assert first["call"] == 1
    assert second["call"] == 1
    assert refreshed["call"] == 2
    assert third["call"] == 2
    assert first["bbg2pc_cache"]["hit"] is False
    assert first["bbg2pc_cache"]["source"] == "live"
    assert second["bbg2pc_cache"]["hit"] is True
    assert second["bbg2pc_cache"]["source"] == "exact"
    assert second["bbg2pc_cache"]["raw_complete"] is True
    assert second["bbg2pc_cache"]["freshness"]["policy"] == "volatile_reference"
    assert second["bbg2pc_cache"]["fresh"] is True
    assert raw.bdp_calls == 2


def test_guarded_client_marks_stale_cache_hit_when_stale_serving_is_enabled(tmp_path: Path) -> None:
    raw = FakeBloombergClient()
    config = guard_config_with_stale_policy(tmp_path, serve_stale_cache=True)

    GuardedBloombergClient(raw, config=config, clock=lambda: 1000.0).bdp(
        ["AAPL US Equity"],
        ["PX_LAST"],
    )
    cached = GuardedBloombergClient(raw, config=config, clock=lambda: 1101.0).bdp(
        ["AAPL US Equity"],
        ["PX_LAST"],
    )

    assert cached["call"] == 1
    assert raw.bdp_calls == 1
    assert cached["bbg2pc_cache"]["hit"] is True
    assert cached["bbg2pc_cache"]["fresh"] is False
    assert cached["bbg2pc_cache"]["age_seconds"] == 101
    assert cached["bbg2pc_cache"]["stale_hit_served"] is True
    assert cached["bbg2pc_cache"]["serve_stale_cache"] is True


def test_guarded_client_rejects_stale_cache_hits_by_default(tmp_path: Path) -> None:
    raw = FakeBloombergClient()
    config = guard_config(tmp_path)

    GuardedBloombergClient(raw, config=config, clock=lambda: 1000.0).bdp(
        ["AAPL US Equity"],
        ["PX_LAST"],
    )
    refreshed = GuardedBloombergClient(raw, config=config, clock=lambda: 1101.0).bdp(
        ["AAPL US Equity"],
        ["PX_LAST"],
    )

    assert refreshed["call"] == 2
    assert raw.bdp_calls == 2
    assert refreshed["bbg2pc_cache"]["hit"] is False
    assert refreshed["bbg2pc_cache"]["source"] == "live"
    assert refreshed["bbg2pc_cache"]["fresh"] is True
    assert refreshed["bbg2pc_cache"]["stale_hit_served"] is False


def test_guarded_client_records_cache_hits_in_ledger(tmp_path: Path) -> None:
    raw = FakeBloombergClient()
    guard = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1000.0)

    guard.schema("//blp/refdata", request_type="ReferenceDataRequest")
    guard.schema("//blp/refdata", request_type="ReferenceDataRequest")

    records = [
        json.loads(line)
        for line in (tmp_path / "usage.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert records[0]["cache_hit"] is False
    assert records[1]["cache_hit"] is True
    assert records[1]["estimated_hits"] == 0


def test_usage_summary_reports_units_cache_hits_and_blocks(tmp_path: Path) -> None:
    raw = FakeBloombergClient()
    guard = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1000.0)

    guard.schema("//blp/refdata", request_type="ReferenceDataRequest")
    guard.schema("//blp/refdata", request_type="ReferenceDataRequest")
    guard.bdp(["AAPL US Equity"], ["PX_LAST", "PX_VOLUME"])

    summary = guard.usage_summary(limit=20)

    assert summary["operation"] == "usage_summary"
    assert summary["record_count"] == 3
    assert summary["cache_hits"] == 1
    assert summary["estimated_units"] == 2
    assert summary["by_operation"]["schema"]["cache_hits"] == 1
    assert summary["by_operation"]["bdp"]["estimated_units"] == 2


def test_read_recent_ledger_records_keeps_tail_and_skips_bad_json(tmp_path: Path) -> None:
    ledger = tmp_path / "usage.jsonl"
    ledger.write_text(
        "\n".join(
            [
                json.dumps({"operation": "old"}),
                "not-json",
                json.dumps({"operation": "schema"}),
                json.dumps(["not", "object"]),
                json.dumps({"operation": "bdp"}),
            ]
        ),
        encoding="utf-8",
    )

    records = _read_recent_ledger_records(ledger, limit=2)

    assert records == [{"operation": "schema"}, {"operation": "bdp"}]
    assert _read_recent_ledger_records(ledger, limit=0) == []


def test_guarded_client_caches_capabilities_and_templates(tmp_path: Path) -> None:
    raw = FakeBloombergClient()
    guard = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1000.0)

    capabilities_first = guard.capabilities(service="//blp/refdata")
    capabilities_second = guard.capabilities(service="//blp/refdata")
    template_first = guard.request_template("//blp/refdata", "ReferenceDataRequest")
    template_second = guard.request_template("//blp/refdata", "ReferenceDataRequest")
    template_refresh = guard.request_template("//blp/refdata", "ReferenceDataRequest", update=True)

    assert capabilities_first["call"] == 1
    assert capabilities_second["call"] == 1
    assert template_first["call"] == 1
    assert template_second["call"] == 1
    assert template_refresh["call"] == 2
    assert capabilities_second["bbg2pc_cache"]["hit"] is True
    assert template_second["bbg2pc_cache"]["hit"] is True
    assert raw.capabilities_calls == 1
    assert raw.template_calls == 2


def test_budget_guard_blocks_large_uncached_request(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("BBG2PC_MAX_REQUEST_UNITS", "2")
    raw = FakeBloombergClient()
    guard = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1000.0)

    with pytest.raises(BloombergBudgetExceededError) as exc_info:
        guard.bdp(["AAPL US Equity", "MSFT US Equity"], ["PX_LAST", "PX_VOLUME"])

    assert raw.bdp_calls == 0
    assert exc_info.value.decision.estimated_units == 4
    assert exc_info.value.decision.confirm_token


def test_budget_confirm_allows_large_request(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("BBG2PC_MAX_REQUEST_UNITS", "2")
    raw = FakeBloombergClient()
    guard = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1000.0)

    with pytest.raises(BloombergBudgetExceededError) as exc_info:
        guard.bdp(["AAPL US Equity", "MSFT US Equity"], ["PX_LAST", "PX_VOLUME"])

    result = guard.bdp(
        ["AAPL US Equity", "MSFT US Equity"],
        ["PX_LAST", "PX_VOLUME"],
        budget_confirm=exc_info.value.decision.confirm_token,
    )

    assert result["call"] == 1
    assert raw.bdp_calls == 1


def test_budget_guard_does_not_block_cache_hits(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    raw = FakeBloombergClient()
    guard = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1000.0)

    monkeypatch.setenv("BBG2PC_MAX_REQUEST_UNITS", "10")
    first = guard.bdp(["AAPL US Equity", "MSFT US Equity"], ["PX_LAST", "PX_VOLUME"])
    monkeypatch.setenv("BBG2PC_MAX_REQUEST_UNITS", "1")
    second = guard.bdp(["AAPL US Equity", "MSFT US Equity"], ["PX_LAST", "PX_VOLUME"])

    assert first["call"] == 1
    assert second["call"] == 1
    assert raw.bdp_calls == 1


def test_bdp_cell_cache_serves_subset_without_new_bloomberg_call(tmp_path: Path) -> None:
    raw = FakeReferenceDataClient()
    guard = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1000.0)

    first = guard.bdp(["AAPL US Equity"], ["PX_LAST", "PX_VOLUME"])
    second = guard.bdp(["AAPL US Equity"], ["PX_LAST"])

    assert len(raw.bdp_calls) == 1
    assert raw.bdp_calls[0] == {"securities": ["AAPL US Equity"], "fields": ["PX_LAST", "PX_VOLUME"]}
    assert first["messages"][0]["payload"]["securityData"][0]["fieldData"]["PX_LAST"] == "AAPL US Equity:PX_LAST"
    assert second["messages"][0]["payload"]["securityData"][0]["fieldData"] == {
        "PX_LAST": "AAPL US Equity:PX_LAST"
    }
    assert second["bbg2pc_cache"]["hit"] is True
    assert second["bbg2pc_cache"]["source"] == "bdp_cell"
    assert second["bbg2pc_cache"]["raw_complete"] is False


def test_cache_preflight_reports_exact_and_synthetic_cache_hits(tmp_path: Path) -> None:
    raw = FakeReferenceDataClient()
    guard = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1000.0)

    guard.bdp(["AAPL US Equity"], ["PX_LAST", "PX_VOLUME"])
    exact = guard.cache_preflight(
        "bdp",
        {"securities": ["AAPL US Equity"], "fields": ["PX_LAST", "PX_VOLUME"]},
    )
    synthetic = guard.cache_preflight(
        "bbg_bdp",
        {"securities": ["AAPL US Equity"], "fields": ["PX_LAST"]},
    )

    assert exact["send_to_bloomberg"] is False
    assert exact["cache"]["exact_hit"] is True
    assert exact["cache"]["raw_complete"] is True
    assert exact["cache"]["freshness"]["policy"] == "volatile_reference"
    assert exact["cache"]["fresh"] is True
    assert exact["cache"]["usable_hit"] is True
    assert exact["cache"]["stale_hit_served"] is False
    assert synthetic["cache"]["exact_hit"] is False
    assert synthetic["cache"]["synthetic_hit"] is True
    assert synthetic["cache"]["synthetic_source"] == "bdp_cell"
    assert synthetic["cache"]["usable_hit"] is True


def test_cache_preflight_reports_when_stale_cache_would_be_rejected(tmp_path: Path) -> None:
    raw = FakeReferenceDataClient()
    config = guard_config(tmp_path)
    GuardedBloombergClient(raw, config=config, clock=lambda: 1000.0).bdp(["AAPL US Equity"], ["PX_LAST"])

    preflight = GuardedBloombergClient(raw, config=config, clock=lambda: 1101.0).cache_preflight(
        "bdp",
        {"securities": ["AAPL US Equity"], "fields": ["PX_LAST"]},
    )

    assert preflight["cache"]["exact_hit"] is True
    assert preflight["cache"]["usable_hit"] is False
    assert preflight["cache"]["fresh"] is False
    assert preflight["cache"]["stale_hit_served"] is False
    assert preflight["send_to_bloomberg"] is True


def test_cache_preflight_uses_fresh_synthetic_hit_when_exact_hit_is_stale(tmp_path: Path) -> None:
    raw = FakeReferenceDataClient()
    config = guard_config(tmp_path)
    GuardedBloombergClient(raw, config=config, clock=lambda: 1000.0).bdp(["AAPL US Equity"], ["PX_LAST"])
    GuardedBloombergClient(raw, config=config, clock=lambda: 1080.0).bdp(
        ["AAPL US Equity"],
        ["PX_LAST", "PX_VOLUME"],
        update=True,
    )

    preflight = GuardedBloombergClient(raw, config=config, clock=lambda: 1101.0).cache_preflight(
        "bdp",
        {"securities": ["AAPL US Equity"], "fields": ["PX_LAST"]},
    )

    assert preflight["cache"]["exact_hit"] is True
    assert preflight["cache"]["synthetic_hit"] is True
    assert preflight["cache"]["synthetic_source"] == "bdp_cell"
    assert preflight["cache"]["usable_hit"] is True
    assert preflight["cache"]["raw_complete"] is False
    assert preflight["cache"]["fresh"] is True
    assert preflight["cache"]["age_seconds"] == 21
    assert preflight["send_to_bloomberg"] is False


def test_synthetic_cache_respects_stale_policy(tmp_path: Path) -> None:
    raw = FakeReferenceDataClient()
    config = guard_config(tmp_path)

    GuardedBloombergClient(raw, config=config, clock=lambda: 1000.0).bdp(
        ["AAPL US Equity"],
        ["PX_LAST", "PX_VOLUME"],
    )
    refreshed = GuardedBloombergClient(raw, config=config, clock=lambda: 1101.0).bdp(
        ["AAPL US Equity"],
        ["PX_LAST"],
    )

    assert len(raw.bdp_calls) == 2
    assert refreshed["bbg2pc_cache"]["source"] == "live"


def test_synthetic_cache_can_serve_stale_when_enabled(tmp_path: Path) -> None:
    raw = FakeReferenceDataClient()
    config = guard_config_with_stale_policy(tmp_path, serve_stale_cache=True)

    GuardedBloombergClient(raw, config=config, clock=lambda: 1000.0).bdp(
        ["AAPL US Equity"],
        ["PX_LAST", "PX_VOLUME"],
    )
    cached = GuardedBloombergClient(raw, config=config, clock=lambda: 1101.0).bdp(
        ["AAPL US Equity"],
        ["PX_LAST"],
    )

    assert len(raw.bdp_calls) == 1
    assert cached["bbg2pc_cache"]["source"] == "bdp_cell"
    assert cached["bbg2pc_cache"]["fresh"] is False
    assert cached["bbg2pc_cache"]["stale_hit_served"] is True


def test_bdp_cell_cache_preserves_security_and_field_order(tmp_path: Path) -> None:
    raw = FakeReferenceDataClient()
    guard = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1000.0)

    guard.bdp(["MSFT US Equity", "AAPL US Equity"], ["PX_VOLUME", "PX_LAST"])
    cached = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1001.0).bdp(
        ["AAPL US Equity", "MSFT US Equity"],
        ["PX_LAST", "PX_VOLUME"],
    )

    security_data = cached["messages"][0]["payload"]["securityData"]
    assert [item["security"] for item in security_data] == ["AAPL US Equity", "MSFT US Equity"]
    assert list(security_data[0]["fieldData"]) == ["PX_LAST", "PX_VOLUME"]
    assert len(raw.bdp_calls) == 1


def test_bds_snapshot_cache_serves_security_subset_without_new_bloomberg_call(tmp_path: Path) -> None:
    raw = FakeReferenceDataClient()
    guard = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1000.0)

    guard.bds(["SPX Index", "NDX Index"], "INDX_MEMBERS")
    cached = guard.bds(["NDX Index"], "INDX_MEMBERS")

    assert len(raw.bds_calls) == 1
    assert raw.bds_calls[0] == {"securities": ["SPX Index", "NDX Index"], "field": "INDX_MEMBERS"}
    security_data = cached["messages"][0]["payload"]["securityData"]
    assert [item["security"] for item in security_data] == ["NDX Index"]
    assert security_data[0]["fieldData"]["INDX_MEMBERS"] == [
        {"member": "NDX Index:member-1"},
        {"member": "NDX Index:member-2"},
    ]
    assert cached["bbg2pc_cache"]["source"] == "bds_snapshot"
    assert cached["bbg2pc_cache"]["raw_complete"] is False


def test_bdh_range_cache_serves_covered_subrange_without_new_bloomberg_call(tmp_path: Path) -> None:
    raw = FakeReferenceDataClient()
    guard = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1000.0)

    guard.bdh(["AAPL US Equity"], ["PX_LAST"], "2026-04-20", "2026-04-22")
    cached = guard.bdh(["AAPL US Equity"], ["PX_LAST"], "2026-04-21", "2026-04-21")

    assert len([call for call in raw.bdp_calls if call.get("operation") == "bdh"]) == 1
    assert cached["operation"] == "bdh"
    assert cached["results"][0]["security"] == "AAPL US Equity"
    assert cached["results"][0]["rows"] == [{"date": "2026-04-21", "PX_LAST": "PX_LAST-0421"}]
    assert cached["bbg2pc_cache"]["source"] == "bdh_range"
    assert cached["bbg2pc_cache"]["raw_complete"] is False


def test_bdh_range_cache_refetches_outside_coverage(tmp_path: Path) -> None:
    raw = FakeReferenceDataClient()
    guard = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1000.0)

    guard.bdh(["AAPL US Equity"], ["PX_LAST"], "2026-04-20", "2026-04-22")
    guard.bdh(["AAPL US Equity"], ["PX_LAST"], "2026-04-19", "2026-04-22")

    assert len([call for call in raw.bdp_calls if call.get("operation") == "bdh"]) == 2


def test_bdh_range_cache_keeps_adjustment_policy_separate(tmp_path: Path) -> None:
    raw = FakeReferenceDataClient()
    guard = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1000.0)

    guard.bdh(["AAPL US Equity"], ["PX_LAST"], "2026-04-20", "2026-04-22", adjustment="raw")
    guard.bdh(["AAPL US Equity"], ["PX_LAST"], "2026-04-21", "2026-04-21", adjustment="split")
    cached = guard.bdh(["AAPL US Equity"], ["PX_LAST"], "2026-04-21", "2026-04-21", adjustment="raw")

    calls = [call for call in raw.bdp_calls if call.get("operation") == "bdh"]
    assert [call["adjustment"] for call in calls] == ["raw", "split"]
    assert cached["adjustment"]["policy"] == "raw"
    assert cached["adjustment"]["schema_verified"] is False
    assert cached["adjustment"]["verification_method"] == "static_mapping_unverified"


def test_price_history_requires_adjustment(tmp_path: Path) -> None:
    guard = GuardedBloombergClient(FakeReferenceDataClient(), config=guard_config(tmp_path), clock=lambda: 1000.0)

    with pytest.raises(ValueError, match="explicit adjustment"):
        guard.price_history(["AAPL US Equity"], "2026-04-20", "2026-04-22")


def test_total_return_history_uses_bdh_cache_and_raw_adjustment(tmp_path: Path) -> None:
    raw = FakeReferenceDataClient()
    guard = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: 1000.0)

    guard.total_return_history(
        ["AAPL US Equity"],
        "2026-04-20",
        "2026-04-22",
        field="TOT_RETURN_INDEX_GROSS_DVDS",
    )
    guard.total_return_history(
        ["AAPL US Equity"],
        "2026-04-21",
        "2026-04-21",
        field="TOT_RETURN_INDEX_GROSS_DVDS",
    )

    calls = [call for call in raw.bdp_calls if call.get("operation") == "bdh"]
    assert len(calls) == 1
    assert calls[0]["adjustment"] == "raw"


def test_workflow_review_response_sets_short_lived_block(tmp_path: Path) -> None:
    raw = FakeBloombergClient(
        {
            "responseError": {
                "category": "LIMIT",
                "subcategory": "WORKFLOW_REVIEW_NEEDED",
                "message": "Workflow review needed",
            }
        }
    )
    now = 1000.0
    guard = GuardedBloombergClient(raw, config=guard_config(tmp_path), clock=lambda: now)

    with pytest.raises(BloombergWorkflowReviewError):
        guard.bdp(["EURUSD Curncy"], ["BID"])
    with pytest.raises(BloombergUsageGuardBlockedError):
        guard.bdp(["EURUSD Curncy"], ["BID"])

    assert raw.bdp_calls == 1
    blocks = json.loads((tmp_path / "workflow_blocks.json").read_text(encoding="utf-8"))
    assert len(blocks["blocks"]) == 1


def test_workflow_review_detector_matches_nested_strings() -> None:
    assert contains_workflow_review(
        {
            "event": "SUBSCRIPTION_STATUS",
            "reason": {"description": "#N/A Review - WORKFLOW_REVIEW_NEEDED"},
        }
    )


def test_generic_request_estimator_counts_id_and_max_results() -> None:
    assert _estimate_payload_hits({"id": ["PX_LAST", "PX_VOLUME", "CUR_MKT_CAP"]}) == 3
    assert _estimate_payload_hits({"query": "AAPL", "maxResults": 250}) == 250


def test_generic_request_estimator_counts_nested_arrays_conservatively() -> None:
    payload = {
        "requests": [
            {"securities": ["AAPL US Equity", "MSFT US Equity"], "fields": ["PX_LAST", "PX_VOLUME"]},
            {"ids": ["IBM US Equity"], "fields": ["BID"]},
        ],
    }

    assert _estimate_payload_hits(payload) >= 6
