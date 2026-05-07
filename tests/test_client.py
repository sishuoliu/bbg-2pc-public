from __future__ import annotations

import json
from io import BytesIO
from urllib.error import HTTPError

import pytest

from bbg2pc.client import BloombergApiError, BloombergHttpClient, _should_bypass_proxy_for_url
from bbg2pc.cli_client import _payload_has_non_null_field


class DummyResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.status_checked = False

    def raise_for_status(self) -> None:
        self.status_checked = True

    def json(self) -> dict:
        return self.payload


class DummySession:
    def __init__(self, payload: dict | None = None) -> None:
        self.payload = payload or {"ok": True}
        self.calls: list[dict] = []

    def request(self, **kwargs):
        self.calls.append(kwargs)
        return DummyResponse(self.payload)


class DummyStreamResponse:
    def __init__(self, lines: list[bytes]) -> None:
        self.lines = lines
        self.closed = False

    def __iter__(self):
        return iter(self.lines)

    def close(self) -> None:
        self.closed = True


def test_client_health_request():
    session = DummySession({"session_ok": True})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)
    payload = client.health()
    assert payload["session_ok"] is True
    assert session.calls[0]["method"] == "GET"
    assert session.calls[0]["url"] == "http://127.0.0.1:8787/healthz"


def test_client_bypasses_proxy_for_loopback_urls(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:8080")

    assert _should_bypass_proxy_for_url("http://127.0.0.1:8787")
    assert _should_bypass_proxy_for_url("http://localhost:8787")
    assert _should_bypass_proxy_for_url("http://[::1]:8787")
    assert not _should_bypass_proxy_for_url("http://bbg-workstation.example:8787")


def test_client_can_opt_into_proxy_for_loopback_url(monkeypatch):
    monkeypatch.setenv("BBG_API_USE_PROXY", "1")

    assert not _should_bypass_proxy_for_url("http://127.0.0.1:8787")


def test_client_bdp_request_payload():
    session = DummySession({"operation": "bdp"})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)
    payload = client.bdp(
        securities=["AAPL US Equity"],
        fields=["PX_LAST", "PX_VOLUME"],
        overrides={"EQY_FUND_CRNCY": "USD"},
        timeout_seconds=120,
    )
    assert payload["operation"] == "bdp"
    assert session.calls[0]["method"] == "POST"
    assert session.calls[0]["json"]["securities"] == ["AAPL US Equity"]
    assert session.calls[0]["json"]["fields"] == ["PX_LAST", "PX_VOLUME"]
    assert session.calls[0]["json"]["overrides"] == {"EQY_FUND_CRNCY": "USD"}
    assert session.calls[0]["json"]["timeout_seconds"] == 120
    assert session.calls[0]["headers"]["Authorization"] == "Bearer secret"
    assert session.calls[0]["timeout"] == 120


def test_client_bdh_request_payload_includes_adjustment():
    session = DummySession({"operation": "bdh"})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    payload = client.bdh(
        securities=["AAPL US Equity"],
        fields=["PX_LAST"],
        start_date="2026-01-01",
        end_date="2026-01-31",
        adjustment="split_and_dividend",
    )

    assert payload["operation"] == "bdh"
    assert session.calls[0]["url"] == "http://127.0.0.1:8787/api/v1/bdh"
    assert session.calls[0]["json"]["adjustment"] == "split_and_dividend"


def test_client_price_history_uses_bdh_with_explicit_adjustment():
    session = DummySession({"operation": "bdh"})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    client.price_history(
        securities=["AAPL US Equity"],
        fields=["PX_LAST"],
        start_date="2026-01-01",
        end_date="2026-01-31",
        adjustment="split",
    )

    assert session.calls[0]["url"] == "http://127.0.0.1:8787/api/v1/bdh"
    assert session.calls[0]["json"]["fields"] == ["PX_LAST"]
    assert session.calls[0]["json"]["adjustment"] == "split"


def test_client_total_return_history_uses_raw_bdh_total_return_field():
    session = DummySession({"operation": "bdh"})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    client.total_return_history(
        securities=["AAPL US Equity"],
        field="TOT_RETURN_INDEX_GROSS_DVDS",
        start_date="2026-01-01",
        end_date="2026-01-31",
    )

    assert session.calls[0]["json"]["fields"] == ["TOT_RETURN_INDEX_GROSS_DVDS"]
    assert session.calls[0]["json"]["adjustment"] == "raw"


