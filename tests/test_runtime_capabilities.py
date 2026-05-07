from __future__ import annotations

import importlib.machinery

from bbg2pc import runtime_capabilities


def test_runtime_capabilities_marks_bql_no_go_when_runtime_missing(monkeypatch):
    def fake_find_spec(name: str):
        if name == "blpapi":
            return importlib.machinery.ModuleSpec(name, loader=None)
        return None

    monkeypatch.setattr(runtime_capabilities.importlib.util, "find_spec", fake_find_spec)

    payload = runtime_capabilities.runtime_capabilities_payload()

    assert payload["schema_version"] == "bbg2pc.runtime_capabilities.v1"
    assert payload["bql"]["decision"] == "NO_GO"
    assert payload["bql"]["runtime_gate"] == "fail"
    assert payload["deferred_workflows"]["bql"]["decision"] == "NO_GO"
    assert payload["deferred_workflows"]["bqr"]["runtime_gate"] == "not_probeable_offline"
    assert payload["deferred_workflows"]["recipe_helpers"]["state"] == "partial"
    assert "bbg_fx_snapshot" in payload["deferred_workflows"]["recipe_helpers"]["enabled_tools"]
    assert "bbg_futures_contracts" in payload["deferred_workflows"]["recipe_helpers"]["enabled_tools"]
    assert "bbg_bond_cashflows" in payload["deferred_workflows"]["recipe_helpers"]["enabled_tools"]
    futures_contracts = payload["deferred_workflows"]["recipe_helpers"]["enabled_tool_contracts"][
        "bbg_futures_contracts"
    ]
    assert futures_contracts["state"] == "enabled_conservative_wrapper"
    assert "construct continuous futures series" in futures_contracts["does_not"]
    bond_cashflows = payload["deferred_workflows"]["recipe_helpers"]["enabled_tool_contracts"][
        "bbg_bond_cashflows"
    ]
    assert bond_cashflows["intended_path"] == "BDS caller-provided cashflow schedule field"
    assert "calculate yield" in bond_cashflows["does_not"]
    assert payload["mcp_tools"]["bbg_bql"] == "disabled"
    assert payload["mcp_tools"]["bbg_bqr"] == "disabled_registry_only"
    assert payload["mcp_tools"]["bbg_futures_contracts"] == "enabled_conservative_wrapper"
    assert payload["mcp_tools"]["bbg_bond_cashflows"] == "enabled_conservative_wrapper"
    assert payload["python_modules"]["blpapi"]["available"] is True
    assert payload["capability_registry"]["schema_version"] == "bbg2pc.capability_registry.v1"
    assert payload["capability_registry"]["summary"]["status_counts"]["disabled"] >= 1


def test_runtime_capabilities_keeps_bql_disabled_until_entitlement_verified(monkeypatch):
    def fake_find_spec(name: str):
        if name == "bql":
            return importlib.machinery.ModuleSpec(name, loader=None)
        return None

    monkeypatch.setattr(runtime_capabilities.importlib.util, "find_spec", fake_find_spec)

    payload = runtime_capabilities.runtime_capabilities_payload()

    assert payload["bql"]["decision"] == "NO_GO_ENTITLEMENT_UNVERIFIED"
    assert payload["bql"]["runtime_gate"] == "pass"
    assert payload["bql"]["entitlement_gate"] == "not_checked"
    assert payload["deferred_workflows"]["bql"]["runtime_gate"] == "pass"
    assert "entitled smoke query" in " ".join(payload["bql"]["required_for_go"])
