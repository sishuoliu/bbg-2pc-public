from __future__ import annotations

import asyncio
import hashlib
from types import SimpleNamespace
from typing import Any, Mapping
from urllib.error import URLError

import pytest

from bbg2pc import mcp_server
from bbg2pc.history_checks import total_return_response_check
from bbg2pc.mcp_server import McpServer
from bbg2pc.quota_guard import BloombergBudgetExceededError, BudgetDecision
from bbg2pc.result_store import encode_json


class DummyRunner:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True

    def run_tool(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        if name == "explode":
            raise RuntimeError("boom")
        if name == "missing":
            raise KeyError("missing")
        return {"tool": name, "arguments": dict(arguments)}


class RunnerClient:
    def __init__(self, name: str, health_error: Exception | None = None, bdp_error: Exception | None = None) -> None:
        self.name = name
        self.health_error = health_error
        self.bdp_error = bdp_error
        self.health_calls = 0
        self.bdp_calls: list[dict[str, Any]] = []
        self.bds_calls: list[dict[str, Any]] = []
        self.bdh_calls: list[dict[str, Any]] = []
        self.request_calls: list[dict[str, Any]] = []
        self.history_calls: list[dict[str, Any]] = []
        self.intraday_bar_calls: list[dict[str, Any]] = []
        self.intraday_tick_calls: list[dict[str, Any]] = []
        self.index_members_calls: list[dict[str, Any]] = []
        self.etf_holdings_calls: list[dict[str, Any]] = []
        self.chain_calls: list[dict[str, Any]] = []
        self.bond_analytics_calls: list[dict[str, Any]] = []

    def health(self) -> dict[str, Any]:
        self.health_calls += 1
        if self.health_error is not None:
            raise self.health_error
        return {"ok": True}

    def bdp(
        self,
        securities: list[str],
        fields: list[str],
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any]:
        self.bdp_calls.append(
            {
                "securities": list(securities),
                "fields": list(fields),
                "overrides": dict(overrides or {}),
                "timeout_seconds": timeout_seconds,
                "update": update,
                "budget_confirm": budget_confirm,
            }
        )
        if self.bdp_error is not None:
            raise self.bdp_error
        return {"client": self.name, "securities": list(securities), "fields": list(fields)}

    def price_history(
        self,
        securities: list[str],
        start_date: str,
        end_date: str,
        fields: list[str] | None = None,
        periodicity: str = "DAILY",
        adjustment: str | None = None,
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any]:
        self.history_calls.append(
            {
                "tool": "price_history",
                "securities": list(securities),
                "fields": list(fields or ["PX_LAST"]),
                "adjustment": adjustment,
                "start_date": start_date,
                "end_date": end_date,
            }
        )
        return {"operation": "bdh", "results": [], "adjustment": {"policy": adjustment}}

    def bds(
        self,
        securities: list[str],
        field: str,
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any]:
        self.bds_calls.append(
            {
                "securities": list(securities),
                "field": field,
                "overrides": dict(overrides or {}),
                "timeout_seconds": timeout_seconds,
                "update": update,
                "budget_confirm": budget_confirm,
            }
        )
        return {"operation": "bds", "results": []}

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
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any]:
        self.bdh_calls.append(
            {
                "securities": list(securities),
                "fields": list(fields),
                "start_date": start_date,
                "end_date": end_date,
                "periodicity": periodicity,
                "overrides": dict(overrides or {}),
                "adjustment": adjustment,
                "timeout_seconds": timeout_seconds,
                "update": update,
                "budget_confirm": budget_confirm,
            }
        )
        return {"operation": "bdh", "results": []}

    def intraday_bars(
        self,
        security: str,
        start_datetime: str,
        end_datetime: str,
        event_type: str = "TRADE",
        interval: int = 15,
        gap_fill_initial_bar: bool = False,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any]:
        self.intraday_bar_calls.append(
            {
                "security": security,
                "start_datetime": start_datetime,
                "end_datetime": end_datetime,
                "event_type": event_type,
                "interval": interval,
                "gap_fill_initial_bar": gap_fill_initial_bar,
                "timeout_seconds": timeout_seconds,
                "update": update,
                "budget_confirm": budget_confirm,
            }
        )
        return {"operation": "intraday_bars", "client": self.name}

    def intraday_ticks(
        self,
        security: str,
        event_types: list[str],
        start_datetime: str,
        end_datetime: str,
        **flags: Any,
    ) -> dict[str, Any]:
        self.intraday_tick_calls.append(
            {
                "security": security,
                "event_types": list(event_types),
                "start_datetime": start_datetime,
                "end_datetime": end_datetime,
                "flags": dict(flags),
            }
        )
        return {"operation": "intraday_ticks", "client": self.name}

    def total_return_history(
        self,
        securities: list[str],
        start_date: str,
        end_date: str,
        field: str,
        periodicity: str = "DAILY",
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any]:
        self.history_calls.append(
            {
                "tool": "total_return_history",
                "securities": list(securities),
                "field": field,
                "start_date": start_date,
                "end_date": end_date,
            }
        )
        return {"operation": "bdh", "results": [], "adjustment": {"policy": "raw"}}

    def validate_request(
        self,
        service: str,
        request_type: str,
        payload: Mapping[str, Any],
        timeout_seconds: int | None = None,
    ) -> dict[str, Any]:
        return {
            "operation": "validate",
            "service": service,
            "request_type": request_type,
            "payload": dict(payload),
            "timeout_seconds": timeout_seconds,
            "valid": True,
        }

    def request(
        self,
        service: str,
        request_type: str,
        payload: Mapping[str, Any],
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any]:
        self.request_calls.append(
            {
                "service": service,
                "request_type": request_type,
                "payload": dict(payload),
                "timeout_seconds": timeout_seconds,
                "update": update,
                "budget_confirm": budget_confirm,
            }
        )
        return {"operation": "request", "service": service, "request_type": request_type, "messages": []}

    def capabilities(
        self,
        service: str | None = None,
        services: list[str] | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
    ) -> dict[str, Any]:
        return {
            "operation": "capabilities",
            "service": service,
            "services_requested": list(services or []),
            "timeout_seconds": timeout_seconds,
            "update": update,
            "services": [],
        }

    def request_template(
        self,
        service: str,
        request_type: str,
        include_optional: bool = False,
        timeout_seconds: int | None = None,
        update: bool = False,
    ) -> dict[str, Any]:
        return {
            "operation": "template",
            "service": service,
            "request_type": request_type,
            "include_optional": include_optional,
            "timeout_seconds": timeout_seconds,
            "update": update,
            "payload": {"securities": ["<security>"]},
        }

    def index_members(
        self,
        securities: list[str],
        field: str = "INDX_MEMBERS",
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any]:
        self.index_members_calls.append(
            {
                "securities": list(securities),
                "field": field,
                "overrides": dict(overrides or {}),
                "timeout_seconds": timeout_seconds,
                "update": update,
                "budget_confirm": budget_confirm,
            }
        )
        return {"operation": "index_members", "results": []}

    def etf_holdings(
        self,
        securities: list[str],
        field: str = "ETF_UNDL_HOLDINGS",
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any]:
        self.etf_holdings_calls.append(
            {
                "securities": list(securities),
                "field": field,
                "overrides": dict(overrides or {}),
                "timeout_seconds": timeout_seconds,
                "update": update,
                "budget_confirm": budget_confirm,
            }
        )
        return {"operation": "etf_holdings", "results": []}

    def chain(
        self,
        securities: list[str],
        field: str = "CHAIN_TICKERS",
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any]:
        self.chain_calls.append(
            {
                "securities": list(securities),
                "field": field,
                "overrides": dict(overrides or {}),
                "timeout_seconds": timeout_seconds,
                "update": update,
                "budget_confirm": budget_confirm,
            }
        )
        return {"operation": "chain", "results": []}

    def bond_analytics(
        self,
        securities: list[str],
        fields: list[str] | None = None,
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any]:
        self.bond_analytics_calls.append(
            {
                "securities": list(securities),
                "fields": list(fields or []),
                "overrides": dict(overrides or {}),
                "timeout_seconds": timeout_seconds,
                "update": update,
                "budget_confirm": budget_confirm,
            }
        )
        return {"operation": "bond_analytics", "results": []}


def make_runner_with_clients(monkeypatch: Any, clients: list[RunnerClient]) -> tuple[mcp_server.BloombergToolRunner, list[RunnerClient]]:
    created: list[RunnerClient] = []

    def fake_client(**_kwargs: Any) -> RunnerClient:
        if len(created) >= len(clients):
            raise AssertionError("No more fake clients configured.")
        client = clients[len(created)]
        created.append(client)
        return client

    monkeypatch.setattr(
        mcp_server,
        "default_client_args",
        lambda: SimpleNamespace(base_url="http://127.0.0.1:18787", api_token="secret", timeout=30),
    )
    monkeypatch.setattr(mcp_server, "resolve_tunnel_config", lambda _args: None)
    monkeypatch.setattr(mcp_server, "BloombergHttpClient", fake_client)
    monkeypatch.setenv("BBG_CACHE", "0")
    monkeypatch.setenv("BBG_USAGE_GUARD", "0")
    return mcp_server.BloombergToolRunner(), created


def test_mcp_initialize_negotiates_requested_protocol():
    server = McpServer(runner=DummyRunner())  # type: ignore[arg-type]

    response = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        }
    )

    assert response["result"]["protocolVersion"] == "2025-06-18"
    assert "tools" in response["result"]["capabilities"]
    assert response["result"]["serverInfo"]["name"] == "bbg-2pc"