def test_client_unwraps_dotnet_response_envelope():
    session = DummySession(
        {
            "ok": True,
            "endpoint": "bdp",
            "data": {"operation": "bdp", "results": [{"security": "AAPL US Equity"}]},
        }
    )
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    payload = client.bdp(securities=["AAPL US Equity"], fields=["PX_LAST"])

    assert payload == {"operation": "bdp", "results": [{"security": "AAPL US Equity"}]}


def test_client_raises_dotnet_error_envelope():
    session = DummySession({"ok": False, "error": "Unauthorized"})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    with pytest.raises(BloombergApiError, match="Unauthorized") as exc_info:
        client.bdp(securities=["AAPL US Equity"], fields=["PX_LAST"])

    assert exc_info.value.path == "/api/v1/bdp"
    assert exc_info.value.payload == {"ok": False, "error": "Unauthorized"}


def test_client_raises_legacy_compatible_structured_error_envelope():
    session = DummySession(
        {
            "ok": False,
            "schema_version": "bbg2pc.response.v1",
            "data": None,
            "error": "Internal server error.",
            "error_info": {
                "message": "Internal server error.",
                "code": "INTERNAL_ERROR",
                "http_status": 500,
                "origin": "python_http",
                "retryable": False,
            },
        }
    )
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    with pytest.raises(BloombergApiError, match="Internal server error") as exc_info:
        client.bdp(securities=["AAPL US Equity"], fields=["PX_LAST"])

    assert exc_info.value.message == "Internal server error."
    assert exc_info.value.status_code == 500
    assert exc_info.value.payload["error_info"]["code"] == "INTERNAL_ERROR"


def test_client_reads_future_error_object_message():
    session = DummySession(
        {
            "ok": False,
            "error": {
                "message": "Unauthorized",
                "code": "UNAUTHORIZED",
                "http_status": 401,
            },
        }
    )
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    with pytest.raises(BloombergApiError, match="Unauthorized") as exc_info:
        client.bdp(securities=["AAPL US Equity"], fields=["PX_LAST"])

    assert exc_info.value.message == "Unauthorized"
    assert exc_info.value.status_code == 401


def test_client_preserves_http_error_payload_from_urlopen():
    body = json.dumps({"ok": False, "status": 401, "error": "Invalid API token."}).encode("utf-8")

    def opener(_req, timeout):
        assert timeout == 30
        raise HTTPError(
            url="http://127.0.0.1:8787/api/v1/bdp",
            code=401,
            msg="Unauthorized",
            hdrs={},
            fp=BytesIO(body),
        )

    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", opener=opener)

    with pytest.raises(BloombergApiError, match="Invalid API token") as exc_info:
        client.bdp(securities=["AAPL US Equity"], fields=["PX_LAST"])

    assert exc_info.value.status_code == 401
    assert exc_info.value.method == "POST"
    assert exc_info.value.path == "/api/v1/bdp"
    assert exc_info.value.payload == {"ok": False, "status": 401, "error": "Invalid API token."}
    assert exc_info.value.as_dict()["status_code"] == 401


def test_client_http_error_message_comes_from_error_info():
    body = json.dumps(
        {
            "ok": False,
            "schema_version": "bbg2pc.response.v1",
            "error": "Internal server error.",
            "error_info": {
                "message": "Internal server error.",
                "code": "INTERNAL_ERROR",
                "http_status": 500,
            },
        }
    ).encode("utf-8")

    def opener(_req, timeout):
        raise HTTPError(
            url="http://127.0.0.1:8787/api/v1/bdp",
            code=500,
            msg="Internal Server Error",
            hdrs={},
            fp=BytesIO(body),
        )

    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", opener=opener)

    with pytest.raises(BloombergApiError, match="Internal server error") as exc_info:
        client.bdp(securities=["AAPL US Equity"], fields=["PX_LAST"])

    assert exc_info.value.status_code == 500
    assert exc_info.value.payload["error_info"]["code"] == "INTERNAL_ERROR"


