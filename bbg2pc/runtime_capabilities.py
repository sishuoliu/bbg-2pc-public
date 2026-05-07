from __future__ import annotations

import importlib.metadata
import importlib.util
import sys
from datetime import datetime, timezone
from typing import Any, Iterable

from bbg2pc.capability_registry import capability_registry_payload


BQL_MODULE_CANDIDATES = ("bql", "bloomberg.bql")


def runtime_capabilities_payload() -> dict[str, Any]:
    bql_probe = module_probe(BQL_MODULE_CANDIDATES)
    registry = capability_registry_payload()
    bql_available = bool(bql_probe["available"])
    if bql_available:
        bql_decision = "NO_GO_ENTITLEMENT_UNVERIFIED"
        runtime_gate = "pass"
        reason = (
            "A BQL Python module is import-discoverable, but bbg_bql remains disabled "
            "until an entitled smoke query succeeds on the Bloomberg workstation and "
            "error/quota semantics are captured."
        )
    else:
        bql_decision = "NO_GO"
        runtime_gate = "fail"
        reason = (
            "No supported local BQL runtime was found. Use Desktop API semantic tools "
            "or bbg_schema/bbg_request until BQL is installed and entitled."
        )

    bql_workflow = {
        "tool": "bbg_bql",
        "decision": bql_decision,
        "runtime_gate": runtime_gate,
        "entitlement_gate": "not_checked",
        "state": "disabled",
        "reason": reason,
        "required_for_go": [
            "install a supported BQL runtime on the Bloomberg workstation",
            "run an entitled smoke query successfully",
            "capture entitlement and workflow-review error envelopes",
            "document quota and cache policy before exposing bbg_bql",
        ],
    }
    deferred_workflows = {
        "bql": bql_workflow,
        "bqr": _deferred_workflow(
            tool="bbg_bqr",
            decision="NO_GO_SCHEMA_UNVERIFIED",
            reason="BQR remains disabled until runtime availability, request schema, entitlement, quota, and error envelopes are verified.",
            fallback_tools=["bbg_schema", "bbg_request_validate", "bbg_request"],
        ),
        "bta": _deferred_workflow(
            tool="bbg_bta",
            decision="NO_GO_SCHEMA_UNVERIFIED",
            reason="Bloomberg technical-analysis request schemas and output semantics have not been verified.",
            fallback_tools=["bbg_price_history", "bbg_intraday_bars", "bbg_intraday_ticks"],
        ),
        "technical_analytics": _deferred_workflow(
            tool="bbg_technical_analytics",
            decision="NO_GO_SEMANTICS_UNVERIFIED",
            reason="Chart-study, lookback-window, and timestamp semantics remain caller-owned until verified.",
            fallback_tools=["bbg_price_history", "bbg_intraday_bars", "bbg_intraday_ticks"],
        ),
        "recipe_helpers": {
            "state": "partial",
            "decision": "PARTIAL_METADATA_ONLY",
            "enabled_tools": [
                "bbg_futures_chain",
                "bbg_option_chain",
                "bbg_index_constituents",
                "bbg_market_snapshot",
                "bbg_fx_snapshot",
                "bbg_bond_terms",
                "bbg_option_contract_snapshot",
                "bbg_futures_contracts",
                "bbg_bond_cashflows",
            ],
            "enabled_tool_contracts": {
                "bbg_futures_contracts": {
                    "state": "enabled_conservative_wrapper",
                    "intended_path": "BDS/BDP chain reference data",
                    "does": [
                        "retrieve Bloomberg futures chain reference data",
                        "optionally retrieve explicit caller-provided contract metadata fields",
                    ],
                    "does_not": [
                        "select active futures contracts",
                        "construct continuous futures series",
                        "calculate roll schedules",
                        "produce roll-adjusted prices",
                    ],
                },
                "bbg_bond_cashflows": {
                    "state": "enabled_conservative_wrapper",
                    "intended_path": "BDS caller-provided cashflow schedule field",
                    "does": [
                        "retrieve a caller-provided Bloomberg BDS field containing a bond cashflow schedule",
                    ],
                    "does_not": [
                        "discount cashflows",
                        "calculate accrued interest",
                        "calculate yield",
                        "calculate P&L",
                        "model reinvestment assumptions",
                    ],
                },
            },
            "deferred_logic": [
                "active_futures_selection",
                "continuous_futures_rolls",
                "cdx_series_resolution",
                "currency_conversion_or_cross_rate_fallback",
                "option_contract_normalization",
                "bond_discounting_accrued_yield_pnl_reinvestment",
            ],
            "reason": "Recipe-adjacent tools expose requested Bloomberg fields and semantic caveats; they do not perform financial transformations.",
        },
    }

    return {
        "ok": True,
        "schema_version": "bbg2pc.runtime_capabilities.v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "python": {
            "executable": sys.executable,
            "version": sys.version.split()[0],
        },
        "desktop_api": {
            "bridge": "bbg-2pc",
            "coverage_model": "semantic_tools_plus_schema_validated_generic_request",
            "generic_request": True,
            "schema_discovery": True,
            "raw_bloomberg_messages_available": True,
        },
        "python_modules": {
            "blpapi": module_probe(("blpapi",)),
            "bql": bql_probe,
            "xbbg": module_probe(("xbbg",)),
        },
        "bql": bql_workflow,
        "deferred_workflows": deferred_workflows,
        "mcp_tools": {
            "bbg_bql": "disabled",
            "bbg_bqr": "disabled_registry_only",
            "bbg_bta": "disabled_registry_only",
            "bbg_technical_analytics": "disabled_registry_only",
            "bbg_request": "enabled_for_desktop_api_services",
            "bbg_schema": "enabled",
            "bbg_capabilities": "enabled",
            "bbg_futures_contracts": "enabled_conservative_wrapper",
            "bbg_bond_cashflows": "enabled_conservative_wrapper",
        },
        "capability_registry": {
            "schema_version": registry["schema_version"],
            "summary": registry["summary"],
        },
    }


def _deferred_workflow(
    *,
    tool: str,
    decision: str,
    reason: str,
    fallback_tools: list[str],
) -> dict[str, Any]:
    return {
        "tool": tool,
        "decision": decision,
        "runtime_gate": "not_probeable_offline",
        "entitlement_gate": "not_checked",
        "schema_gate": "not_checked",
        "quota_gate": "not_checked",
        "state": "disabled",
        "reason": reason,
        "fallback_tools": list(fallback_tools),
        "required_for_go": [
            "verify Bloomberg runtime/service availability",
            "validate request schema and response shape",
            "run an entitled smoke request",
            "capture quota, cache, and error-envelope behavior",
        ],
    }


def module_probe(names: Iterable[str]) -> dict[str, Any]:
    candidates: list[dict[str, Any]] = []
    available = False
    first_available = ""
    for name in names:
        candidate = {"name": str(name), "available": False}
        try:
            spec = importlib.util.find_spec(str(name))
        except (ImportError, AttributeError, ValueError):
            spec = None
        if spec is not None:
            candidate["available"] = True
            candidate["version"] = module_version(str(name))
            available = True
            if not first_available:
                first_available = str(name)
        candidates.append(candidate)
    return {
        "available": available,
        "selected": first_available or None,
        "candidates": candidates,
    }


def module_version(module_name: str) -> str | None:
    names_to_try = [module_name, module_name.split(".", 1)[0]]
    for name in names_to_try:
        try:
            return importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            continue
    return None