def test_mcp_tools_list_includes_bloomberg_tools():
    server = McpServer(runner=DummyRunner())  # type: ignore[arg-type]

    response = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

    names = {tool["name"] for tool in response["result"]["tools"]}
    assert "bbg_health" in names
    assert "bbg_tool_catalog" in names
    assert "bbg_coverage" in names
    assert "bbg_bdp" in names
    assert "bbg_price_history" in names
    assert "bbg_corporate_action_audit" in names
    assert "bbg_total_return_history" in names
    assert "bbg_capabilities" in names
    assert "bbg_cache_preflight" in names
    assert "bbg_field_search" in names
    assert "bbg_instrument_lookup" in names
    assert "bbg_usage_summary" in names
    assert "bbg_runtime_capabilities" in names
    assert "bbg_request_template" in names
    assert "bbg_request_validate" in names
    assert "bbg_result_get" in names
    assert "bbg_watch" in names
    assert "bbg_bdib" in names
    assert "bbg_bdtick" in names
    assert "bbg_dividend" in names
    assert "bbg_turnover" in names
    assert "bbg_beqs" in names
    assert "bbg_earning" in names
    assert "bbg_bsrch" in names
    assert "bbg_security_master" in names
    assert "bbg_market_snapshot" in names
    assert "bbg_fx_snapshot" in names
    assert "bbg_fx_history" in names
    assert "bbg_index_constituents" in names
    assert "bbg_futures_chain" in names
    assert "bbg_futures_contracts" in names
    assert "bbg_option_chain" in names
    assert "bbg_option_contract_snapshot" in names
    assert "bbg_portfolio_data" in names
    assert "bbg_news_search" in names
    assert "bbg_bond_terms" in names
    assert "bbg_bond_cashflows" in names
    bdp_tool = next(tool for tool in response["result"]["tools"] if tool["name"] == "bbg_bdp")
    assert bdp_tool["inputSchema"]["type"] == "object"
    assert "anyOf" not in bdp_tool["inputSchema"]
    assert bdp_tool["inputSchema"]["required"] == ["securities", "fields"]
    assert "security" not in bdp_tool["inputSchema"]["properties"]
    assert "description" in bdp_tool["inputSchema"]["properties"]["securities"]
    assert "response_format" in bdp_tool["inputSchema"]["properties"]
    assert "output_format" in bdp_tool["inputSchema"]["properties"]


def test_mcp_tool_catalog_can_return_registry_and_single_tool_lookup():
    registry = mcp_server.tool_tool_catalog(None, {})  # type: ignore[arg-type]
    lookup = mcp_server.tool_tool_catalog(None, {"tool_name": "bbg_bql"})  # type: ignore[arg-type]
    filtered = mcp_server.tool_tool_catalog(None, {"status": "disabled"})  # type: ignore[arg-type]
    gated = mcp_server.tool_tool_catalog(None, {"gated_only": True})  # type: ignore[arg-type]
    refdata = mcp_server.tool_tool_catalog(None, {"bloomberg_service": "//blp/refdata"})  # type: ignore[arg-type]

    assert registry["schema_version"] == "bbg2pc.capability_registry.v1"
    assert registry["summary"]["status_counts"]["enabled"] >= 1
    assert lookup["found"] is True
    assert lookup["record"]["tool_name"] == "bbg_bql"
    assert lookup["record"]["status"] == "disabled"
    assert filtered["summary"]["filtered"] is True
    assert filtered["summary"]["status_counts"]["disabled"] >= 1
    assert all(record["status"] == "disabled" for record in filtered["records"])
    assert gated["summary"]["filtered"] is True
    assert {record["tool_name"] for record in gated["records"]} >= {"bbg_bql", "bbg_bqr", "bbg_bta"}
    assert all(record.get("required_gates") for record in gated["records"])
    assert refdata["summary"]["filtered"] is True
    assert all(record["bloomberg_service"] == "//blp/refdata" for record in refdata["records"])


def test_mcp_tool_schemas_do_not_use_top_level_combinators():
    blocked = {"anyOf", "oneOf", "allOf", "enum", "not"}

    for tool in mcp_server.TOOLS:
        schema = tool["inputSchema"]
        assert schema["type"] == "object"
        assert blocked.isdisjoint(schema)


def test_mcp_request_validate_schema_is_exposed_before_generic_request():
    names = [tool["name"] for tool in mcp_server.TOOLS]
    template_index = names.index("bbg_request_template")
    validate_index = names.index("bbg_request_validate")
    request_index = names.index("bbg_request")
    tool = mcp_server.TOOLS[validate_index]

    assert template_index < validate_index
    assert validate_index < request_index
    assert tool["inputSchema"]["required"] == ["service", "request_type"]
    assert "payload" in tool["inputSchema"]["properties"]
    assert "update" not in tool["inputSchema"]["properties"]


def test_mcp_capabilities_schema_is_exposed_before_schema():
    names = [tool["name"] for tool in mcp_server.TOOLS]
    assert names.index("bbg_capabilities") < names.index("bbg_schema")
    tool = next(tool for tool in mcp_server.TOOLS if tool["name"] == "bbg_capabilities")
    properties = tool["inputSchema"]["properties"]

    assert "service" in properties
    assert "services" in properties
    assert "update" in properties


def test_mcp_intraday_ticks_exposes_tick_flags():
    tool = next(tool for tool in mcp_server.TOOLS if tool["name"] == "bbg_intraday_ticks")
    properties = tool["inputSchema"]["properties"]

    assert "include_condition_codes" in properties
    assert "include_exchange_codes" in properties
    assert "include_bic_mic_codes" in properties


def test_mcp_intraday_alias_schemas_match_canonical_tools():
    by_name = {tool["name"]: tool for tool in mcp_server.TOOLS}

    assert by_name["bbg_bdib"]["inputSchema"] == by_name["bbg_intraday_bars"]["inputSchema"]
    assert by_name["bbg_bdtick"]["inputSchema"] == by_name["bbg_intraday_ticks"]["inputSchema"]
    assert "xbbg" in by_name["bbg_bdib"]["description"].lower()
    assert "xbbg" in by_name["bbg_bdtick"]["description"].lower()


def test_mcp_p1_wrapper_schemas_are_conservative():
    by_name = {tool["name"]: tool for tool in mcp_server.TOOLS}

    assert by_name["bbg_security_master"]["inputSchema"]["required"] == ["securities"]
    assert by_name["bbg_market_snapshot"]["inputSchema"]["required"] == ["securities"]
    assert by_name["bbg_fx_snapshot"]["inputSchema"]["required"] == ["securities"]
    assert by_name["bbg_fx_history"]["inputSchema"]["required"] == ["securities", "start_date", "end_date"]
    assert by_name["bbg_index_constituents"]["inputSchema"]["required"] == ["securities"]
    assert by_name["bbg_futures_chain"]["inputSchema"]["required"] == ["securities"]
    assert by_name["bbg_futures_contracts"]["inputSchema"]["required"] == ["securities"]
    assert by_name["bbg_option_chain"]["inputSchema"]["required"] == ["securities", "field"]
    assert by_name["bbg_option_contract_snapshot"]["inputSchema"]["required"] == ["securities"]
    assert by_name["bbg_portfolio_data"]["inputSchema"]["required"] == ["service", "request_type", "payload"]
    assert by_name["bbg_news_search"]["inputSchema"]["required"] == ["service", "request_type", "payload"]
    assert by_name["bbg_bond_terms"]["inputSchema"]["required"] == ["securities"]
    assert by_name["bbg_bond_cashflows"]["inputSchema"]["required"] == ["securities", "field"]
    assert "query" not in by_name["bbg_news_search"]["inputSchema"]["properties"]
    assert "max_results" not in by_name["bbg_news_search"]["inputSchema"]["properties"]


def test_mcp_bdh_exposes_adjustment_policy():
    tool = next(tool for tool in mcp_server.TOOLS if tool["name"] == "bbg_bdh")
    properties = tool["inputSchema"]["properties"]

    assert "adjustment" in properties
    assert "corporate-action adjustment" in properties["adjustment"]["description"]


def test_mcp_bdh_adjustment_guard_identifies_long_price_history():
    assert mcp_server._bdh_needs_explicit_adjustment(["PX_LAST"], "2026-01-01", "2026-03-01") is True
    assert mcp_server._bdh_needs_explicit_adjustment(["PX_LAST"], "2026-01-01", "2026-01-15") is False
    assert mcp_server._bdh_needs_explicit_adjustment(["VOLUME"], "2026-01-01", "2026-03-01") is False


def test_mcp_bdh_attaches_data_semantics_for_adjusted_price_history():
    client = RunnerClient("primary")

    payload = mcp_server.tool_bdh(
        client,  # type: ignore[arg-type]
        {
            "securities": ["AAPL US Equity"],
            "fields": ["PX_LAST"],
            "start_date": "2026-01-01",
            "end_date": "2026-01-31",
            "periodicity": "DAILY",
            "adjustment": "split_and_dividend",
            "currency": "USD",
            "calendar": "XNYS",
            "exchange_timezone": "America/New_York",
        },
    )

    semantics = payload["data_semantics"]
    assert semantics["semantic_type"] == "historical_data"
    assert semantics["adjustment"]["policy"] == "split_and_dividend"
    assert semantics["return_policy"] == "historical_data"
    assert semantics["date_range"] == {"start_date": "2026-01-01", "end_date": "2026-01-31"}
    assert semantics["periodicity"] == "DAILY"
    assert semantics["currency"] == "USD"
    assert semantics["time"]["calendar"] == "XNYS"
    assert semantics["asset"]["asset_class"] == "equity"
    assert any("total return" in caveat.lower() for caveat in semantics["caveats"])


def test_mcp_intraday_schemas_expose_timezone_session_metadata():
    for tool_name in ("bbg_intraday_bars", "bbg_bdib", "bbg_intraday_ticks", "bbg_bdtick"):
        tool = next(tool for tool in mcp_server.TOOLS if tool["name"] == tool_name)
        properties = tool["inputSchema"]["properties"]

        assert "timezone" in properties
        assert "user_timezone" in properties
        assert "display_timezone" in properties
        assert "session_date" in properties
        assert "calendar" in properties
        assert "exchange_timezone" in properties
        assert "asset_class" in properties


def test_mcp_history_helper_schemas_are_exposed():
    price_tool = next(tool for tool in mcp_server.TOOLS if tool["name"] == "bbg_price_history")
    total_return_tool = next(tool for tool in mcp_server.TOOLS if tool["name"] == "bbg_total_return_history")
    dividend_tool = next(tool for tool in mcp_server.TOOLS if tool["name"] == "bbg_dividend")
    turnover_tool = next(tool for tool in mcp_server.TOOLS if tool["name"] == "bbg_turnover")

    assert "adjustment" in price_tool["inputSchema"]["properties"]
    assert "return_type" in total_return_tool["inputSchema"]["properties"]
    assert "allow_unverified_field" in total_return_tool["inputSchema"]["properties"]
    assert "typ" in dividend_tool["inputSchema"]["properties"]
    assert "field" in dividend_tool["inputSchema"]["properties"]
    assert "fields" in turnover_tool["inputSchema"]["properties"]
    assert "field" in turnover_tool["inputSchema"]["properties"]