def test_client_intraday_bars_payload():
    session = DummySession({"operation": "intraday_bar"})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)
    payload = client.intraday_bars(
        security="AAPL US Equity",
        event_type="TRADE",
        interval=15,
        start_datetime="2026-03-27T09:30:00",
        end_datetime="2026-03-27T16:00:00",
        gap_fill_initial_bar=True,
        timeout_seconds=180,
    )
    assert payload["operation"] == "intraday_bar"
    assert session.calls[0]["url"] == "http://127.0.0.1:8787/api/v1/intraday-bars"
    assert session.calls[0]["json"]["security"] == "AAPL US Equity"
    assert session.calls[0]["json"]["event_type"] == "TRADE"
    assert session.calls[0]["json"]["interval"] == 15
    assert session.calls[0]["json"]["gap_fill_initial_bar"] is True
    assert session.calls[0]["timeout"] == 180


def test_client_intraday_ticks_timeout_reaches_payload_and_request_timeout():
    session = DummySession({"operation": "intraday_tick"})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    payload = client.intraday_ticks(
        security="AAPL US Equity",
        event_types=["TRADE"],
        start_datetime="2026-03-27T09:30:00",
        end_datetime="2026-03-27T16:00:00",
        timeout_seconds=240,
        include_condition_codes=True,
    )

    assert payload["operation"] == "intraday_tick"
    assert session.calls[0]["url"] == "http://127.0.0.1:8787/api/v1/intraday-ticks"
    assert session.calls[0]["json"]["security"] == "AAPL US Equity"
    assert session.calls[0]["json"]["event_types"] == ["TRADE"]
    assert session.calls[0]["json"]["timeout_seconds"] == 240
    assert session.calls[0]["json"]["include_condition_codes"] is True
    assert session.calls[0]["timeout"] == 240


def test_client_specialized_wrappers_use_expected_routes():
    session = DummySession({"ok": True})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    client.index_members(securities=["SPX Index"])
    client.etf_holdings(securities=["SPY US Equity"])
    client.chain(securities=["ES1 Index"], field="FUT_CHAIN")
    client.bond_analytics(securities=["US91282CKV27 Govt"])

    assert session.calls[0]["url"] == "http://127.0.0.1:8787/api/v1/index-members"
    assert session.calls[0]["json"]["field"] == "INDX_MEMBERS"
    assert session.calls[1]["url"] == "http://127.0.0.1:8787/api/v1/etf-holdings"
    assert session.calls[1]["json"]["field"] == "ETF_UNDL_HOLDINGS"
    assert session.calls[2]["url"] == "http://127.0.0.1:8787/api/v1/chain"
    assert session.calls[2]["json"]["field"] == "FUT_CHAIN"
    assert session.calls[3]["url"] == "http://127.0.0.1:8787/api/v1/bond-analytics"
    assert "fields" not in session.calls[3]["json"]


def test_client_specialized_wrappers():
    session = DummySession({"ok": True})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    client.index_members(securities=["SPX Index"])
    client.etf_holdings(securities=["SPY US Equity"])
    client.chain(securities=["ES1 Index"], field="FUT_CHAIN")
    client.bond_analytics(securities=["US91282CKV27 Govt"], fields=["YLD_YTM_MID"])

    assert session.calls[0]["json"]["field"] == "INDX_MEMBERS"
    assert session.calls[1]["json"]["field"] == "ETF_UNDL_HOLDINGS"
    assert session.calls[2]["json"]["field"] == "FUT_CHAIN"
    assert session.calls[3]["json"]["fields"] == ["YLD_YTM_MID"]


def test_client_generic_request_uses_stable_blp_endpoint():
    session = DummySession({"operation": "request"})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    payload = client.request(
        service="//blp/refdata",
        request_type="ReferenceDataRequest",
        payload={"securities": ["AAPL US Equity"], "fields": ["PX_LAST"]},
    )

    assert payload["operation"] == "request"
    assert session.calls[0]["method"] == "POST"
    assert session.calls[0]["url"] == "http://127.0.0.1:8787/api/v1/blp/request"
    assert session.calls[0]["json"]["service"] == "//blp/refdata"
    assert session.calls[0]["json"]["payload"]["fields"] == ["PX_LAST"]


def test_client_validate_request_uses_blp_validate_endpoint():
    session = DummySession({"operation": "validate", "valid": True})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    payload = client.validate_request(
        service="//blp/refdata",
        request_type="ReferenceDataRequest",
        payload={"securities": ["AAPL US Equity"], "fields": ["PX_LAST"]},
    )

    assert payload["operation"] == "validate"
    assert session.calls[0]["method"] == "POST"
    assert session.calls[0]["url"] == "http://127.0.0.1:8787/api/v1/blp/validate"
    assert session.calls[0]["json"]["service"] == "//blp/refdata"
    assert session.calls[0]["json"]["payload"]["securities"] == ["AAPL US Equity"]


