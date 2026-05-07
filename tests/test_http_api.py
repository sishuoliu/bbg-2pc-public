from __future__ import annotations

import json
from pathlib import Path

import pytest

from bbg2pc.http_server import BloombergApiServerConfig, dispatch_request, validate_http_server_security


class FakeBloombergService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def bloomberg_service_health(self) -> dict:
        self.calls.append(("health", {}))
        return {"session_ok": True}

    def run_bdp_request(self, **kwargs) -> dict:
        self.calls.append(("bdp", kwargs))
        return {"operation": "bdp", "results": []}

    def run_bdh_request(self, **kwargs) -> dict:
        self.calls.append(("bdh", kwargs))
        return {"operation": "bdh", "results": []}

    def run_bds_request(self, **kwargs) -> dict:
        self.calls.append(("bds", kwargs))
        return {"operation": "bds", "results": []}

    def run_intraday_bar_request(self, **kwargs) -> dict:
        self.calls.append(("intraday_bar", kwargs))
        return {"operation": "intraday_bar", "results": []}

    def run_index_members_request(self, **kwargs) -> dict:
        self.calls.append(("index_members", kwargs))
        return {"operation": "index_members", "results": []}

    def run_etf_holdings_request(self, **kwargs) -> dict:
        self.calls.append(("etf_holdings", kwargs))
        return {"operation": "etf_holdings", "results": []}

    def run_chain_request(self, **kwargs) -> dict:
        self.calls.append(("chain", kwargs))
        return {"operation": "chain", "results": []}

    def run_bond_analytics_request(self, **kwargs) -> dict:
        self.calls.append(("bond_analytics", kwargs))
        return {"operation": "bond_analytics", "results": []}

    def run_generic_request(self, **kwargs) -> dict:
        self.calls.append(("request", kwargs))
        return {"operation": "request", "messages": []}

    def run_validate_request(self, **kwargs) -> dict:
        self.calls.append(("validate", kwargs))
        return {"operation": "validate", "valid": True}

    def run_capabilities_request(self, **kwargs) -> dict:
        self.calls.append(("capabilities", kwargs))
        return {"operation": "capabilities", "services": []}

    def run_template_request(self, **kwargs) -> dict:
        self.calls.append(("template", kwargs))
        return {"operation": "template", "payload": {"securities": ["<security>"]}}

    def run_schema_request(self, **kwargs) -> dict:
        self.calls.append(("schema", kwargs))
        return {"operation": "schema", "operations": []}


class BrokenBloombergService(FakeBloombergService):
    def run_bdp_request(self, **kwargs) -> dict:
        raise RuntimeError("secret terminal path C:\\Users\\private\\bbg")


def assert_error_contract(payload: dict, *, message: str, code: str, status: int) -> None:
    assert payload["error"] == message
    assert payload["ok"] is False
    assert payload["schema_version"] == "bbg2pc.response.v1"
    assert payload["data"] is None
    assert payload["issues"] == []
    assert payload["error_info"]["message"] == message
    assert payload["error_info"]["code"] == code
    assert payload["error_info"]["origin"] == "python_http"
    assert payload["error_info"]["http_status"] == status
    assert "retryable" in payload["error_info"]


def test_dispatch_root_route():
    status, payload = dispatch_request(
        method="GET",
        raw_path="/",
        headers={},
        body=b"",
        config=BloombergApiServerConfig(api_token="secret"),
        service=FakeBloombergService(),
    )
    assert status == 200
    assert payload["service"] == "bbg-2pc"


def test_remote_http_bind_rejects_wildcard_cors_origin():
    with pytest.raises(ValueError, match="cors"):
        validate_http_server_security(host="0.0.0.0", cors_origin="*")


def test_local_http_bind_allows_wildcard_cors_origin():
    validate_http_server_security(host="127.0.0.1", cors_origin="*")


def test_dispatch_requires_auth_for_api_routes():
    status, payload = dispatch_request(
        method="GET",
        raw_path="/api/v1/health",
        headers={},
        body=b"",
        config=BloombergApiServerConfig(api_token="secret"),
        service=FakeBloombergService(),
    )
    assert status == 401
    assert "Authorization" in payload["error"]
    assert_error_contract(
        payload,
        message="Missing or invalid Authorization header.",
        code="UNAUTHORIZED",
        status=401,
    )


def test_dispatch_health_route_calls_service():
    service = FakeBloombergService()
    status, payload = dispatch_request(
        method="GET",
        raw_path="/api/v1/health",
        headers={"Authorization": "Bearer secret"},
        body=b"",
        config=BloombergApiServerConfig(api_token="secret"),
        service=service,
    )
    assert status == 200
    assert payload["session_ok"] is True
    assert service.calls == [("health", {})]