def test_mcp_reference_schemas_expose_semantic_hints():
    for tool_name in (
        "bbg_bdp",
        "bbg_bds",
        "bbg_index_members",
        "bbg_etf_holdings",
        "bbg_chain",
        "bbg_bond_analytics",
        "bbg_beqs",
        "bbg_earning",
        "bbg_bsrch",
        "bbg_security_master",
        "bbg_market_snapshot",
        "bbg_fx_snapshot",
        "bbg_index_constituents",
        "bbg_futures_chain",
        "bbg_futures_contracts",
        "bbg_option_chain",
        "bbg_option_contract_snapshot",
        "bbg_bond_terms",
        "bbg_bond_cashflows",
    ):
        tool = next(tool for tool in mcp_server.TOOLS if tool["name"] == tool_name)
        properties = tool["inputSchema"]["properties"]

        if tool_name != "bbg_beqs":
            assert "overrides" in properties
        assert "asset_class" in properties
        assert "currency" in properties
        assert "user_timezone" in properties
        assert "calendar" in properties
        assert "exchange_timezone" in properties


def test_mcp_bdp_attaches_reference_data_semantics():
    client = RunnerClient("primary")

    payload = mcp_server.tool_bdp(
        client,  # type: ignore[arg-type]
        {
            "securities": ["AAPL US Equity"],
            "fields": ["PX_LAST", "CRNCY"],
            "overrides": {"CURRENCY": "USD"},
            "asset_class": "equity",
            "calendar": "XNYS",
            "timeout_seconds": 20,
            "update": True,
            "budget_confirm": "ok",
        },
    )

    assert client.bdp_calls == [
        {
            "securities": ["AAPL US Equity"],
            "fields": ["PX_LAST", "CRNCY"],
            "overrides": {"CURRENCY": "USD"},
            "timeout_seconds": 20,
            "update": True,
            "budget_confirm": "ok",
        }
    ]
    semantics = payload["data_semantics"]
    assert semantics["semantic_type"] == "reference_data"
    assert semantics["underlying_operation"] == "bdp"
    assert semantics["data_shape"] == "scalar_fields"
    assert semantics["currency"] == "USD"
    assert semantics["asset"]["asset_class"] == "equity"
    assert semantics["normalization"]["applied"] is False
    assert semantics["raw_timestamps_mutated"] is False


def test_mcp_bds_attaches_bulk_data_semantics():
    client = RunnerClient("primary")

    payload = mcp_server.tool_bds(
        client,  # type: ignore[arg-type]
        {
            "securities": ["SPX Index"],
            "field": "INDX_MEMBERS",
            "asset_class": "index",
            "overrides": {"END_DATE_OVERRIDE": "20260428"},
        },
    )

    assert client.bds_calls[0]["field"] == "INDX_MEMBERS"
    assert client.bds_calls[0]["overrides"] == {"END_DATE_OVERRIDE": "20260428"}
    semantics = payload["data_semantics"]
    assert semantics["semantic_type"] == "bulk_data"
    assert semantics["underlying_operation"] == "bds"
    assert semantics["data_shape"] == "bulk_table"
    assert semantics["source_fields"] == ["INDX_MEMBERS"]
    assert semantics["asset"]["asset_class"] == "index"


def test_mcp_members_holdings_chain_and_bond_tools_attach_data_semantics():
    client = RunnerClient("primary")

    index_payload = mcp_server.tool_index_members(
        client,  # type: ignore[arg-type]
        {
            "securities": ["SPX Index"],
            "overrides": {"END_DATE_OVERRIDE": "20260428"},
            "asset_class": "index",
        },
    )
    etf_payload = mcp_server.tool_etf_holdings(
        client,  # type: ignore[arg-type]
        {
            "securities": ["SPY US Equity"],
            "asset_class": "etf",
            "currency": "USD",
        },
    )
    chain_payload = mcp_server.tool_chain(
        client,  # type: ignore[arg-type]
        {
            "securities": ["ES1 Index"],
            "field": "FUT_CHAIN",
            "asset_class": "futures",
        },
    )
    bond_payload = mcp_server.tool_bond_analytics(
        client,  # type: ignore[arg-type]
        {
            "securities": ["US91282CKV27 Govt"],
            "overrides": {"SETTLE_DT": "20260428"},
            "asset_class": "bond",
        },
    )

    assert client.index_members_calls[0]["overrides"] == {"END_DATE_OVERRIDE": "20260428"}
    assert index_payload["data_semantics"]["semantic_type"] == "index_members"
    assert index_payload["data_semantics"]["data_shape"] == "bulk_membership"
    assert etf_payload["data_semantics"]["semantic_type"] == "etf_holdings"
    assert etf_payload["data_semantics"]["currency"] == "USD"
    assert any("disclosure" in caveat.lower() for caveat in etf_payload["data_semantics"]["caveats"])
    assert chain_payload["data_semantics"]["semantic_type"] == "security_chain"
    assert any("roll rules" in caveat.lower() for caveat in chain_payload["data_semantics"]["caveats"])
    assert client.bond_analytics_calls[0]["fields"] == []
    assert client.bond_analytics_calls[0]["overrides"] == {"SETTLE_DT": "20260428"}
    assert bond_payload["data_semantics"]["semantic_type"] == "bond_analytics"
    assert "YLD_YTM_MID" in bond_payload["data_semantics"]["fields"]
    assert any("clean/dirty" in caveat.lower() for caveat in bond_payload["data_semantics"]["caveats"])


def test_mcp_schema_backed_convenience_tools_are_exposed():
    beqs_tool = next(tool for tool in mcp_server.TOOLS if tool["name"] == "bbg_beqs")
    earning_tool = next(tool for tool in mcp_server.TOOLS if tool["name"] == "bbg_earning")
    bsrch_tool = next(tool for tool in mcp_server.TOOLS if tool["name"] == "bbg_bsrch")

    assert "screen" in beqs_tool["inputSchema"]["properties"]
    assert "payload" in beqs_tool["inputSchema"]["properties"]
    assert "typ" in earning_tool["inputSchema"]["properties"]
    assert "ticker" in earning_tool["inputSchema"]["properties"]
    assert "domain" in bsrch_tool["inputSchema"]["properties"]


def test_mcp_beqs_builds_request_payload_and_metadata():
    client = RunnerClient("primary")

    payload = mcp_server.tool_beqs(
        client,  # type: ignore[arg-type]
        {
            "screen": "My Screen",
            "typ": "private",
            "group": "General",
            "asof": "2026-04-28",
            "timeout_seconds": 25,
            "update": True,
            "budget_confirm": "ok",
        },
    )

    assert client.request_calls == [
        {
            "service": "//blp/refdata",
            "request_type": "BeqsRequest",
            "payload": {
                "screenName": "My Screen",
                "screenType": "PRIVATE",
                "Group": "General",
                "asOfDate": "20260428",
            },
            "timeout_seconds": 25,
            "update": True,
            "budget_confirm": "ok",
        }
    ]
    assert payload["convenience_tool"]["semantic_type"] == "equity_screen"
    assert payload["convenience_tool"]["request_type"] == "BeqsRequest"
    assert payload["data_semantics"]["semantic_type"] == "equity_screen"
    assert payload["data_semantics"]["data_shape"] == "screen_results"
    assert payload["data_semantics"]["screen"] == "My Screen"


def test_mcp_beqs_accepts_caller_payload_for_runtime_specific_shapes():
    client = RunnerClient("primary")

    payload = mcp_server.tool_beqs(
        client,  # type: ignore[arg-type]
        {
            "payload": {"screenName": "Runtime Exact", "screenType": "GLOBAL"},
            "service": "//custom/service",
            "request_type": "CustomBeqsRequest",
        },
    )

    assert client.request_calls[0]["service"] == "//custom/service"
    assert client.request_calls[0]["request_type"] == "CustomBeqsRequest"
    assert client.request_calls[0]["payload"] == {"screenName": "Runtime Exact", "screenType": "GLOBAL"}
    assert payload["convenience_tool"]["schema_caveat"]
    assert payload["data_semantics"]["service"] == "//custom/service"


def test_mcp_earning_dispatches_header_and_data_bds_requests():
    client = RunnerClient("primary")

    payload = mcp_server.tool_earning(
        client,  # type: ignore[arg-type]
        {
            "ticker": "AAPL US Equity",
            "by": "Product",
            "typ": "Revenue",
            "ccy": "USD",
            "level": "2",
            "number_of_periods": "4",
            "timeout_seconds": 40,
            "update": True,
            "budget_confirm": "ok",
        },
    )

    assert client.bds_calls[0]["field"] == "PG_Bulk_Header"
    assert client.bds_calls[1]["field"] == "PG_Revenue"
    assert client.bds_calls[0]["securities"] == ["AAPL US Equity"]
    assert client.bds_calls[0]["overrides"] == {
        "Product_Geo_Override": "Product",
        "Eqy_Fund_Crncy": "USD",
        "PG_Hierarchy_Level": "2",
        "Number_Of_Periods": "4",
    }
    assert payload["convenience_tool"]["semantic_type"] == "earnings_breakdown"
    assert payload["convenience_tool"]["postprocessing"]
    assert payload["data_semantics"]["semantic_type"] == "earnings_breakdown"
    assert payload["data_semantics"]["data_shape"] == "paired_bulk_tables"


def test_mcp_bsrch_builds_exrsvc_request_payload():
    client = RunnerClient("primary")

    payload = mcp_server.tool_bsrch(
        client,  # type: ignore[arg-type]
        {
            "domain": "COMDTY:NG",
            "overrides": {"LANGUAGE": "en"},
            "timeout_seconds": 10,
        },
    )

    assert client.request_calls == [
        {
            "service": "//blp/exrsvc",
            "request_type": "ExcelGetGridRequest",
            "payload": {"Domain": "COMDTY:NG", "Overrides": {"LANGUAGE": "en"}},
            "timeout_seconds": 10,
            "update": False,
            "budget_confirm": None,
        }
    ]
    assert payload["convenience_tool"]["semantic_type"] == "bloomberg_search"
    assert payload["data_semantics"]["semantic_type"] == "bloomberg_search"
    assert payload["data_semantics"]["domain"] == "COMDTY:NG"