def test_client_capabilities_uses_get_or_post_endpoint():
    session = DummySession({"operation": "capabilities", "services": []})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    get_payload = client.capabilities()
    post_payload = client.capabilities(service="//blp/refdata", services=["//blp/apiflds"], timeout_seconds=45)

    assert get_payload["operation"] == "capabilities"
    assert post_payload["operation"] == "capabilities"
    assert session.calls[0]["method"] == "GET"
    assert session.calls[0]["url"] == "http://127.0.0.1:8787/api/v1/blp/capabilities"
    assert session.calls[1]["method"] == "POST"
    assert session.calls[1]["url"] == "http://127.0.0.1:8787/api/v1/blp/capabilities"
    assert session.calls[1]["json"]["service"] == "//blp/refdata"
    assert session.calls[1]["json"]["services"] == ["//blp/apiflds"]
    assert session.calls[1]["json"]["timeout_seconds"] == 45


def test_client_request_template_uses_blp_template_endpoint():
    session = DummySession({"operation": "template", "payload": {"securities": ["<security>"]}})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    payload = client.request_template(
        service="//blp/refdata",
        request_type="ReferenceDataRequest",
        include_optional=True,
        timeout_seconds=45,
    )

    assert payload["operation"] == "template"
    assert session.calls[0]["method"] == "POST"
    assert session.calls[0]["url"] == "http://127.0.0.1:8787/api/v1/blp/template"
    assert session.calls[0]["json"]["service"] == "//blp/refdata"
    assert session.calls[0]["json"]["request_type"] == "ReferenceDataRequest"
    assert session.calls[0]["json"]["include_optional"] is True
    assert session.calls[0]["json"]["timeout_seconds"] == 45


def test_client_discovery_wrappers_reuse_generic_request_endpoint():
    session = DummySession({"operation": "request"})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    client.field_search("PX LAST", timeout_seconds=10)
    client.field_info(["PX_LAST"], timeout_seconds=11)
    client.instrument_lookup("AAPL", yellow_key_filter="Equity", max_results=5, timeout_seconds=12)

    assert session.calls[0]["json"]["service"] == "//blp/apiflds"
    assert session.calls[0]["json"]["request_type"] == "FieldSearchRequest"
    assert session.calls[0]["json"]["payload"] == {"searchSpec": "PX LAST"}
    assert session.calls[1]["json"]["request_type"] == "FieldInfoRequest"
    assert session.calls[1]["json"]["payload"] == {"id": ["PX_LAST"]}
    assert session.calls[2]["json"]["service"] == "//blp/instruments"
    assert session.calls[2]["json"]["request_type"] == "instrumentListRequest"
    assert session.calls[2]["json"]["payload"] == {"query": "AAPL", "yellowKeyFilter": "Equity", "maxResults": 5}


def test_raw_client_discovery_wrappers_reject_guard_only_arguments():
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=DummySession({"operation": "request"}))

    with pytest.raises(TypeError):
        client.field_search("PX LAST", update=True)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        client.field_info(["PX_LAST"], budget_confirm="abc")  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        client.instrument_lookup("AAPL", update=True)  # type: ignore[call-arg]


def test_cli_total_return_payload_check_supports_results_and_messages():
    assert _payload_has_non_null_field(
        {"results": [{"rows": [{"date": "2026-01-01", "TOT_RETURN_INDEX_GROSS_DVDS": 1.0}]}]},
        "TOT_RETURN_INDEX_GROSS_DVDS",
    )
    assert _payload_has_non_null_field(
        {
            "messages": [
                {
                    "payload": {
                        "securityData": {
                            "fieldData": [{"date": "2026-01-01", "TOT_RETURN_INDEX_GROSS_DVDS": 1.0}]
                        }
                    }
                }
            ]
        },
        "TOT_RETURN_INDEX_GROSS_DVDS",
    )
    assert not _payload_has_non_null_field(
        {"results": [{"rows": [{"date": "2026-01-01", "TOT_RETURN_INDEX_GROSS_DVDS": None}]}]},
        "TOT_RETURN_INDEX_GROSS_DVDS",
    )


