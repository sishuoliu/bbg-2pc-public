from __future__ import annotations

import hashlib
import os
import time
from dataclasses import dataclass
from typing import Any, Mapping


class BloombergBudgetExceededError(RuntimeError):
    def __init__(self, decision: "BudgetDecision") -> None:
        self.decision = decision
        super().__init__(
            "Bloomberg request budget guard blocked this request. "
            f"Estimated units: {decision.estimated_units}; limit: {decision.limit}; "
            f"pass budget_confirm={decision.confirm_token} to run it anyway."
        )


@dataclass(frozen=True)
class BudgetConfig:
    enabled: bool = True
    max_request_units: int = 50_000

    @classmethod
    def from_env(cls) -> "BudgetConfig":
        return cls(
            enabled=_env_bool("BBG_BUDGET_GUARD", "BBG2PC_BUDGET_GUARD", default=True),
            max_request_units=max(
                1,
                _env_int("BBG_MAX_REQUEST_UNITS", "BBG2PC_MAX_REQUEST_UNITS", default=50_000),
            ),
        )


@dataclass(frozen=True)
class BudgetDecision:
    operation: str
    estimated_units: int
    limit: int
    confirm_token: str
    summary: Mapping[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "operation": self.operation,
            "estimated_units": self.estimated_units,
            "limit": self.limit,
            "confirm_token": self.confirm_token,
            "summary": dict(self.summary),
        }


def enforce_budget(
    operation: str,
    key: Mapping[str, Any],
    *,
    estimated_units: int,
    config: BudgetConfig | None = None,
    budget_confirm: str | None = None,
) -> BudgetDecision | None:
    active_config = config or BudgetConfig.from_env()
    estimate = max(0, int(estimated_units))
    if not active_config.enabled or estimate <= active_config.max_request_units:
        return None

    decision = BudgetDecision(
        operation=operation,
        estimated_units=estimate,
        limit=active_config.max_request_units,
        confirm_token=confirmation_token(operation, key, estimate, active_config.max_request_units),
        summary=summarize_budget_key(key),
    )
    if budget_confirm and str(budget_confirm).strip() == decision.confirm_token:
        return decision
    raise BloombergBudgetExceededError(decision)


def confirmation_token(operation: str, key: Mapping[str, Any], estimated_units: int, limit: int) -> str:
    day = time.strftime("%Y-%m-%d", time.gmtime())
    seed = f"{day}:{operation}:{estimated_units}:{limit}:{stable_repr(key)}".encode("utf-8")
    return hashlib.sha256(seed).hexdigest()[:16]


def stable_repr(value: Any) -> str:
    if isinstance(value, Mapping):
        return "{" + ",".join(f"{stable_repr(key)}:{stable_repr(item)}" for key, item in sorted(value.items(), key=lambda item: str(item[0]))) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(stable_repr(item) for item in value) + "]"
    return str(value)


def summarize_budget_key(key: Mapping[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {"operation": key.get("operation")}
    for name in ("service", "request_type", "field", "start_date", "end_date", "periodicity"):
        if key.get(name):
            summary[name] = key[name]
    for name in ("security", "securities", "fields", "event_types"):
        value = key.get(name)
        if isinstance(value, str):
            summary[name] = value
        elif isinstance(value, list):
            summary[f"{name}_count"] = len(value)
            summary[f"{name}_sample"] = value[:3]
    return summary


def _env_bool(*names: str, default: bool) -> bool:
    for name in names:
        value = os.getenv(name)
        if value is None:
            continue
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return default


def _env_int(*names: str, default: int) -> int:
    for name in names:
        value = os.getenv(name)
        if not value:
            continue
        try:
            return int(value)
        except ValueError:
            return default
    return default