def test_mcp_security_master_fx_and_chain_wrappers_dispatch_with_metadata():
    client = RunnerClient("primary")

    security_payload = mcp_server.tool_security_master(
        client,  # type: ignore[arg-type]
        {"securities": ["AAPL US Equity"]},
    )
    fx_payload = mcp_server.tool_fx_history(
        client,  # type: ignore[arg-type]
        {"securities": ["EURUSD Curncy"], "start_date": "2026-01-01", "end_date": "2026-01-31", "asset_class": "equity"},
    )
    futures_payload = mcp_server.tool_futures_chain(
        client,  # type: ignore[arg-type]
        {"securities": ["ES1 Index"], "asset_class": "equity"},
    )
    option_payload = mcp_server.tool_option_chain(
        client,  # type: ignore[arg-type]
        {"securities": ["AAPL US Equity"], "field": "CUSTOM_OPTION_CHAIN", "asset_class": "equity"},
    )

    assert client.bdp_calls[0]["fields"] == list(mcp_server.SECURITY_MASTER_DEFAULT_FIELDS)
    assert security_payload["data_semantics"]["semantic_type"] == "security_master"
    assert security_payload["data_semantics"]["data_shape"] == "scalar_identifiers"
    assert client.bdh_calls[0]["securities"] == ["EURUSD Curncy"]
    assert client.bdh_calls[0]["fields"] == ["PX_LAST"]
    assert client.bdh_calls[0]["periodicity"] == "DAILY"
    assert client.bdh_calls[0]["adjustment"] is None
    assert fx_payload["data_semantics"]["semantic_type"] == "fx_history"
    assert fx_payload["data_semantics"]["asset"]["asset_class"] == "fx"
    assert fx_payload["data_semantics"]["adjustment"]["required_for_price_history"] is False
    assert "fixing source" in fx_payload["data_semantics"]["fx_caveat"]
    assert client.chain_calls[0]["field"] == "FUT_CHAIN"
    assert futures_payload["data_semantics"]["semantic_type"] == "futures_chain"
    assert futures_payload["data_semantics"]["asset"]["asset_class"] == "futures"
    assert any("continuous futures" in caveat.lower() for caveat in futures_payload["data_semantics"]["caveats"])
    assert client.chain_calls[1]["field"] == "CUSTOM_OPTION_CHAIN"
    assert option_payload["data_semantics"]["semantic_type"] == "option_chain"
    assert option_payload["data_semantics"]["asset"]["asset_class"] == "option"
    assert any("contract multiplier" in caveat.lower() for caveat in option_payload["data_semantics"]["caveats"])


def test_mcp_futures_contracts_chain_only_and_enrichment_paths_preserve_metadata():
    chain_only_client = RunnerClient("chain-only")

    chain_only_payload = mcp_server.tool_futures_contracts(
        chain_only_client,  # type: ignore[arg-type]
        {"securities": ["ES1 Index"], "field": "FUT_CHAIN", "asset_class": "equity"},
    )

    assert chain_only_client.chain_calls == [
        {
            "securities": ["ES1 Index"],
            "field": "FUT_CHAIN",
            "overrides": {},
            "timeout_seconds": None,
            "update": False,
            "budget_confirm": None,
        }
    ]
    assert chain_only_client.bdp_calls == []
    assert chain_only_payload["contract_metadata"] is None
    assert chain_only_payload["data_semantics"]["semantic_type"] == "futures_contracts"
    assert chain_only_payload["data_semantics"]["asset"]["asset_class"] == "futures"
    assert chain_only_payload["data_semantics"]["contract_enrichment"]["requested"] is False
    assert chain_only_payload["data_semantics"]["contract_enrichment"]["performed"] is False

    requested_without_contracts_client = RunnerClient("requested-without-contracts")

    requested_without_contracts_payload = mcp_server.tool_futures_contracts(
        requested_without_contracts_client,  # type: ignore[arg-type]
        {
            "securities": ["ES1 Index"],
            "include_metadata": True,
            "metadata_fields": ["LAST_TRADEABLE_DT"],
        },
    )

    assert requested_without_contracts_client.bdp_calls == []
    assert requested_without_contracts_payload["contract_metadata"] is None
    assert requested_without_contracts_payload["convenience_tool"]["metadata_fields"] == []
    assert requested_without_contracts_payload["data_semantics"]["fields"] == ["FUT_CHAIN"]
    assert requested_without_contracts_payload["data_semantics"]["source_fields"] == ["FUT_CHAIN"]
    assert requested_without_contracts_payload["data_semantics"]["contract_enrichment"]["requested"] is True
    assert requested_without_contracts_payload["data_semantics"]["contract_enrichment"]["performed"] is False

    enriched_client = RunnerClient("enriched")

    enriched_payload = mcp_server.tool_futures_contracts(
        enriched_client,  # type: ignore[arg-type]
        {
            "securities": ["ES1 Index"],
            "contracts": ["ESM6 Index", "ESU6 Index"],
            "include_metadata": True,
            "metadata_fields": ["LAST_TRADEABLE_DT", "FUT_CONT_SIZE"],
            "overrides": {"CHAIN_DATE": "20260428"},
            "timeout_seconds": 15,
            "update": True,
            "budget_confirm": "ok",
        },
    )

    assert enriched_client.chain_calls[0]["field"] == "FUT_CHAIN"
    assert enriched_client.chain_calls[0]["overrides"] == {"CHAIN_DATE": "20260428"}
    assert enriched_client.bdp_calls == [
        {
            "securities": ["ESM6 Index", "ESU6 Index"],
            "fields": ["LAST_TRADEABLE_DT", "FUT_CONT_SIZE"],
            "overrides": {"CHAIN_DATE": "20260428"},
            "timeout_seconds": 15,
            "update": True,
            "budget_confirm": "ok",
        }
    ]
    assert enriched_payload["contract_metadata"]["client"] == "enriched"
    assert enriched_payload["convenience_tool"]["metadata_enrichment"] == {
        "requested": True,
        "performed": True,
        "requires_explicit_contracts": True,
        "contract_count": 2,
    }
    assert enriched_payload["data_semantics"]["contract_enrichment"] == enriched_payload["convenience_tool"]["metadata_enrichment"]


def test_mcp_p2_snapshot_and_terms_wrappers_dispatch_with_metadata():
    client = RunnerClient("primary")

    market_payload = mcp_server.tool_market_snapshot(
        client,  # type: ignore[arg-type]
        {"securities": ["AAPL US Equity"], "fields": ["PX_LAST", "CRNCY"], "update": True},
    )
    fx_payload = mcp_server.tool_fx_snapshot(
        client,  # type: ignore[arg-type]
        {"securities": ["EURUSD Curncy"]},
    )
    index_payload = mcp_server.tool_index_constituents(
        client,  # type: ignore[arg-type]
        {"securities": ["SPX Index"], "field": "CUSTOM_MEMBERS", "overrides": {"END_DATE_OVERRIDE": "20260428"}},
    )
    option_payload = mcp_server.tool_option_contract_snapshot(
        client,  # type: ignore[arg-type]
        {"securities": ["AAPL US 01/16/27 C200 Equity"]},
    )
    bond_payload = mcp_server.tool_bond_terms(
        client,  # type: ignore[arg-type]
        {"securities": ["IBM 3.3 05/15/26 Corp"], "fields": ["ISSUER", "MATURITY"]},
    )

    assert client.bdp_calls[0]["fields"] == ["PX_LAST", "CRNCY"]
    assert client.bdp_calls[0]["update"] is True
    assert market_payload["convenience_tool"]["semantic_type"] == "market_snapshot"
    assert market_payload["data_semantics"]["semantic_type"] == "market_snapshot"
    assert market_payload["data_semantics"]["data_shape"] == "point_in_time_snapshot"

    assert client.bdp_calls[1]["fields"] == list(mcp_server.FX_SNAPSHOT_DEFAULT_FIELDS)
    assert fx_payload["data_semantics"]["semantic_type"] == "fx_snapshot"
    assert fx_payload["data_semantics"]["asset"]["asset_class"] == "fx"
    assert "convert currencies" in fx_payload["data_semantics"]["fx_caveat"]

    assert client.index_members_calls[0]["field"] == "CUSTOM_MEMBERS"
    assert client.index_members_calls[0]["overrides"] == {"END_DATE_OVERRIDE": "20260428"}
    assert index_payload["convenience_tool"]["semantic_type"] == "index_constituents"
    assert index_payload["data_semantics"]["asset"]["asset_class"] == "index"

    assert client.bdp_calls[2]["fields"] == list(mcp_server.OPTION_CONTRACT_SNAPSHOT_DEFAULT_FIELDS)
    assert option_payload["data_semantics"]["semantic_type"] == "option_contract_snapshot"
    assert option_payload["data_semantics"]["asset"]["asset_class"] == "option"
    assert "contract_multiplier" in option_payload["data_semantics"]["contract_checks"]["caller_must_verify"]

    assert client.bdp_calls[3]["fields"] == ["ISSUER", "MATURITY"]
    assert bond_payload["data_semantics"]["semantic_type"] == "bond_terms"
    assert bond_payload["data_semantics"]["asset"]["asset_class"] == "bond"
    assert "clean_or_dirty_price" in bond_payload["data_semantics"]["convention_checks"]["caller_must_verify"]


def test_mcp_bond_cashflows_requires_field_and_dispatches_bds_with_metadata():
    client = RunnerClient("primary")

    payload = mcp_server.tool_bond_cashflows(
        client,  # type: ignore[arg-type]
        {
            "securities": ["IBM 3.3 05/15/26 Corp"],
            "field": "CUSTOM_CASHFLOW_FIELD",
            "overrides": {"SETTLE_DT": "20260428"},
            "timeout_seconds": 20,
            "update": True,
            "budget_confirm": "ok",
        },
    )

    assert client.bds_calls == [
        {
            "securities": ["IBM 3.3 05/15/26 Corp"],
            "field": "CUSTOM_CASHFLOW_FIELD",
            "overrides": {"SETTLE_DT": "20260428"},
            "timeout_seconds": 20,
            "update": True,
            "budget_confirm": "ok",
        }
    ]
    assert payload["convenience_tool"]["semantic_type"] == "bond_cashflows"
    assert payload["data_semantics"]["semantic_type"] == "bond_cashflows"
    assert payload["data_semantics"]["asset"]["asset_class"] == "bond"
    assert payload["data_semantics"]["source_fields"] == ["CUSTOM_CASHFLOW_FIELD"]
    assert "cashflow_field_definition" in payload["data_semantics"]["cashflow_checks"]["caller_must_verify"]

    with pytest.raises(ValueError, match="field is required"):
        mcp_server.tool_bond_cashflows(
            client,  # type: ignore[arg-type]
            {"securities": ["IBM 3.3 05/15/26 Corp"]},
        )


def test_mcp_option_chain_requires_caller_field():
    client = RunnerClient("primary")

    with pytest.raises(ValueError, match="field is required"):
        mcp_server.tool_option_chain(
            client,  # type: ignore[arg-type]
            {"securities": ["AAPL US Equity"]},
        )