def test_dispatch_bdp_route_calls_service():
    service = FakeBloombergService()
    status, payload = dispatch_request(
        method="POST",
        raw_path="/api/v1/bdp",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps(
            {
                "securities": ["AAPL US Equity", "MSFT US Equity"],
                "fields": ["PX_LAST", "PX_VOLUME"],
                "overrides": {"EQY_FUND_CRNCY": "USD"},
                "timeout_seconds": 120,
            }
        ).encode("utf-8"),
        config=BloombergApiServerConfig(api_token="secret", request_timeout_seconds=300),
        service=service,
    )
    assert status == 200
    assert payload["operation"] == "bdp"
    assert service.calls[0][0] == "bdp"
    assert service.calls[0][1]["securities"] == ["AAPL US Equity", "MSFT US Equity"]
    assert service.calls[0][1]["fields"] == ["PX_LAST", "PX_VOLUME"]
    assert service.calls[0][1]["overrides"] == {"EQY_FUND_CRNCY": "USD"}
    assert service.calls[0][1]["timeout_seconds"] == 120


def test_dispatch_bdh_route_validates_required_fields():
    status, payload = dispatch_request(
        method="POST",
        raw_path="/api/v1/bdh",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps(
            {
                "securities": ["AAPL US Equity"],
                "fields": ["PX_LAST"],
            }
        ).encode("utf-8"),
        config=BloombergApiServerConfig(api_token="secret"),
        service=FakeBloombergService(),
    )
    assert status == 400
    assert payload["error"] == "start_date is required."
    assert_error_contract(payload, message="start_date is required.", code="BAD_REQUEST", status=400)


def test_dispatch_unexpected_exception_is_sanitized():
    status, payload = dispatch_request(
        method="POST",
        raw_path="/api/v1/bdp",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps(
            {
                "securities": ["AAPL US Equity"],
                "fields": ["PX_LAST"],
            }
        ).encode("utf-8"),
        config=BloombergApiServerConfig(api_token="secret"),
        service=BrokenBloombergService(),
    )

    encoded = json.dumps(payload, ensure_ascii=False)
    assert status == 500
    assert_error_contract(payload, message="Internal server error.", code="INTERNAL_ERROR", status=500)
    assert "secret terminal path" not in encoded
    assert "C:\\Users\\private" not in encoded


def test_dotnet_bridge_error_paths_use_structured_envelope():
    repo_root = Path(__file__).resolve().parents[1]
    bridge_source = (repo_root / "bbg2pc" / "BloombergBridgeServer.cs").read_text(encoding="utf-8")
    hub_source = (repo_root / "bbg2pc" / "MarketDataHub.cs").read_text(encoding="utf-8")

    assert "BuildErrorEnvelope" in bridge_source
    assert '"schema_version", "bbg2pc.response.v1"' in bridge_source
    assert '"Internal server error."' in bridge_source
    assert '{ "error", ex.Message }' not in bridge_source
    assert '{ "error", ex.Message }' not in hub_source
    assert '"Bloomberg market data stream error."' in hub_source


def test_dispatch_bdh_route_forwards_adjustment():
    service = FakeBloombergService()
    status, payload = dispatch_request(
        method="POST",
        raw_path="/api/v1/bdh",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps(
            {
                "securities": ["AAPL US Equity"],
                "fields": ["PX_LAST"],
                "start_date": "2026-01-01",
                "end_date": "2026-01-31",
                "adjustment": "split",
            }
        ).encode("utf-8"),
        config=BloombergApiServerConfig(api_token="secret"),
        service=service,
    )

    assert status == 200
    assert payload["operation"] == "bdh"
    assert service.calls[0][1]["adjustment"] == "split"


def test_dispatch_bds_route_calls_service():
    service = FakeBloombergService()
    status, payload = dispatch_request(
        method="POST",
        raw_path="/api/v1/bds",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps(
            {
                "securities": ["SPX Index"],
                "field": "INDX_MEMBERS",
            }
        ).encode("utf-8"),
        config=BloombergApiServerConfig(api_token="secret"),
        service=service,
    )
    assert status == 200
    assert payload["operation"] == "bds"
    assert service.calls[0][0] == "bds"
    assert service.calls[0][1]["field"] == "INDX_MEMBERS"


def test_dispatch_intraday_bars_route_calls_service():
    service = FakeBloombergService()
    status, payload = dispatch_request(
        method="POST",
        raw_path="/api/v1/intraday-bars",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps(
            {
                "security": "AAPL US Equity",
                "event_type": "TRADE",
                "interval": 15,
                "start_datetime": "2026-03-27T09:30:00",
                "end_datetime": "2026-03-27T16:00:00",
                "gap_fill_initial_bar": True,
            }
        ).encode("utf-8"),
        config=BloombergApiServerConfig(api_token="secret"),
        service=service,
    )
    assert status == 200
    assert payload["operation"] == "intraday_bar"
    assert service.calls[0][0] == "intraday_bar"
    assert service.calls[0][1]["interval"] == 15
    assert service.calls[0][1]["gap_fill_initial_bar"] is True


