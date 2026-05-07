from __future__ import annotations

import json

from bbg2pc import mcp_server
from bbg2pc.capability_registry import (
    capability_by_tool,
    capability_records,
    capability_registry_payload,
)


REQUIRED_RECORD_KEYS = {
    "id",
    "category",
    "tool_name",
    "status",
    "coverage_level",
    "bloomberg_service",
    "request_type",
    "underlying_operation",
    "live_verified",
    "entitlement_sensitive",
    "cacheable",
    "semantic_layer",
    "caveats",
}


def test_payload_json_serializes():
    payload = capability_registry_payload()

    encoded = json.dumps(payload, sort_keys=True)

    assert json.loads(encoded)["schema_version"] == "bbg2pc.capability_registry.v1"


def test_bbg_bql_is_present_but_gated_and_disabled():
    record = capability_by_tool("bbg_bql")

    assert record is not None
    assert record["status"] == "disabled"
    assert record["coverage_level"] == "not_implemented"
    assert record["semantic_layer"] == "gated"
    assert record["entitlement_sensitive"] is True
    assert record["gate_state"] == "disabled"
    assert record["required_gates"]
    assert "bbg_request" in record["fallback_tools"]
    assert "entitlement" in " ".join(record["caveats"]).lower()


def test_deferred_registry_only_workflows_are_machine_readable():
    for tool_name in (
        "bbg_bqr",
        "bbg_bta",
        "bbg_technical_analytics",
        "bbg_active_futures_recipe",
        "bbg_cdx_recipe",
        "bbg_currency_recipe",
    ):
        record = capability_by_tool(tool_name)

        assert record is not None
        assert record["status"] == "disabled"
        assert record["semantic_layer"] == "gated"
        assert record["offline_verifiable"] is True
        assert record["required_gates"]
        assert record["fallback_tools"]


def test_generic_request_is_enabled_expert_escape_hatch():
    record = capability_by_tool("bbg_request")

    assert record is not None
    assert record["status"] == "enabled"
    assert record["semantic_layer"] == "expert_escape_hatch"
    assert record["coverage_level"] == "generic"
    assert record["cacheable"] is True


def test_p1_wrappers_are_registered_as_enabled_but_not_live_verified():
    records = {
        record["tool_name"]: record
        for record in capability_records()
        if record["tool_name"].startswith("bbg_")
    }

    p1_tool_names = (
        "bbg_security_master",
        "bbg_fx_history",
        "bbg_futures_chain",
        "bbg_futures_contracts",
        "bbg_option_chain",
        "bbg_portfolio_data",
        "bbg_news_search",
    )

    assert set(p1_tool_names) <= set(records)
    for tool_name in p1_tool_names:
        record = records[tool_name]
        assert record["status"] == "enabled"
        assert record["live_verified"] is False


def test_p2_snapshot_and_terms_wrappers_are_registered():
    for tool_name in (
        "bbg_market_snapshot",
        "bbg_fx_snapshot",
        "bbg_index_constituents",
        "bbg_bond_terms",
        "bbg_bond_cashflows",
        "bbg_option_contract_snapshot",
    ):
        record = capability_by_tool(tool_name)

        assert record is not None
        assert record["status"] == "enabled"
        assert record["coverage_level"] == "semantic"
        assert record["live_verified"] is False


def test_p1_wrappers_do_not_claim_normalized_analytics():
    for tool_name in (
        "bbg_security_master",
        "bbg_fx_history",
        "bbg_futures_chain",
        "bbg_futures_contracts",
        "bbg_option_chain",
        "bbg_portfolio_data",
        "bbg_news_search",
    ):
        record = capability_by_tool(tool_name)

        assert record is not None
        searchable_text = " ".join(
            str(record[key])
            for key in ("coverage_level", "semantic_layer", "underlying_operation")
        )
        searchable_text += " " + " ".join(record["caveats"])
        assert "normalized analytics" not in searchable_text.lower()


def test_option_chain_requires_caller_provided_field():
    record = capability_by_tool("bbg_option_chain")

    assert record is not None
    assert record["status"] == "enabled"
    assert record["bloomberg_service"] == "//blp/refdata"
    assert record["request_type"] == "ReferenceDataRequest"
    assert "caller-provided field" in " ".join(record["caveats"]).lower()
    assert "contract_normalization" in record["recipe_scope"]["not_provided"]


def test_futures_chain_recipe_scope_keeps_roll_logic_deferred():
    record = capability_by_tool("bbg_futures_chain")

    assert record is not None
    assert record["recipe_scope"]["provided"] == ["chain_reference_data"]
    assert "continuous_series_construction" in record["recipe_scope"]["not_provided"]


def test_futures_contracts_recipe_scope_keeps_roll_and_active_contract_logic_deferred():
    record = capability_by_tool("bbg_futures_contracts")

    assert record is not None
    assert record["status"] == "enabled"
    assert record["bloomberg_service"] == "//blp/refdata"
    assert record["request_type"] == "ReferenceDataRequest"
    not_provided = " ".join(record["recipe_scope"]["not_provided"]).lower()
    assert "roll" in not_provided
    assert "continuous" in not_provided
    assert "active_contract" in not_provided


def test_bond_cashflows_requires_caller_provided_field():
    record = capability_by_tool("bbg_bond_cashflows")

    assert record is not None
    assert record["status"] == "enabled"
    assert record["bloomberg_service"] == "//blp/refdata"
    assert record["request_type"] == "ReferenceDataRequest"
    assert "caller-provided" in " ".join(record["caveats"]).lower()


def test_portfolio_and_news_are_explicit_pass_through_wrappers():
    portfolio = capability_by_tool("bbg_portfolio_data")
    news = capability_by_tool("bbg_news_search")

    assert portfolio is not None
    assert portfolio["coverage_level"] == "explicit_pass_through"
    assert portfolio["semantic_layer"] == "pass_through_wrapper"
    assert portfolio["bloomberg_service"] == "caller_selected"
    assert portfolio["request_type"] == "caller_selected"
    assert "payload pass-through" in " ".join(portfolio["caveats"]).lower()

    assert news is not None
    assert news["coverage_level"] == "explicit_pass_through"
    assert news["semantic_layer"] == "pass_through_wrapper"
    assert news["bloomberg_service"] == "caller_selected"
    assert news["request_type"] == "caller_selected"
    assert "payload pass-through" in " ".join(news["caveats"]).lower()


def test_records_have_required_keys():
    records = capability_records()

    assert records
    for record in records:
        assert REQUIRED_RECORD_KEYS <= set(record)


def test_registry_covers_all_exposed_mcp_tools():
    registry_tool_names = {str(record["tool_name"]) for record in capability_records()}
    mcp_tool_names = {str(tool["name"]) for tool in mcp_server.TOOLS}

    assert mcp_tool_names <= registry_tool_names


def test_registry_records_do_not_claim_live_verified():
    for record in capability_records():
        assert record["live_verified"] is False


def test_lookup_by_tool_returns_record_copy():
    record = capability_by_tool("bbg_bdp")

    assert record is not None
    assert record["tool_name"] == "bbg_bdp"
    record["status"] = "mutated"

    assert capability_by_tool("bbg_bdp")["status"] == "enabled"
    assert capability_by_tool("unknown_tool") is None


def test_status_counts_match_records():
    payload = capability_registry_payload()
    records = capability_records()
    expected_counts: dict[str, int] = {}
    for record in records:
        status = str(record["status"])
        expected_counts[status] = expected_counts.get(status, 0) + 1

    assert payload["summary"]["total"] == len(records)
    assert payload["summary"]["status_counts"] == dict(sorted(expected_counts.items()))