def test_mcp_portfolio_and_news_wrappers_require_explicit_request_shape():
    client = RunnerClient("primary")

    portfolio_payload = mcp_server.tool_portfolio_data(
        client,  # type: ignore[arg-type]
        {
            "service": "//blp/custom-portfolio",
            "request_type": "CustomPortfolioRequest",
            "payload": {"portfolio": "U123", "date": "2026-04-28"},
            "timeout_seconds": 20,
        },
    )
    news_payload = mcp_server.tool_news_search(
        client,  # type: ignore[arg-type]
        {
            "service": "//blp/custom-news",
            "request_type": "CustomNewsRequest",
            "payload": {"query": "AAPL", "maxResults": 10},
            "update": True,
            "budget_confirm": "ok",
        },
    )

    assert client.request_calls == [
        {
            "service": "//blp/custom-portfolio",
            "request_type": "CustomPortfolioRequest",
            "payload": {"portfolio": "U123", "date": "2026-04-28"},
            "timeout_seconds": 20,
            "update": False,
            "budget_confirm": None,
        },
        {
            "service": "//blp/custom-news",
            "request_type": "CustomNewsRequest",
            "payload": {"query": "AAPL", "maxResults": 10},
            "timeout_seconds": None,
            "update": True,
            "budget_confirm": "ok",
        },
    ]
    assert portfolio_payload["convenience_tool"]["semantic_type"] == "portfolio_data"
    assert portfolio_payload["data_semantics"]["semantic_type"] == "portfolio_data"
    assert portfolio_payload["data_semantics"]["service"] == "//blp/custom-portfolio"
    assert news_payload["convenience_tool"]["semantic_type"] == "news_search"
    assert news_payload["data_semantics"]["semantic_type"] == "news_search"
    assert news_payload["data_semantics"]["service"] == "//blp/custom-news"

    with pytest.raises(ValueError, match="payload is required"):
        mcp_server.tool_portfolio_data(
            client,  # type: ignore[arg-type]
            {"service": "//blp/custom-portfolio", "request_type": "CustomPortfolioRequest"},
        )
    with pytest.raises(ValueError, match="service is required"):
        mcp_server.tool_news_search(
            client,  # type: ignore[arg-type]
            {"request_type": "CustomNewsRequest", "payload": {"query": "AAPL"}},
        )


def test_mcp_dividend_default_mapping_adds_date_overrides_and_metadata():
    client = RunnerClient("primary")

    payload = mcp_server.tool_dividend(
        client,  # type: ignore[arg-type]
        {
            "securities": ["AAPL US Equity"],
            "start_date": "2026-01-01",
            "end_date": "2026-04-28",
            "timeout_seconds": 20,
            "update": True,
            "budget_confirm": "ok",
        },
    )

    assert client.bds_calls == [
        {
            "securities": ["AAPL US Equity"],
            "field": "DVD_Hist_All",
            "overrides": {"DVD_Start_Dt": "2026-01-01", "DVD_End_Dt": "2026-04-28"},
            "timeout_seconds": 20,
            "update": True,
            "budget_confirm": "ok",
        }
    ]
    metadata = payload["history_helper"]
    assert metadata["semantic_type"] == "dividend_history"
    assert metadata["underlying_operation"] == "bds"
    assert metadata["field"] == "DVD_Hist_All"
    assert metadata["typ"] == "all"
    assert metadata["date_overrides"] == {"DVD_Start_Dt": "2026-01-01", "DVD_End_Dt": "2026-04-28"}
    semantics = payload["data_semantics"]
    assert semantics["semantic_type"] == "dividend_history"
    assert semantics["return_policy"] == "cash_distribution_history"
    assert semantics["source_fields"] == ["DVD_Hist_All"]
    assert semantics["date_range"] == {"start_date": "2026-01-01", "end_date": "2026-04-28"}
    assert semantics["adjustment"]["required_for_price_history"] is False


def test_mcp_dividend_explicit_field_and_user_override_precedence():
    client = RunnerClient("primary")

    payload = mcp_server.tool_dividend(
        client,  # type: ignore[arg-type]
        {
            "securities": "MSFT US Equity",
            "typ": "split",
            "field": "CUSTOM_DVD_FIELD",
            "start_date": "2026-01-01",
            "end_date": "2026-04-28",
            "overrides": {"DVD_Start_Dt": "2025-12-31", "BEST_FPERIOD_OVERRIDE": "1FY"},
        },
    )

    assert client.bds_calls[0]["field"] == "CUSTOM_DVD_FIELD"
    assert client.bds_calls[0]["overrides"] == {
        "DVD_Start_Dt": "2025-12-31",
        "BEST_FPERIOD_OVERRIDE": "1FY",
        "DVD_End_Dt": "2026-04-28",
    }
    metadata = payload["history_helper"]
    assert metadata["typ"] == "split"
    assert metadata["mapped_field"] == "Eqy_DVD_Hist_Splits"
    assert metadata["field"] == "CUSTOM_DVD_FIELD"
    assert metadata["date_overrides"] == {"DVD_End_Dt": "2026-04-28"}


def test_mcp_turnover_default_field_dispatch_and_metadata():
    client = RunnerClient("primary")

    payload = mcp_server.tool_turnover(
        client,  # type: ignore[arg-type]
        {
            "securities": ["AAPL US Equity"],
            "start_date": "2026-01-01",
            "end_date": "2026-04-28",
            "periodicity": "MONTHLY",
            "timeout_seconds": 15,
            "update": True,
            "budget_confirm": "ok",
        },
    )

    assert client.bdh_calls == [
        {
            "securities": ["AAPL US Equity"],
            "fields": ["Turnover"],
            "start_date": "2026-01-01",
            "end_date": "2026-04-28",
            "periodicity": "MONTHLY",
            "overrides": {},
            "adjustment": None,
            "timeout_seconds": 15,
            "update": True,
            "budget_confirm": "ok",
        }
    ]
    metadata = payload["history_helper"]
    assert metadata["semantic_type"] == "turnover_history"
    assert metadata["underlying_operation"] == "bdh"
    assert metadata["fields"] == ["Turnover"]
    assert "FX/fallback calculation is not applied" in metadata["caveat"]
    semantics = payload["data_semantics"]
    assert semantics["semantic_type"] == "turnover_history"
    assert semantics["return_policy"] == "trading_value_history"
    assert semantics["source_fields"] == ["Turnover"]
    assert semantics["periodicity"] == "MONTHLY"
    assert semantics["adjustment"]["required_for_price_history"] is False


def test_mcp_turnover_explicit_field_and_fields_dispatch():
    client = RunnerClient("primary")

    one_field = mcp_server.tool_turnover(
        client,  # type: ignore[arg-type]
        {
            "securities": ["MSFT US Equity"],
            "field": "TURNOVER_CUSTOM",
            "start_date": "2026-01-01",
            "end_date": "2026-04-28",
            "overrides": {"CURRENCY": "USD"},
        },
    )
    multi_field = mcp_server.tool_turnover(
        client,  # type: ignore[arg-type]
        {
            "securities": ["MSFT US Equity"],
            "fields": ["Turnover", "VOLUME"],
            "start_date": "2026-01-01",
            "end_date": "2026-04-28",
        },
    )

    assert client.bdh_calls[0]["fields"] == ["TURNOVER_CUSTOM"]
    assert client.bdh_calls[0]["overrides"] == {"CURRENCY": "USD"}
    assert one_field["history_helper"]["fields"] == ["TURNOVER_CUSTOM"]
    assert one_field["data_semantics"]["currency"] == "USD"
    assert one_field["data_semantics"]["source_fields"] == ["TURNOVER_CUSTOM"]
    assert client.bdh_calls[1]["fields"] == ["Turnover", "VOLUME"]
    assert multi_field["history_helper"]["fields"] == ["Turnover", "VOLUME"]


def test_mcp_price_history_preserves_history_helper_and_adds_data_semantics():
    client = RunnerClient("primary")

    payload = mcp_server.tool_price_history(
        client,  # type: ignore[arg-type]
        {
            "securities": ["SPY US ETF"],
            "fields": ["PX_LAST"],
            "start_date": "2026-01-01",
            "end_date": "2026-04-28",
            "adjustment": "split",
            "asset_class": "etf",
        },
    )

    assert payload["history_helper"]["semantic_type"] == "price_history"
    assert payload["history_helper"]["adjustment_policy"] == "split"
    semantics = payload["data_semantics"]
    assert semantics["semantic_type"] == "price_history"
    assert semantics["adjustment"]["policy"] == "split"
    assert semantics["is_total_return"] is False
    assert semantics["asset"]["asset_class"] == "etf"
    assert any("nav" in caveat.lower() for caveat in semantics["caveats"])


def test_mcp_corporate_action_audit_data_semantics_lists_compared_policies():
    class AuditClient(RunnerClient):
        def price_history(self, securities, start_date, end_date, fields=None, periodicity="DAILY", adjustment=None, **kwargs):
            values = {"raw": 100.0, "split": 50.0, "split_and_dividend": 49.0}
            return {
                "operation": "bdh",
                "results": [
                    {
                        "security": securities[0],
                        "rows": [{"date": start_date, (fields or ["PX_LAST"])[0]: values[adjustment or "raw"]}],
                        "field_exceptions": [],
                        "security_error": None,
                    }
                ],
                "adjustment": {"policy": adjustment},
            }

    payload = mcp_server.tool_corporate_action_audit(
        AuditClient("audit"),  # type: ignore[arg-type]
        {
            "securities": ["AAPL US Equity"],
            "fields": ["PX_LAST"],
            "start_date": "2026-01-01",
            "end_date": "2026-01-02",
        },
    )

    semantics = payload["data_semantics"]
    assert payload["policies"] == ["raw", "split", "split_and_dividend"]
    assert semantics["semantic_type"] == "corporate_action_audit"
    assert semantics["return_policy"] == "corporate_action_adjustment_audit"
    assert semantics["adjustment"]["policies_compared"] == ["raw", "split", "split_and_dividend"]
    assert semantics["adjustment"]["required_for_price_history"] is True