def test_dispatch_dotnet_only_routes_return_clear_python_fallback_error():
    status, payload = dispatch_request(
        method="POST",
        raw_path="/api/v1/intraday-ticks",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps(
            {
                "security": "EURUSD Curncy",
                "event_types": ["BID", "ASK"],
                "start_datetime": "2026-04-13T08:55:00Z",
                "end_datetime": "2026-04-13T09:00:00Z",
            }
        ).encode("utf-8"),
        config=BloombergApiServerConfig(api_token="secret"),
        service=FakeBloombergService(),
    )
    assert status == 501
    assert "Windows .NET server" in payload["error"]

    status_stream, payload_stream = dispatch_request(
        method="POST",
        raw_path="/api/v1/blp/subscribe",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps({"securities": ["EURUSD Curncy"], "fields": ["BID"]}).encode("utf-8"),
        config=BloombergApiServerConfig(api_token="secret"),
        service=FakeBloombergService(),
    )
    assert status_stream == 501
    assert "Python fallback server" in payload_stream["error"]


def test_dispatch_specialized_routes_use_defaults():
    service = FakeBloombergService()
    config = BloombergApiServerConfig(api_token="secret")

    status_index, payload_index = dispatch_request(
        method="POST",
        raw_path="/api/v1/index-members",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps({"securities": ["SPX Index"]}).encode("utf-8"),
        config=config,
        service=service,
    )
    status_holdings, payload_holdings = dispatch_request(
        method="POST",
        raw_path="/api/v1/etf-holdings",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps({"securities": ["SPY US Equity"]}).encode("utf-8"),
        config=config,
        service=service,
    )
    status_chain, payload_chain = dispatch_request(
        method="POST",
        raw_path="/api/v1/chain",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps({"securities": ["ES1 Index"]}).encode("utf-8"),
        config=config,
        service=service,
    )
    status_bond, payload_bond = dispatch_request(
        method="POST",
        raw_path="/api/v1/bond-analytics",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps({"securities": ["US91282CKV27 Govt"]}).encode("utf-8"),
        config=config,
        service=service,
    )

    assert status_index == 200
    assert payload_index["operation"] == "index_members"
    assert service.calls[0][1]["field"] == "INDX_MEMBERS"
    assert status_holdings == 200
    assert payload_holdings["operation"] == "etf_holdings"
    assert service.calls[1][1]["field"] == "ETF_UNDL_HOLDINGS"
    assert status_chain == 200
    assert payload_chain["operation"] == "chain"
    assert service.calls[2][1]["field"] == "CHAIN_TICKERS"
    assert status_bond == 200
    assert payload_bond["operation"] == "bond_analytics"
    assert service.calls[3][1]["fields"] is None


def test_dispatch_bond_analytics_fields_must_be_array():
    status, payload = dispatch_request(
        method="POST",
        raw_path="/api/v1/bond-analytics",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps(
            {
                "securities": ["US91282CKV27 Govt"],
                "fields": "PX_LAST",
            }
        ).encode("utf-8"),
        config=BloombergApiServerConfig(api_token="secret"),
        service=FakeBloombergService(),
    )
    assert status == 400
    assert payload["error"] == "fields must be a JSON array."


def test_dispatch_generic_request_route_calls_service():
    service = FakeBloombergService()
    status, payload = dispatch_request(
        method="POST",
        raw_path="/api/v1/blp/request",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps(
            {
                "service": "//blp/refdata",
                "request_type": "ReferenceDataRequest",
                "payload": {
                    "securities": ["AAPL US Equity"],
                    "fields": ["PX_LAST"],
                },
                "timeout_seconds": 90,
            }
        ).encode("utf-8"),
        config=BloombergApiServerConfig(api_token="secret"),
        service=service,
    )
    assert status == 200
    assert payload["operation"] == "request"
    assert service.calls[0][0] == "request"
    assert service.calls[0][1]["service"] == "//blp/refdata"
    assert service.calls[0][1]["request_type"] == "ReferenceDataRequest"
    assert service.calls[0][1]["payload"]["fields"] == ["PX_LAST"]
    assert service.calls[0][1]["timeout_seconds"] == 90