def test_client_schema_request_uses_blp_schema_endpoint():
    session = DummySession({"operation": "schema"})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    payload = client.schema("//blp/refdata", request_type="ReferenceDataRequest")

    assert payload["operation"] == "schema"
    assert session.calls[0]["method"] == "POST"
    assert session.calls[0]["url"] == "http://127.0.0.1:8787/api/v1/blp/schema"
    assert session.calls[0]["json"]["service"] == "//blp/refdata"
    assert session.calls[0]["json"]["request_type"] == "ReferenceDataRequest"


def test_client_services_request_uses_blp_services_endpoint():
    session = DummySession({"knownServices": []})
    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", session=session)

    payload = client.services()

    assert payload["knownServices"] == []
    assert session.calls[0]["method"] == "GET"
    assert session.calls[0]["url"] == "http://127.0.0.1:8787/api/v1/blp/services"


def test_client_stream_mktdata_parses_sse_and_uses_timeout():
    response = DummyStreamResponse(
        [
            b": heartbeat\n",
            b"\n",
            b"event: data\n",
            b'data: {"security": "AAPL US Equity", "PX_LAST": 1.23}\n',
            b"\n",
            b"data: plain-text-event\n",
            b"\n",
        ]
    )
    calls = []

    def opener(req, timeout):
        calls.append((req, timeout))
        return response

    client = BloombergHttpClient(
        "http://127.0.0.1:8787",
        "secret",
        timeout_seconds=99,
        opener=opener,
    )

    events = list(
        client.stream_mktdata(
            securities=["AAPL US Equity"],
            fields=["PX_LAST"],
            max_events=3,
            timeout_seconds=7,
        )
    )

    req, timeout = calls[0]
    body = json.loads(req.data.decode("utf-8"))
    assert req.full_url == "http://127.0.0.1:8787/api/v1/mktdata/stream"
    assert req.get_header("Authorization") == "Bearer secret"
    assert body["securities"] == ["AAPL US Equity"]
    assert body["fields"] == ["PX_LAST"]
    assert body["max_events"] == 3
    assert body["timeout_seconds"] == 7
    assert timeout == 7
    assert events == [
        {"event": "comment", "data": "heartbeat"},
        {"event": "data", "data": {"security": "AAPL US Equity", "PX_LAST": 1.23}},
        {"event": "message", "data": "plain-text-event"},
    ]
    assert response.closed is True


def test_client_stream_mktdata_flushes_final_event_when_stream_closes_without_blank_line():
    response = DummyStreamResponse(
        [
            b"event: data\n",
            b'data: {"security": "AAPL US Equity", "PX_LAST": 1.23}\n',
        ]
    )

    def opener(req, timeout):
        return response

    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", opener=opener)

    events = list(
        client.stream_mktdata(
            securities=["AAPL US Equity"],
            fields=["PX_LAST"],
            max_events=1,
        )
    )

    assert events == [
        {"event": "data", "data": {"security": "AAPL US Equity", "PX_LAST": 1.23}},
    ]
    assert response.closed is True


def test_client_subscribe_uses_blp_subscribe_route_and_payload():
    response = DummyStreamResponse([])
    calls = []

    def opener(req, timeout):
        calls.append((req, timeout))
        return response

    client = BloombergHttpClient("http://127.0.0.1:8787", "secret", opener=opener)

    events = list(
        client.subscribe(
            securities=["IBM US Equity"],
            fields=["BID", "ASK"],
            service="//blp/test",
            options=["interval=2"],
            max_events=5,
            timeout_seconds=11,
        )
    )

    req, timeout = calls[0]
    body = json.loads(req.data.decode("utf-8"))
    assert req.full_url == "http://127.0.0.1:8787/api/v1/blp/subscribe"
    assert body["service"] == "//blp/test"
    assert body["securities"] == ["IBM US Equity"]
    assert body["fields"] == ["BID", "ASK"]
    assert body["options"] == ["interval=2"]
    assert body["max_events"] == 5
    assert timeout == 11
    assert events == []
    assert response.closed is True


def test_client_from_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("BBG_API_BASE_URL", "http://10.0.0.8:8787")
    monkeypatch.setenv("BBG_API_TOKEN", "abc")
    client = BloombergHttpClient.from_env(session=DummySession())
    assert client.config.base_url == "http://10.0.0.8:8787"
    assert client.config.api_token == "abc"


def test_client_from_env_requires_variables(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("BBG_API_BASE_URL", raising=False)
    monkeypatch.delenv("BBG_API_TOKEN", raising=False)
    client = BloombergHttpClient.from_env()
    assert client.config.base_url == "http://127.0.0.1:18787"
    assert client.config.api_token == ""