def test_mcp_total_return_history_data_semantics_marks_total_return():
    class ReturnClient(RunnerClient):
        def total_return_history(self, securities, start_date, end_date, field, **kwargs):
            return {
                "operation": "bdh",
                "results": [
                    {
                        "security": securities[0],
                        "rows": [{"date": start_date, field: 100.0}],
                        "field_exceptions": [],
                        "security_error": None,
                    }
                ],
                "adjustment": {"policy": "raw"},
            }

    payload = mcp_server.tool_total_return_history(
        ReturnClient("returns"),  # type: ignore[arg-type]
        {
            "securities": ["SPX Index"],
            "start_date": "2026-01-01",
            "end_date": "2026-01-02",
            "return_type": "gross",
            "series": "index",
        },
    )

    assert payload["history_helper"]["is_total_return"] is True
    semantics = payload["data_semantics"]
    assert semantics["semantic_type"] == "total_return_history"
    assert semantics["is_total_return"] is True
    assert semantics["return_policy"] == "total_return"
    assert semantics["adjustment"]["required_for_price_history"] is False
    assert semantics["adjustment"]["request_policy"] == "raw"
    assert semantics["field_validation"]["response_check"]["usable"] is True


def test_mcp_total_return_field_selection_uses_verified_candidate_when_field_info_checked():
    field, validation = mcp_server._total_return_field_metadata(
        {"return_type": "net", "series": "daily_return"},
        field_info_verified_fields={"DAY_TO_DAY_TOT_RETURN_NET_DVDS"},
    )

    assert field == "DAY_TO_DAY_TOT_RETURN_NET_DVDS"
    assert validation["status"] == "verified_candidate"
    assert validation["source"] == "field_info"
    assert validation["field_info_checked"] is True


def test_mcp_total_return_field_selection_marks_static_candidate_without_field_info_check():
    field, validation = mcp_server._total_return_field_metadata({"return_type": "net", "series": "daily_return"})

    assert field == "DAY_TO_DAY_TOT_RETURN_NET_DVDS"
    assert validation["status"] == "static_candidate"
    assert validation["source"] == "static_total_return_field_candidates"
    assert validation["field_info_checked"] is False


def test_mcp_total_return_explicit_static_field_is_static_candidate_without_field_info_check():
    field, validation = mcp_server._total_return_field_metadata({"field": "tot_return_index_gross_dvds"})

    assert field == "TOT_RETURN_INDEX_GROSS_DVDS"
    assert validation["status"] == "static_candidate"
    assert validation["source"] == "static_total_return_field_candidates"
    assert validation["field_info_checked"] is False


def test_mcp_total_return_custom_field_requires_opt_in():
    with pytest.raises(ValueError, match="allow_unverified_field"):
        mcp_server._total_return_field_metadata({"field": "CUSTOM_TR_FIELD"})


def test_mcp_total_return_custom_field_allowed_remains_unverified():
    field, validation = mcp_server._total_return_field_metadata(
        {"field": "CUSTOM_TR_FIELD", "allow_unverified_field": True}
    )

    assert field == "CUSTOM_TR_FIELD"
    assert validation["status"] == "caller_supplied_unverified"
    assert validation["source"] == "caller_supplied"
    assert validation["field_info_checked"] is False


def test_mcp_total_return_response_check_flags_empty_and_usable_series():
    payload = {
        "operation": "bdh",
        "results": [
            {
                "security": "AAPL US Equity",
                "rows": [
                    {"date": "2026-01-01", "TOT_RETURN_INDEX_GROSS_DVDS": None},
                    {"date": "2026-01-02", "TOT_RETURN_INDEX_GROSS_DVDS": 100.2},
                ],
                "field_exceptions": [],
                "security_error": None,
            },
            {
                "security": "BAD US Equity",
                "rows": [],
                "field_exceptions": [],
                "security_error": {"message": "Unknown security"},
            },
        ],
    }

    check = total_return_response_check(payload, "TOT_RETURN_INDEX_GROSS_DVDS")

    assert check["usable"] is True
    assert check["security_count"] == 2
    assert check["securities"][0]["status"] == "usable"
    assert check["securities"][0]["non_null_value_count"] == 1
    assert check["securities"][1]["status"] == "security_error"


def test_mcp_total_return_history_fails_closed_when_no_usable_series():
    class EmptyReturnClient(RunnerClient):
        def total_return_history(self, *args, **kwargs):
            return {
                "operation": "bdh",
                "results": [
                    {
                        "security": "AAPL US Equity",
                        "rows": [{"date": "2026-01-01", "TOT_RETURN_INDEX_GROSS_DVDS": None}],
                        "field_exceptions": [],
                        "security_error": None,
                    }
                ],
            }

    with pytest.raises(ValueError, match="no usable non-null data"):
        mcp_server.tool_total_return_history(
            EmptyReturnClient("empty"),  # type: ignore[arg-type]
            {
                "securities": ["AAPL US Equity"],
                "start_date": "2026-01-01",
                "end_date": "2026-01-02",
            },
        )


def test_mcp_request_validate_forwards_payload_to_client():
    client = RunnerClient("primary")

    payload = mcp_server.tool_request_validate(
        client,  # type: ignore[arg-type]
        {
            "service": "//blp/refdata",
            "request_type": "ReferenceDataRequest",
            "payload": {"securities": ["AAPL US Equity"], "fields": ["PX_LAST"]},
            "timeout_seconds": 30,
        },
    )

    assert payload["operation"] == "validate"
    assert payload["valid"] is True
    assert payload["service"] == "//blp/refdata"
    assert payload["request_type"] == "ReferenceDataRequest"
    assert payload["payload"]["fields"] == ["PX_LAST"]
    assert payload["timeout_seconds"] == 30


def test_mcp_capabilities_forwards_service_list_to_client():
    client = RunnerClient("primary")

    payload = mcp_server.tool_capabilities(
        client,  # type: ignore[arg-type]
        {
            "service": "//blp/refdata",
            "services": ["//blp/apiflds"],
            "timeout_seconds": 30,
            "update": True,
        },
    )

    assert payload["operation"] == "capabilities"
    assert payload["service"] == "//blp/refdata"
    assert payload["services_requested"] == ["//blp/apiflds"]
    assert payload["timeout_seconds"] == 30
    assert payload["update"] is True


def test_mcp_request_template_forwards_options_to_client():
    client = RunnerClient("primary")

    payload = mcp_server.tool_request_template(
        client,  # type: ignore[arg-type]
        {
            "service": "//blp/refdata",
            "request_type": "ReferenceDataRequest",
            "include_optional": True,
            "timeout_seconds": 30,
            "update": True,
        },
    )

    assert payload["operation"] == "template"
    assert payload["service"] == "//blp/refdata"
    assert payload["request_type"] == "ReferenceDataRequest"
    assert payload["include_optional"] is True
    assert payload["timeout_seconds"] == 30
    assert payload["update"] is True


def test_mcp_cache_preflight_and_usage_summary_forward_to_client():
    class DiscoveryClient(RunnerClient):
        def cache_preflight(self, operation, payload, estimated_units=None):
            return {
                "operation": "cache_preflight",
                "target_operation": operation,
                "payload": dict(payload),
                "estimated_units": estimated_units,
            }

        def usage_summary(self, limit=200):
            return {"operation": "usage_summary", "limit": limit}

    client = DiscoveryClient("discovery")

    preflight = mcp_server.tool_cache_preflight(
        client,  # type: ignore[arg-type]
        {
            "operation": "bdp",
            "payload": {"securities": ["AAPL US Equity"], "fields": ["PX_LAST"]},
            "estimated_units": 1,
        },
    )
    usage = mcp_server.tool_usage_summary(client, {"limit": 5})  # type: ignore[arg-type]

    assert preflight["operation"] == "cache_preflight"
    assert preflight["target_operation"] == "bdp"
    assert preflight["estimated_units"] == 1
    assert usage == {"operation": "usage_summary", "limit": 5}


def test_mcp_tools_call_returns_structured_content():
    server = McpServer(runner=DummyRunner())  # type: ignore[arg-type]

    response = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "bbg_bdp", "arguments": {"security": "AAPL US Equity", "fields": ["PX_LAST"]}},
        }
    )

    result = response["result"]
    assert result["structuredContent"]["tool"] == "bbg_bdp"
    assert result["structuredContent"]["arguments"]["security"] == "AAPL US Equity"
    assert result["structuredContent"]["bbg2pc_meta"]["tool"] == "bbg_bdp"
    assert result["structuredContent"]["bbg2pc_meta"]["source"] == "Bloomberg Desktop API via bbg-2pc"
    assert result["content"][0]["type"] == "text"


def test_mcp_tool_call_can_add_records_output_format():
    server = McpServer(runner=DummyRunner())  # type: ignore[arg-type]

    response = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "bbg_bdp",
                "arguments": {"security": "AAPL US Equity", "fields": ["PX_LAST"], "output_format": "records"},
            },
        }
    )

    structured = response["result"]["structuredContent"]
    assert structured["output_format"] == "records"
    assert structured["records"] == []
    assert structured["records_metadata"]["source_shape"] == "none"
    assert structured["records_metadata"]["recognized_tabular_shape"] is False


def test_mcp_records_output_flattens_bdh_and_bds_results():
    payload = {
        "operation": "bdh",
        "results": [
            {"security": "AAPL US Equity", "rows": [{"date": "2026-01-01", "PX_LAST": 100.0}]},
            {"security": "MSFT US Equity", "field": "DVD_Hist", "rows": []},
        ],
    }

    structured = mcp_server.tool_result(payload, response_mode="inline", output_format="records")["structuredContent"]

    assert structured["records"] == [
        {"security": "AAPL US Equity", "date": "2026-01-01", "PX_LAST": 100.0},
        {"security": "MSFT US Equity", "field": "DVD_Hist"},
    ]
    assert structured["records_metadata"]["source_shape"] == "results"
    assert structured["record_provenance"] == [
        {
            "source_shape": "results",
            "record_index": 0,
            "raw_payload_mutated": False,
            "projection": "tabular_records",
        },
        {
            "source_shape": "results",
            "record_index": 1,
            "raw_payload_mutated": False,
            "projection": "tabular_records",
        },
    ]


def test_mcp_records_with_time_contract_adds_parallel_temporal_annotations():
    payload = {
        "operation": "bdh",
        "data_semantics": {
            "granularity": "daily",
            "time": {
                "granularity": "daily",
                "requested_timezone": "exchange",
                "user_timezone": "Asia/Hong_Kong",
                "exchange_timezone": "America/New_York",
                "calendar": "XNYS",
                "session_date": "2026-01-02",
            },
        },
        "results": [
            {"security": "AAPL US Equity", "rows": [{"date": "2026-01-02", "PX_LAST": 100.0}]},
        ],
    }

    structured = mcp_server.tool_result(
        payload,
        response_mode="inline",
        output_format="records_with_time_contract",
    )["structuredContent"]

    assert structured["output_format"] == "records_with_time_contract"
    assert structured["records"] == [{"security": "AAPL US Equity", "date": "2026-01-02", "PX_LAST": 100.0}]
    assert structured["records_metadata"]["source_shape"] == "results"
    annotation = structured["record_time_contracts"][0]
    assert annotation["time_contract"]["granularity"] == "daily"
    assert annotation["time_contract"]["exchange_timezone"] == "America/New_York"
    assert annotation["time_contract"]["user_timezone"] == "Asia/Hong_Kong"
    assert annotation["temporal_fields"]["date"]["temporal_kind"] == "session_date"
    assert "timestamp_utc" not in annotation["temporal_fields"]["date"]