def test_dispatch_legacy_generic_request_route_calls_service():
    service = FakeBloombergService()
    status, payload = dispatch_request(
        method="POST",
        raw_path="/api/v1/request",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps(
            {
                "service": "//blp/refdata",
                "request_type": "ReferenceDataRequest",
                "payload": {},
            }
        ).encode("utf-8"),
        config=BloombergApiServerConfig(api_token="secret"),
        service=service,
    )
    assert status == 200
    assert payload["operation"] == "request"


def test_dispatch_validate_route_calls_service_without_sending_request():
    service = FakeBloombergService()
    status, payload = dispatch_request(
        method="POST",
        raw_path="/api/v1/blp/validate",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps(
            {
                "service": "//blp/refdata",
                "request_type": "ReferenceDataRequest",
                "payload": {
                    "securities": ["AAPL US Equity"],
                    "fields": ["PX_LAST"],
                },
                "timeout_seconds": 90,
            }
        ).encode("utf-8"),
        config=BloombergApiServerConfig(api_token="secret"),
        service=service,
    )
    assert status == 200
    assert payload["operation"] == "validate"
    assert payload["valid"] is True
    assert service.calls[0][0] == "validate"
    assert service.calls[0][1]["service"] == "//blp/refdata"
    assert service.calls[0][1]["request_type"] == "ReferenceDataRequest"
    assert service.calls[0][1]["payload"]["securities"] == ["AAPL US Equity"]
    assert service.calls[0][1]["timeout_seconds"] == 90


def test_dispatch_capabilities_routes_call_service():
    service = FakeBloombergService()
    config = BloombergApiServerConfig(api_token="secret")

    status_get, payload_get = dispatch_request(
        method="GET",
        raw_path="/api/v1/blp/capabilities",
        headers={"Authorization": "Bearer secret"},
        body=b"",
        config=config,
        service=service,
    )
    status_post, payload_post = dispatch_request(
        method="POST",
        raw_path="/api/v1/blp/capabilities",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps(
            {
                "service": "//blp/refdata",
                "services": ["//blp/apiflds"],
                "timeout_seconds": 90,
            }
        ).encode("utf-8"),
        config=config,
        service=service,
    )

    assert status_get == 200
    assert payload_get["operation"] == "capabilities"
    assert service.calls[0] == ("capabilities", {"timeout_seconds": 300})
    assert status_post == 200
    assert payload_post["operation"] == "capabilities"
    assert service.calls[1][0] == "capabilities"
    assert service.calls[1][1]["service"] == "//blp/refdata"
    assert service.calls[1][1]["services"] == ["//blp/apiflds"]
    assert service.calls[1][1]["timeout_seconds"] == 90


def test_dispatch_template_route_calls_service_and_validates_include_optional():
    service = FakeBloombergService()
    status, payload = dispatch_request(
        method="POST",
        raw_path="/api/v1/blp/template",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps(
            {
                "service": "//blp/refdata",
                "request_type": "ReferenceDataRequest",
                "include_optional": True,
                "timeout_seconds": 90,
            }
        ).encode("utf-8"),
        config=BloombergApiServerConfig(api_token="secret"),
        service=service,
    )
    assert status == 200
    assert payload["operation"] == "template"
    assert service.calls[0][0] == "template"
    assert service.calls[0][1]["include_optional"] is True

    bad_status, bad_payload = dispatch_request(
        method="POST",
        raw_path="/api/v1/blp/template",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps(
            {
                "service": "//blp/refdata",
                "request_type": "ReferenceDataRequest",
                "include_optional": "yes",
            }
        ).encode("utf-8"),
        config=BloombergApiServerConfig(api_token="secret"),
        service=FakeBloombergService(),
    )
    assert bad_status == 400
    assert bad_payload["error"] == "include_optional must be a boolean."


def test_dispatch_schema_route_calls_service():
    service = FakeBloombergService()
    status, payload = dispatch_request(
        method="POST",
        raw_path="/api/v1/blp/schema",
        headers={"Authorization": "Bearer secret"},
        body=json.dumps(
            {
                "service": "//blp/refdata",
                "request_type": "ReferenceDataRequest",
            }
        ).encode("utf-8"),
        config=BloombergApiServerConfig(api_token="secret"),
        service=service,
    )
    assert status == 200
    assert payload["operation"] == "schema"
    assert service.calls[0][0] == "schema"
    assert service.calls[0][1]["service"] == "//blp/refdata"
    assert service.calls[0][1]["request_type"] == "ReferenceDataRequest"


def test_dispatch_services_route_returns_hints():
    status, payload = dispatch_request(
        method="GET",
        raw_path="/api/v1/blp/services",
        headers={"Authorization": "Bearer secret"},
        body=b"",
        config=BloombergApiServerConfig(api_token="secret"),
        service=FakeBloombergService(),
    )
    assert status == 200
    assert "//blp/refdata" in payload["knownServices"]