def test_mcp_records_output_flattens_raw_bloomberg_messages():
    payload = {
        "service": "//blp/refdata",
        "requestType": "ReferenceDataRequest",
        "messages": [
            {
                "eventType": "RESPONSE",
                "messageType": "ReferenceDataResponse",
                "payload": {
                    "securityData": [
                        {
                            "security": "AAPL US Equity",
                            "sequenceNumber": 0,
                            "eidData": [1001],
                            "fieldExceptions": [{"fieldId": "BAD_FIELD"}],
                            "fieldData": {"PX_LAST": 100.0, "CRNCY": "USD"},
                        },
                        {
                            "security": "SPY US Equity",
                            "sequenceNumber": 1,
                            "fieldData": {
                                "ETF_UNDL_HOLDINGS": [
                                    {"Ticker": "AAPL", "Weight": 0.06},
                                    {"Ticker": "MSFT", "Weight": 0.07},
                                ]
                            },
                        },
                    ]
                },
            }
        ],
    }

    structured = mcp_server.tool_result(payload, response_mode="inline", output_format="records")["structuredContent"]

    assert structured["records"] == [
        {
            "eventType": "RESPONSE",
            "messageType": "ReferenceDataResponse",
            "security": "AAPL US Equity",
            "sequenceNumber": 0,
            "eidData": [1001],
            "fieldExceptions": [{"fieldId": "BAD_FIELD"}],
            "PX_LAST": 100.0,
            "CRNCY": "USD",
        },
        {
            "eventType": "RESPONSE",
            "messageType": "ReferenceDataResponse",
            "security": "SPY US Equity",
            "sequenceNumber": 1,
            "field": "ETF_UNDL_HOLDINGS",
            "Ticker": "AAPL",
            "Weight": 0.06,
        },
        {
            "eventType": "RESPONSE",
            "messageType": "ReferenceDataResponse",
            "security": "SPY US Equity",
            "sequenceNumber": 1,
            "field": "ETF_UNDL_HOLDINGS",
            "Ticker": "MSFT",
            "Weight": 0.07,
        },
    ]
    assert structured["records_metadata"]["source_shape"] == "messages"
    assert structured["records_metadata"]["raw_payload_mutated"] is False


def test_mcp_records_output_preserves_empty_field_data_exceptions():
    payload = {
        "messages": [
            {
                "eventType": "RESPONSE",
                "messageType": "ReferenceDataResponse",
                "payload": {
                    "securityData": [
                        {
                            "security": "BAD US Equity",
                            "fieldExceptions": [{"fieldId": "PX_LAST"}],
                            "securityError": {"message": "Unknown security"},
                            "fieldData": {},
                        },
                    ],
                },
            },
        ],
    }

    structured = mcp_server.tool_result(payload, response_mode="inline", output_format="records")["structuredContent"]

    assert structured["records"] == [
        {
            "eventType": "RESPONSE",
            "messageType": "ReferenceDataResponse",
            "security": "BAD US Equity",
            "fieldExceptions": [{"fieldId": "PX_LAST"}],
            "securityError": {"message": "Unknown security"},
        }
    ]


def test_mcp_records_output_does_not_turn_error_envelope_into_business_record():
    payload = {
        "ok": False,
        "error": {"code": "BAD_FIELD", "message": "Field is not available."},
        "meta": {"request_id": "abc"},
    }

    structured = mcp_server.tool_result(payload, response_mode="inline", output_format="records")["structuredContent"]

    assert structured["records"] == []
    assert structured["record_provenance"] == []
    assert structured["records_metadata"]["source_shape"] == "none"
    assert structured["records_metadata"]["recognized_tabular_shape"] is False


def test_mcp_tool_call_can_return_envelope_v1_structured_content():
    server = McpServer(runner=DummyRunner())  # type: ignore[arg-type]

    response = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "bbg_bdp",
                "arguments": {
                    "security": "AAPL US Equity",
                    "fields": ["PX_LAST"],
                    "response_format": "envelope_v1",
                },
            },
        }
    )

    structured = response["result"]["structuredContent"]
    assert structured["ok"] is True
    assert structured["schema_version"] == "bbg2pc.response.v1"
    assert structured["data"]["tool"] == "bbg_bdp"
    assert structured["meta"]["tool"] == "bbg_bdp"
    assert structured["meta"]["payload"]["inline"] is True
    assert structured["data"]["arguments"]["security"] == "AAPL US Equity"
    assert structured["meta"]["tool"] == "bbg_bdp"
    assert structured["meta"]["source"] == "Bloomberg Desktop API via bbg-2pc"


def test_mcp_tool_runtime_error_is_tool_error_result():
    server = McpServer(runner=DummyRunner())  # type: ignore[arg-type]

    response = server.handle_message(
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "explode", "arguments": {}}}
    )

    assert response["result"]["isError"] is True
    assert response["result"]["structuredContent"]["error"] == "boom"
    assert response["result"]["structuredContent"]["error_type"] == "RuntimeError"
    assert response["result"]["structuredContent"]["retryable"] is False
    assert response["result"]["structuredContent"]["bbg2pc_envelope"]["ok"] is False


def test_mcp_tool_error_can_return_envelope_v1_structured_content():
    server = McpServer(runner=DummyRunner())  # type: ignore[arg-type]

    response = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "explode", "arguments": {"response_format": "envelope_v1"}},
        }
    )

    structured = response["result"]["structuredContent"]
    assert response["result"]["isError"] is True
    assert structured["ok"] is False
    assert structured["schema_version"] == "bbg2pc.response.v1"
    assert structured["error"]["message"] == "boom"
    assert structured["error"]["code"] == "RUNTIMEERROR"
    assert structured["meta"]["tool"] == "explode"


def test_mcp_tool_error_classifies_auth_payload():
    server = McpServer(runner=DummyRunner())  # type: ignore[arg-type]
    server.runner.run_tool = lambda _name, _args: (_ for _ in ()).throw(  # type: ignore[method-assign]
        RuntimeError('{"ok":false,"status":401,"error":"Invalid API token."}')
    )

    response = server.handle_message(
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "bbg_health", "arguments": {}}}
    )

    error = response["result"]["structuredContent"]
    assert response["result"]["isError"] is True
    assert error["error_type"] == "AuthenticationError"
    assert error["status_code"] == 401
    assert error["retryable"] is False
    assert "server env file" in error["hint"]


def test_mcp_large_result_is_stored_by_handle(monkeypatch, tmp_path):
    monkeypatch.setenv("BBG2PC_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("BBG2PC_MCP_INLINE_MAX_BYTES", "1024")
    payload = {"rows": [{"value": index} for index in range(1000)]}
    result = mcp_server.tool_result(payload)

    structured = result["structuredContent"]
    assert "result_handle" in structured
    assert structured["payload_sha256"] == hashlib.sha256(encode_json(payload)).hexdigest()
    assert structured["row_count"] == 1000
    assert "rows" not in structured

    restored = mcp_server.tool_result_get(None, {"handle": structured["result_handle"]})
    assert restored == payload


def test_mcp_result_get_can_slice_and_follow_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("BBG2PC_STATE_DIR", str(tmp_path))
    payload = {"results": [{"security": "AAPL", "rows": [{"date": "2026-01-01"}, {"date": "2026-01-02"}]}]}
    structured = mcp_server.tool_result(payload, response_mode="handle")["structuredContent"]

    path_payload = mcp_server.tool_result_get(
        None,
        {"handle": structured["result_handle"], "mode": "path", "path": "$.results[0].rows"},
    )
    sliced = mcp_server.tool_result_get(
        None,
        {
            "handle": structured["result_handle"],
            "mode": "slice",
            "path": "$.results[0].rows",
            "offset": 1,
            "limit": 1,
        },
    )

    assert path_payload == [{"date": "2026-01-01"}, {"date": "2026-01-02"}]
    assert sliced["total"] == 2
    assert sliced["items"] == [{"date": "2026-01-02"}]


def test_mcp_large_result_can_be_forced_inline(monkeypatch, tmp_path):
    monkeypatch.setenv("BBG2PC_STATE_DIR", str(tmp_path))
    payload = {"rows": [{"value": index} for index in range(1000)]}
    result = mcp_server.tool_result(payload, response_mode="inline")

    assert result["structuredContent"]["rows"] == payload["rows"]
    assert result["structuredContent"]["bbg2pc_meta"]["payload"]["inline"] is True


def test_mcp_tool_error_classifies_workflow_review_with_helpdesk_contact():
    server = McpServer(runner=DummyRunner())  # type: ignore[arg-type]
    server.runner.run_tool = lambda _name, _args: (_ for _ in ()).throw(  # type: ignore[method-assign]
        RuntimeError("Bloomberg returned WORKFLOW_REVIEW_NEEDED for bdp")
    )

    response = server.handle_message(
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "bbg_bdp", "arguments": {}}}
    )

    error = response["result"]["structuredContent"]
    assert response["result"]["isError"] is True
    assert error["error_type"] == "BloombergWorkflowReviewError"
    assert error["retryable"] is False
    assert "Bloomberg Help Desk" in error["hint"]
    assert error["bloomberg_helpdesk_contact"]["full_name"] == "<your-full-name>"
    assert error["bloomberg_helpdesk_contact"]["corporate_email"] == "<your-corporate-email>"


def test_mcp_tool_error_classifies_budget_guard():
    server = McpServer(runner=DummyRunner())  # type: ignore[arg-type]
    decision = BudgetDecision(
        operation="bdp",
        estimated_units=100000,
        limit=50000,
        confirm_token="abc123",
        summary={"operation": "bdp"},
    )
    server.runner.run_tool = lambda _name, _args: (_ for _ in ()).throw(  # type: ignore[method-assign]
        BloombergBudgetExceededError(decision)
    )

    response = server.handle_message(
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "bbg_bdp", "arguments": {}}}
    )

    error = response["result"]["structuredContent"]
    assert response["result"]["isError"] is True
    assert error["error_type"] == "BloombergBudgetExceededError"
    assert error["budget"]["confirm_token"] == "abc123"
    assert "budget_confirm" in error["hint"]


def test_watch_events_are_slimmed_to_requested_fields_by_default():
    events = [
        {"event": "comment", "data": "heartbeat"},
        {
            "event": "data",
            "data": {
                "eventType": "SUBSCRIPTION_DATA",
                "messageType": "MarketDataEvents",
                "correlation": {"value": "AAPL US Equity"},
                "payload": {"BID": 1.2, "ASK": 1.3, "LAST_PRICE": 1.25, "ignored": "x"},
            },
        },
        {"event": "complete", "data": {"ok": True, "dataMessages": 1, "totalMessages": 2}},
    ]

    slim = mcp_server.slim_watch_events(events, fields=["BID", "ASK"])

    assert slim == [
        {
            "event": "data",
            "sequence": 1,
            "eventType": "SUBSCRIPTION_DATA",
            "messageType": "MarketDataEvents",
            "security": "AAPL US Equity",
            "fields": {"BID": 1.2, "ASK": 1.3},
        }
    ]


def test_watch_events_can_include_status_or_raw_events():
    events = [
        {"event": "comment", "data": "heartbeat"},
        {"event": "complete", "data": {"ok": True, "dataMessages": 1, "totalMessages": 2}},
    ]

    with_status = mcp_server.slim_watch_events(events, fields=["BID"], include_status=True)
    raw = mcp_server.slim_watch_events(events, fields=["BID"], include_raw=True)

    assert with_status[0]["event"] == "comment"
    assert with_status[1]["ok"] is True
    assert raw == events


def test_mcp_missing_tool_is_json_rpc_error():
    server = McpServer(runner=DummyRunner())  # type: ignore[arg-type]

    response = server.handle_message(
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "missing", "arguments": {}}}
    )

    assert response["error"]["code"] == -32602


def test_mcp_notification_has_no_response():
    server = McpServer(runner=DummyRunner())  # type: ignore[arg-type]

    assert server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_mcp_main_streamable_http_defaults_to_localhost(monkeypatch):
    calls: list[dict[str, Any]] = []

    def fake_http_runner(**kwargs: Any) -> int:
        calls.append(dict(kwargs))
        return 0

    monkeypatch.setattr(mcp_server, "run_streamable_http_with_options", fake_http_runner)

    rc = mcp_server.main(["--transport", "streamable-http", "--profile", "research", "--client-env", "client.env"])

    assert rc == 0
    assert calls == [
        {
            "profile": "research",
            "client_env": "client.env",
            "host": "127.0.0.1",
            "port": 8000,
            "path": "/mcp",
            "stateless_http": True,
            "json_response": True,
            "allow_remote_bind": False,
            "allowed_hosts": [],
            "allowed_origins": [],
        }
    ]


def test_mcp_main_http_alias_normalizes_path(monkeypatch):
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(mcp_server, "run_streamable_http_with_options", lambda **kwargs: calls.append(dict(kwargs)) or 0)

    rc = mcp_server.main(["--http", "--port", "8765", "--path", "mcp"])

    assert rc == 0
    assert calls[0]["host"] == "127.0.0.1"
    assert calls[0]["port"] == 8765
    assert calls[0]["path"] == "/mcp"


def test_mcp_main_rejects_remote_http_bind_without_explicit_override():
    with pytest.raises(SystemExit) as exc:
        mcp_server.main(["--transport", "streamable-http", "--host", "0.0.0.0"])

    assert exc.value.code == 2


def test_mcp_main_remote_http_bind_requires_allowed_host_and_origin():
    with pytest.raises(SystemExit) as exc:
        mcp_server.main(["--transport", "streamable-http", "--host", "0.0.0.0", "--allow-remote-http-bind"])

    assert exc.value.code == 2


def test_mcp_main_accepts_explicit_remote_http_security(monkeypatch):
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(mcp_server, "run_streamable_http_with_options", lambda **kwargs: calls.append(dict(kwargs)) or 0)

    rc = mcp_server.main(
        [
            "--transport",
            "streamable-http",
            "--host",
            "0.0.0.0",
            "--allow-remote-http-bind",
            "--http-allowed-host",
            "bbg-mcp.example.com:*",
            "--http-allowed-origin",
            "https://bbg-mcp.example.com",
        ]
    )

    assert rc == 0
    assert calls[0]["allow_remote_bind"] is True
    assert calls[0]["allowed_hosts"] == ["bbg-mcp.example.com:*"]
    assert calls[0]["allowed_origins"] == ["https://bbg-mcp.example.com"]


def test_streamable_http_sdk_server_reuses_stdio_tool_surface():
    pytest.importorskip("mcp")
    from mcp.types import CallToolRequest, CallToolRequestParams, ListToolsRequest

    server, close = mcp_server.build_streamable_http_server(runner=DummyRunner())  # type: ignore[arg-type]

    try:
        list_handler = server._mcp_server.request_handlers[ListToolsRequest]
        list_result = asyncio.run(list_handler(ListToolsRequest()))
        names = {tool.name for tool in list_result.root.tools}

        call_handler = server._mcp_server.request_handlers[CallToolRequest]
        call_result = asyncio.run(
            call_handler(
                CallToolRequest(
                    params=CallToolRequestParams(
                        name="bbg_bdp",
                        arguments={"security": "AAPL US Equity", "fields": ["PX_LAST"]},
                    )
                )
            )
        )
    finally:
        close()

    assert "bbg_bdp" in names
    assert "bbg_result_get" in names
    assert call_result.root.structuredContent["tool"] == "bbg_bdp"
    assert call_result.root.structuredContent["arguments"]["security"] == "AAPL US Equity"


def test_tool_runner_successful_data_tool_does_not_preflight_health(monkeypatch):
    client = RunnerClient("primary")
    runner, created = make_runner_with_clients(monkeypatch, [client])

    try:
        result = runner.run_tool("bbg_bdp", {"security": "AAPL US Equity", "fields": ["PX_LAST"]})
    finally:
        runner.close()

    assert result["client"] == "primary"
    assert created == [client]
    assert client.health_calls == 0
    assert client.bdp_calls[0]["securities"] == ["AAPL US Equity"]


def test_tool_runner_intraday_aliases_dispatch_to_canonical_handlers(monkeypatch):
    client = RunnerClient("primary")
    runner, _created = make_runner_with_clients(monkeypatch, [client])

    try:
        bars = runner.run_tool(
            "bbg_bdib",
            {
                "security": "AAPL US Equity",
                "start_datetime": "2026-04-28T09:30:00",
                "end_datetime": "2026-04-28T10:00:00",
                "event_type": "BID",
                "interval": 5,
                "gap_fill_initial_bar": True,
                "timeout_seconds": 12,
                "update": True,
                "budget_confirm": "ok",
            },
        )
        ticks = runner.run_tool(
            "bbg_bdtick",
            {
                "security": "MSFT US Equity",
                "event_types": ["TRADE", "BID"],
                "start_datetime": "2026-04-28T09:30:00",
                "end_datetime": "2026-04-28T09:31:00",
                "include_condition_codes": True,
                "include_exchange_codes": True,
                "timeout_seconds": 9,
                "update": True,
                "budget_confirm": "ok",
            },
        )
    finally:
        runner.close()

    assert bars["operation"] == "intraday_bars"
    assert client.intraday_bar_calls == [
        {
            "security": "AAPL US Equity",
            "start_datetime": "2026-04-28T09:30:00",
            "end_datetime": "2026-04-28T10:00:00",
            "event_type": "BID",
            "interval": 5,
            "gap_fill_initial_bar": True,
            "timeout_seconds": 12,
            "update": False,
            "budget_confirm": None,
        }
    ]
    assert ticks["operation"] == "intraday_ticks"
    assert client.intraday_tick_calls == [
        {
            "security": "MSFT US Equity",
            "event_types": ["TRADE", "BID"],
            "start_datetime": "2026-04-28T09:30:00",
            "end_datetime": "2026-04-28T09:31:00",
            "flags": {
                "timeout_seconds": 9,
                "include_condition_codes": True,
                "include_exchange_codes": True,
            },
        }
    ]


def test_mcp_intraday_bars_and_ticks_attach_timezone_metadata():
    client = RunnerClient("primary")

    bars = mcp_server.tool_intraday_bars(
        client,  # type: ignore[arg-type]
        {
            "security": "AAPL US Equity",
            "start_datetime": "2026-04-28T09:30:00",
            "end_datetime": "2026-04-28T10:00:00",
            "event_type": "TRADE",
            "timezone": "UTC",
            "session_date": "2026-04-28",
            "calendar": "XNYS",
            "exchange_timezone": "America/New_York",
        },
    )
    ticks = mcp_server.tool_intraday_ticks(
        client,  # type: ignore[arg-type]
        {
            "security": "EURUSD Curncy",
            "event_types": ["BID", "ASK"],
            "start_datetime": "2026-04-28T09:30:00",
            "end_datetime": "2026-04-28T09:31:00",
            "timezone": "UTC",
            "session_date": "2026-04-28",
            "calendar": "FX",
            "exchange_timezone": "Europe/London",
        },
    )

    bar_semantics = bars["data_semantics"]
    assert bar_semantics["semantic_type"] == "intraday_bars"
    assert bar_semantics["time"]["requested_timezone"] == "UTC"
    assert bar_semantics["time"]["session_date"] == "2026-04-28"
    assert bar_semantics["time"]["raw_timestamps_mutated"] is False
    assert bar_semantics["raw_timestamps_mutated"] is False
    assert bar_semantics["request_window"]["start_datetime"] == "2026-04-28T09:30:00"

    tick_semantics = ticks["data_semantics"]
    assert tick_semantics["semantic_type"] == "intraday_ticks"
    assert tick_semantics["fields"] == ["BID", "ASK"]
    assert tick_semantics["time"]["calendar"] == "FX"
    assert tick_semantics["time"]["raw_timestamps_mutated"] is False
    assert tick_semantics["asset"]["asset_class"] == "fx"


def test_tool_runner_rebuilds_and_retries_once_after_connection_error(monkeypatch):
    first = RunnerClient("first", bdp_error=URLError("connection refused"))
    second = RunnerClient("second")
    runner, created = make_runner_with_clients(monkeypatch, [first, second])

    try:
        result = runner.run_tool("bbg_bdp", {"security": "MSFT US Equity", "fields": ["PX_LAST"]})
    finally:
        runner.close()

    assert result["client"] == "second"
    assert created == [first, second]
    assert first.health_calls == 0
    assert len(first.bdp_calls) == 1
    assert second.health_calls == 1
    assert len(second.bdp_calls) == 1
