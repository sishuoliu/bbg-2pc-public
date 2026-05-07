from __future__ import annotations

import hashlib
import json
import os
import time
from collections import deque
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable

from bbg2pc.adjustment import normalize_historical_adjustment
from bbg2pc.config import default_user_config_dir
from bbg2pc.freshness import freshness_policy_for_request
from bbg2pc.quota_guard import BudgetConfig, confirmation_token, enforce_budget


CACHEABLE_OPERATIONS = {
    "bdp",
    "bdh",
    "bds",
    "intraday_bars",
    "intraday_ticks",
    "index_members",
    "etf_holdings",
    "chain",
    "bond_analytics",
    "request",
    "schema",
    "services",
    "capabilities",
    "template",
}

GUARDED_OPERATIONS = CACHEABLE_OPERATIONS | {
    "intraday_bars",
    "intraday_ticks",
    "request",
    "stream_mktdata",
    "subscribe",
}

WORKFLOW_REVIEW_SUBCATEGORY = "WORKFLOW_REVIEW_NEEDED"
BLOOMBERG_HELPDESK_CONTACT = {
    "full_name": os.getenv("BBG_HELPDESK_FULL_NAME", "<your-full-name>"),
    "phone": os.getenv("BBG_HELPDESK_PHONE", "<your-phone-number>"),
    "corporate_email": os.getenv("BBG_HELPDESK_CORPORATE_EMAIL", "<your-corporate-email>"),
    "department_and_position": os.getenv("BBG_HELPDESK_DEPARTMENT_AND_POSITION", "<your-department-and-position>"),
}
BLOOMBERG_WORKFLOW_REVIEW_HINT = (
    "Contact Bloomberg Help Desk for the workflow review and provide the "
    "contact details in bloomberg_helpdesk_contact."
)


class BloombergUsageGuardError(RuntimeError):
    """Base error for client-side usage guard failures."""


class BloombergWorkflowReviewError(BloombergUsageGuardError):
    """Raised when Bloomberg reports a workflow-review block."""


class BloombergUsageGuardBlockedError(BloombergUsageGuardError):
    """Raised when a previously blocked request is retried too soon."""


@dataclass(frozen=True)
class UsageGuardConfig:
    state_dir: Path
    cache_enabled: bool = True
    guard_enabled: bool = True
    cache_ttl_seconds: int = 0
    workflow_block_seconds: int = 900
    serve_stale_cache: bool = False

    @classmethod
    def from_env(cls) -> "UsageGuardConfig":
        state_dir = (
            os.getenv("BBG2PC_STATE_DIR")
            or os.getenv("BBG_USAGE_STATE_DIR")
            or os.getenv("BBG_STATE_DIR")
        )
        return cls(
            state_dir=Path(state_dir).expanduser() if state_dir else default_user_config_dir() / "state",
            cache_enabled=_env_bool("BBG_CACHE", "BBG2PC_CACHE", default=True),
            guard_enabled=_env_bool("BBG_USAGE_GUARD", "BBG2PC_USAGE_GUARD", default=True),
            cache_ttl_seconds=_env_int("BBG_CACHE_TTL_SECONDS", "BBG2PC_CACHE_TTL_SECONDS", default=0),
            serve_stale_cache=_env_bool(
                "BBG2PC_SERVE_STALE_CACHE",
                "BBG_SERVE_STALE_CACHE",
                "BBG_CACHE_SERVE_STALE",
                default=False,
            ),
            workflow_block_seconds=max(
                0,
                _env_int(
                    "BBG_WORKFLOW_BLOCK_SECONDS",
                    "BBG2PC_WORKFLOW_BLOCK_SECONDS",
                    default=900,
                ),
            ),
        )

    @property
    def cache_dir(self) -> Path:
        return self.state_dir / "cache"

    @property
    def block_path(self) -> Path:
        return self.state_dir / "workflow_blocks.json"

    @property
    def ledger_path(self) -> Path:
        return self.state_dir / "usage.jsonl"


class GuardedBloombergClient:
    """Client wrapper that adds persistent cache, usage ledger, and workflow guards."""

    def __init__(
        self,
        client: Any,
        *,
        config: UsageGuardConfig | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._client = client
        self._config = config or UsageGuardConfig.from_env()
        self._clock = clock or time.time

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    @property
    def raw_client(self) -> Any:
        return self._client

    def bdp(
        self,
        securities: list[str],
        fields: list[str],
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any] | None:
        key = _request_key(
            "bdp",
            securities=list(securities),
            fields=list(fields),
            overrides=dict(overrides or {}),
        )
        self._raise_if_blocked("bdp", key)
        cache_key = _hash_payload(key)
        estimated_hits = len(securities) * len(fields)

        if not update and self._cache_enabled("bdp"):
            cached_entry = self._read_cache_entry(cache_key)
            if cached_entry is not _CACHE_MISS and self._cache_entry_is_usable(key, cached_entry):
                cached = cached_entry.get("payload") if isinstance(cached_entry, Mapping) else cached_entry
                self._write_ledger("bdp", key, estimated_hits=estimated_hits, cache_hit=True)
                return self._with_cache_metadata(
                    cached,
                    operation="bdp",
                    key=key,
                    estimated_hits=estimated_hits,
                    cache_hit=True,
                    cache_source="exact",
                    raw_complete=True,
                    cache_entry=cached_entry if isinstance(cached_entry, Mapping) else None,
                )
            cell_cache = self._read_bdp_cell_cache(securities, fields, overrides=dict(overrides or {}))
            if cell_cache is not None and self._cache_entry_is_usable(key, cell_cache[1]):
                cell_payload, cell_entry = cell_cache
                self._write_ledger("bdp", key, estimated_hits=estimated_hits, cache_hit=True)
                return self._with_cache_metadata(
                    cell_payload,
                    operation="bdp",
                    key=key,
                    estimated_hits=estimated_hits,
                    cache_hit=True,
                    cache_source="bdp_cell",
                    raw_complete=False,
                    cache_entry=cell_entry,
                )

        enforce_budget("bdp", key, estimated_units=estimated_hits, budget_confirm=budget_confirm)

        try:
            payload = self._client.bdp(
                securities,
                fields,
                overrides=overrides,
                timeout_seconds=timeout_seconds,
            )
        except Exception as exc:
            if contains_workflow_review(str(exc)):
                self._block_workflow("bdp", key, str(exc))
            raise

        if contains_workflow_review(payload):
            self._block_workflow("bdp", key, payload)

        if self._cache_enabled("bdp"):
            self._write_cache(cache_key, payload)
            self._write_bdp_cells(payload, fields=fields, overrides=dict(overrides or {}))
        self._write_ledger("bdp", key, estimated_hits=estimated_hits, cache_hit=False)
        return self._with_cache_metadata(
            payload,
            operation="bdp",
            key=key,
            estimated_hits=estimated_hits,
            cache_hit=False,
            cache_source="live",
            raw_complete=True,
        )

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
    ) -> dict[str, Any] | None:
        normalized_adjustment = normalize_historical_adjustment(adjustment)
        key = _request_key(
            "bdh",
            securities=list(securities),
            fields=list(fields),
            start_date=start_date,
            end_date=end_date,
            periodicity=periodicity,
            overrides=dict(overrides or {}),
            adjustment=normalized_adjustment,
        )
        self._raise_if_blocked("bdh", key)
        cache_key = _hash_payload(key)
        estimated_hits = len(securities) * len(fields) * estimate_date_rows(start_date, end_date, periodicity)

        if not update and self._cache_enabled("bdh"):
            cached_entry = self._read_cache_entry(cache_key)
            if cached_entry is not _CACHE_MISS and self._cache_entry_is_usable(key, cached_entry):
                cached = cached_entry.get("payload") if isinstance(cached_entry, Mapping) else cached_entry
                self._write_ledger("bdh", key, estimated_hits=estimated_hits, cache_hit=True)
                return self._with_cache_metadata(
                    cached,
                    operation="bdh",
                    key=key,
                    estimated_hits=estimated_hits,
                    cache_hit=True,
                    cache_source="exact",
                    raw_complete=True,
                    cache_entry=cached_entry if isinstance(cached_entry, Mapping) else None,
                )
            range_cache = self._read_bdh_range_cache(
                securities,
                fields,
                start_date=start_date,
                end_date=end_date,
                periodicity=periodicity,
                overrides=dict(overrides or {}),
                adjustment=normalized_adjustment,
            )
            if range_cache is not None and self._cache_entry_is_usable(key, range_cache[1]):
                range_payload, range_entry = range_cache
                self._write_ledger("bdh", key, estimated_hits=estimated_hits, cache_hit=True)
                return self._with_cache_metadata(
                    range_payload,
                    operation="bdh",
                    key=key,
                    estimated_hits=estimated_hits,
                    cache_hit=True,
                    cache_source="bdh_range",
                    raw_complete=False,
                    cache_entry=range_entry,
                )

        enforce_budget("bdh", key, estimated_units=estimated_hits, budget_confirm=budget_confirm)

        try:
            payload = self._client.bdh(
                securities,
                fields,
                start_date=start_date,
                end_date=end_date,
                periodicity=periodicity,
                overrides=overrides,
                adjustment=normalized_adjustment,
                timeout_seconds=timeout_seconds,
            )
        except Exception as exc:
            if contains_workflow_review(str(exc)):
                self._block_workflow("bdh", key, str(exc))
            raise

        if contains_workflow_review(payload):
            self._block_workflow("bdh", key, payload)

        if self._cache_enabled("bdh"):
            self._write_cache(cache_key, payload)
            self._write_bdh_ranges(
                payload,
                fields=fields,
                start_date=start_date,
                end_date=end_date,
                periodicity=periodicity,
                overrides=dict(overrides or {}),
                adjustment=normalized_adjustment,
            )
        self._write_ledger("bdh", key, estimated_hits=estimated_hits, cache_hit=False)
        return self._with_cache_metadata(
            payload,
            operation="bdh",
            key=key,
            estimated_hits=estimated_hits,
            cache_hit=False,
            cache_source="live",
            raw_complete=True,
        )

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
    ) -> dict[str, Any] | None:
        if adjustment is None:
            raise ValueError("price_history requires an explicit adjustment policy.")
        return self.bdh(
            securities,
            fields or ["PX_LAST"],
            start_date=start_date,
            end_date=end_date,
            periodicity=periodicity,
            overrides=overrides,
            adjustment=adjustment,
            timeout_seconds=timeout_seconds,
            update=update,
            budget_confirm=budget_confirm,
        )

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
    ) -> dict[str, Any] | None:
        return self.bdh(
            securities,
            [field],
            start_date=start_date,
            end_date=end_date,
            periodicity=periodicity,
            overrides=overrides,
            adjustment="raw",
            timeout_seconds=timeout_seconds,
            update=update,
            budget_confirm=budget_confirm,
        )

    def bds(
        self,
        securities: list[str],
        field: str,
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any] | None:
        key = _request_key("bds", securities=list(securities), field=field, overrides=dict(overrides or {}))
        self._raise_if_blocked("bds", key)
        cache_key = _hash_payload(key)
        estimated_hits = len(securities)

        if not update and self._cache_enabled("bds"):
            cached_entry = self._read_cache_entry(cache_key)
            if cached_entry is not _CACHE_MISS and self._cache_entry_is_usable(key, cached_entry):
                cached = cached_entry.get("payload") if isinstance(cached_entry, Mapping) else cached_entry
                self._write_ledger("bds", key, estimated_hits=estimated_hits, cache_hit=True)
                return self._with_cache_metadata(
                    cached,
                    operation="bds",
                    key=key,
                    estimated_hits=estimated_hits,
                    cache_hit=True,
                    cache_source="exact",
                    raw_complete=True,
                    cache_entry=cached_entry if isinstance(cached_entry, Mapping) else None,
                )
            snapshot_cache = self._read_bds_snapshot_cache(securities, field, overrides=dict(overrides or {}))
            if snapshot_cache is not None and self._cache_entry_is_usable(key, snapshot_cache[1]):
                snapshot_payload, snapshot_entry = snapshot_cache
                self._write_ledger("bds", key, estimated_hits=estimated_hits, cache_hit=True)
                return self._with_cache_metadata(
                    snapshot_payload,
                    operation="bds",
                    key=key,
                    estimated_hits=estimated_hits,
                    cache_hit=True,
                    cache_source="bds_snapshot",
                    raw_complete=False,
                    cache_entry=snapshot_entry,
                )

        enforce_budget("bds", key, estimated_units=estimated_hits, budget_confirm=budget_confirm)

        try:
            payload = self._client.bds(securities, field, overrides=overrides, timeout_seconds=timeout_seconds)
        except Exception as exc:
            if contains_workflow_review(str(exc)):
                self._block_workflow("bds", key, str(exc))
            raise

        if contains_workflow_review(payload):
            self._block_workflow("bds", key, payload)

        if self._cache_enabled("bds"):
            self._write_cache(cache_key, payload)
            self._write_bds_snapshots(payload, field=field, overrides=dict(overrides or {}))
        self._write_ledger("bds", key, estimated_hits=estimated_hits, cache_hit=False)
        return self._with_cache_metadata(
            payload,
            operation="bds",
            key=key,
            estimated_hits=estimated_hits,
            cache_hit=False,
            cache_source="live",
            raw_complete=True,
        )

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
    ) -> dict[str, Any] | None:
        key = _request_key(
            "intraday_bars",
            security=security,
            start_datetime=start_datetime,
            end_datetime=end_datetime,
            event_type=event_type,
            interval=int(interval),
            gap_fill_initial_bar=bool(gap_fill_initial_bar),
        )
        return self._call_json(
            "intraday_bars",
            key,
            lambda: self._client.intraday_bars(
                security=security,
                start_datetime=start_datetime,
                end_datetime=end_datetime,
                event_type=event_type,
                interval=interval,
                gap_fill_initial_bar=gap_fill_initial_bar,
                timeout_seconds=timeout_seconds,
            ),
            estimated_hits=1,
            update=update,
            budget_confirm=budget_confirm,
        )

    def intraday_ticks(
        self,
        security: str,
        event_types: list[str],
        start_datetime: str,
        end_datetime: str,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
        **flags: Any,
    ) -> dict[str, Any] | None:
        key = _request_key(
            "intraday_ticks",
            security=security,
            event_types=list(event_types),
            start_datetime=start_datetime,
            end_datetime=end_datetime,
            flags=dict(flags),
        )
        return self._call_json(
            "intraday_ticks",
            key,
            lambda: self._client.intraday_ticks(
                security=security,
                event_types=event_types,
                start_datetime=start_datetime,
                end_datetime=end_datetime,
                timeout_seconds=timeout_seconds,
                **flags,
            ),
            estimated_hits=len(event_types),
            update=update,
            budget_confirm=budget_confirm,
        )

    def index_members(
        self,
        securities: list[str],
        field: str = "INDX_MEMBERS",
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any] | None:
        key = _request_key("index_members", securities=list(securities), field=field, overrides=dict(overrides or {}))
        return self._call_json(
            "index_members",
            key,
            lambda: self._client.index_members(
                securities,
                field=field,
                overrides=overrides,
                timeout_seconds=timeout_seconds,
            ),
            estimated_hits=len(securities),
            update=update,
            budget_confirm=budget_confirm,
        )

    def etf_holdings(
        self,
        securities: list[str],
        field: str = "ETF_UNDL_HOLDINGS",
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any] | None:
        key = _request_key("etf_holdings", securities=list(securities), field=field, overrides=dict(overrides or {}))
        return self._call_json(
            "etf_holdings",
            key,
            lambda: self._client.etf_holdings(
                securities,
                field=field,
                overrides=overrides,
                timeout_seconds=timeout_seconds,
            ),
            estimated_hits=len(securities),
            update=update,
            budget_confirm=budget_confirm,
        )

    def chain(
        self,
        securities: list[str],
        field: str = "CHAIN_TICKERS",
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any] | None:
        key = _request_key("chain", securities=list(securities), field=field, overrides=dict(overrides or {}))
        return self._call_json(
            "chain",
            key,
            lambda: self._client.chain(securities, field=field, overrides=overrides, timeout_seconds=timeout_seconds),
            estimated_hits=len(securities),
            update=update,
            budget_confirm=budget_confirm,
        )

    def bond_analytics(
        self,
        securities: list[str],
        fields: list[str] | None = None,
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any] | None:
        key = _request_key(
            "bond_analytics",
            securities=list(securities),
            fields=list(fields or []),
            overrides=dict(overrides or {}),
        )
        return self._call_json(
            "bond_analytics",
            key,
            lambda: self._client.bond_analytics(
                securities,
                fields=fields,
                overrides=overrides,
                timeout_seconds=timeout_seconds,
            ),
            estimated_hits=max(1, len(securities) * len(fields or [None])),
            update=update,
            budget_confirm=budget_confirm,
        )

    def request(
        self,
        service: str,
        request_type: str,
        payload: Mapping[str, Any],
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any] | None:
        key = _request_key("request", service=service, request_type=request_type, payload=dict(payload))
        return self._call_json(
            "request",
            key,
            lambda: self._client.request(
                service=service,
                request_type=request_type,
                payload=payload,
                timeout_seconds=timeout_seconds,
            ),
            estimated_hits=_estimate_payload_hits(payload),
            update=update,
            budget_confirm=budget_confirm,
        )

    def services(self, update: bool = False) -> dict[str, Any] | None:
        key = _request_key("services")
        return self._call_json(
            "services",
            key,
            lambda: self._client.services(),
            estimated_hits=0,
            update=update,
        )

    def capabilities(
        self,
        service: str | None = None,
        services: list[str] | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
    ) -> dict[str, Any] | None:
        key = _request_key("capabilities", service=service or "", services=list(services or []))
        return self._call_json(
            "capabilities",
            key,
            lambda: self._client.capabilities(service=service, services=services, timeout_seconds=timeout_seconds),
            estimated_hits=0,
            update=update,
        )

    def schema(
        self,
        service: str,
        request_type: str | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
    ) -> dict[str, Any] | None:
        key = _request_key("schema", service=service, request_type=request_type or "")
        return self._call_json(
            "schema",
            key,
            lambda: self._client.schema(service, request_type=request_type, timeout_seconds=timeout_seconds),
            estimated_hits=0,
            update=update,
        )

    def request_template(
        self,
        service: str,
        request_type: str,
        include_optional: bool = False,
        timeout_seconds: int | None = None,
        update: bool = False,
    ) -> dict[str, Any] | None:
        key = _request_key(
            "template",
            service=service,
            request_type=request_type,
            include_optional=bool(include_optional),
        )
        return self._call_json(
            "template",
            key,
            lambda: self._client.request_template(
                service=service,
                request_type=request_type,
                include_optional=include_optional,
                timeout_seconds=timeout_seconds,
            ),
            estimated_hits=0,
            update=update,
        )

    def field_search(
        self,
        query: str,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any] | None:
        return self.request(
            service="//blp/apiflds",
            request_type="FieldSearchRequest",
            payload={"searchSpec": str(query)},
            timeout_seconds=timeout_seconds,
            update=update,
            budget_confirm=budget_confirm,
        )

    def field_info(
        self,
        fields: list[str],
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any] | None:
        return self.request(
            service="//blp/apiflds",
            request_type="FieldInfoRequest",
            payload={"id": list(fields)},
            timeout_seconds=timeout_seconds,
            update=update,
            budget_confirm=budget_confirm,
        )

    def instrument_lookup(
        self,
        query: str,
        yellow_key_filter: str | None = None,
        max_results: int | None = None,
        timeout_seconds: int | None = None,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {"query": str(query)}
        if yellow_key_filter:
            payload["yellowKeyFilter"] = str(yellow_key_filter)
        if max_results is not None:
            payload["maxResults"] = int(max_results)
        return self.request(
            service="//blp/instruments",
            request_type="instrumentListRequest",
            payload=payload,
            timeout_seconds=timeout_seconds,
            update=update,
            budget_confirm=budget_confirm,
        )

    def cache_preflight(
        self,
        operation: str,
        payload: Mapping[str, Any] | None = None,
        *,
        estimated_units: int | None = None,
    ) -> dict[str, Any]:
        """Estimate guard/cache behavior without sending a Bloomberg request."""

        normalized_operation = normalize_operation_name(operation)
        if not normalized_operation:
            raise ValueError("operation is required.")
        request_payload = dict(payload or {})
        key = _preflight_request_key(normalized_operation, request_payload)
        estimate = (
            max(0, int(estimated_units))
            if estimated_units is not None
            else estimate_operation_units(normalized_operation, request_payload)
        )
        cache_key = _hash_payload(key)
        cache_entry = self._read_cache_entry(cache_key) if self._cache_enabled(normalized_operation) else _CACHE_MISS
        exact_hit = cache_entry is not _CACHE_MISS
        exact_usable = bool(exact_hit and self._cache_entry_is_usable(key, cache_entry))
        synthetic_lookup = None if exact_usable else self._synthetic_cache_lookup(normalized_operation, request_payload)
        synthetic_source = synthetic_lookup[0] if synthetic_lookup is not None else None
        synthetic_entry = synthetic_lookup[1] if synthetic_lookup is not None else None
        synthetic_usable = bool(synthetic_entry is not None and self._cache_entry_is_usable(key, synthetic_entry))
        if exact_usable and isinstance(cache_entry, Mapping):
            hit_entry = cache_entry
        elif synthetic_entry is not None:
            hit_entry = synthetic_entry
        elif isinstance(cache_entry, Mapping):
            hit_entry = cache_entry
        else:
            hit_entry = None
        any_hit = exact_hit or synthetic_entry is not None
        freshness = freshness_policy_for_request(key)
        freshness_state = _freshness_state(
            freshness,
            hit_entry if isinstance(hit_entry, Mapping) else None,
            now=self._clock(),
            cache_hit=any_hit,
            serve_stale_cache=self._config.serve_stale_cache,
        )
        usable_hit = exact_usable or synthetic_usable

        budget_config = BudgetConfig.from_env()
        budget_limit = int(budget_config.max_request_units)
        confirm_token = confirmation_token(normalized_operation, key, estimate, budget_limit)
        would_block = bool(budget_config.enabled and estimate > budget_limit)
        return {
            "status": "success",
            "operation": "cache_preflight",
            "schema_version": "bbg2pc.cache_preflight.v1",
            "target_operation": normalized_operation,
            "request_hash": cache_key,
            "estimated_units": estimate,
            "cache": {
                "enabled": self._cache_enabled(normalized_operation),
                "exact_hit": exact_hit,
                "synthetic_hit": synthetic_source is not None,
                "synthetic_source": synthetic_source,
                "raw_complete": exact_usable,
                "usable_hit": usable_hit,
                "serve_stale_cache": bool(self._config.serve_stale_cache),
                "freshness": freshness,
                **freshness_state,
                **_cache_entry_times(hit_entry if isinstance(hit_entry, Mapping) else None),
            },
            "budget": {
                "enabled": bool(budget_config.enabled),
                "limit": budget_limit,
                "would_block": would_block,
                "confirm_token": confirm_token if would_block else None,
            },
            "send_to_bloomberg": not usable_hit,
            "note": "Preflight uses local cache/ledger metadata only and does not contact Bloomberg.",
        }

    def usage_summary(self, *, limit: int = 200) -> dict[str, Any]:
        records = _read_recent_ledger_records(self._config.ledger_path, limit=max(1, min(int(limit), 10000)))
        by_operation: dict[str, dict[str, Any]] = {}
        total_units = 0
        cache_hits = 0
        blocked = 0
        for record in records:
            operation = str(record.get("operation") or "unknown")
            item = by_operation.setdefault(
                operation,
                {"count": 0, "estimated_units": 0, "cache_hits": 0, "blocked": 0},
            )
            units = max(0, _positive_int_or_zero(record.get("estimated_hits")))
            item["count"] += 1
            item["estimated_units"] += units
            total_units += units
            if record.get("cache_hit"):
                item["cache_hits"] += 1
                cache_hits += 1
            if record.get("blocked"):
                item["blocked"] += 1
                blocked += 1
        active_blocks = [
            {**dict(block), "request_hash": request_hash, "expires_at": _format_epoch(float(block.get("expires_at") or 0))}
            for request_hash, block in self._read_blocks().items()
            if isinstance(block, Mapping) and float(block.get("expires_at") or 0) > self._clock()
        ]
        return {
            "status": "success",
            "operation": "usage_summary",
            "schema_version": "bbg2pc.usage_summary.v1",
            "ledger_path": str(self._config.ledger_path),
            "record_count": len(records),
            "estimated_units": total_units,
            "cache_hits": cache_hits,
            "cache_hit_ratio": (cache_hits / len(records)) if records else None,
            "blocked_count": blocked,
            "by_operation": by_operation,
            "active_workflow_blocks": active_blocks,
        }

    def stream_mktdata(
        self,
        securities: list[str],
        fields: list[str],
        options: list[str] | None = None,
        max_events: int = 10,
        timeout_seconds: int = 30,
        budget_confirm: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        key = _request_key(
            "stream_mktdata",
            securities=list(securities),
            fields=list(fields),
            options=list(options or ["interval=1"]),
        )
        self._raise_if_blocked("stream_mktdata", key)
        estimated_hits = len(securities) * len(fields) * max(1, int(max_events))
        enforce_budget("stream_mktdata", key, estimated_units=estimated_hits, budget_confirm=budget_confirm)
        self._write_ledger("stream_mktdata", key, estimated_hits=estimated_hits, cache_hit=False)
        for event in self._client.stream_mktdata(
            securities,
            fields,
            options=options,
            max_events=max_events,
            timeout_seconds=timeout_seconds,
        ):
            if contains_workflow_review(event):
                self._block_workflow("stream_mktdata", key, event)
            yield event

    def subscribe(
        self,
        securities: list[str],
        fields: list[str],
        service: str = "//blp/mktdata",
        options: list[str] | None = None,
        max_events: int = 10,
        timeout_seconds: int = 30,
        budget_confirm: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        key = _request_key(
            "subscribe",
            service=service,
            securities=list(securities),
            fields=list(fields),
            options=list(options or ["interval=1"]),
        )
        self._raise_if_blocked("subscribe", key)
        estimated_hits = len(securities) * len(fields) * max(1, int(max_events))
        enforce_budget("subscribe", key, estimated_units=estimated_hits, budget_confirm=budget_confirm)
        self._write_ledger("subscribe", key, estimated_hits=estimated_hits, cache_hit=False)
        for event in self._client.subscribe(
            securities,
            fields,
            service=service,
            options=options,
            max_events=max_events,
            timeout_seconds=timeout_seconds,
        ):
            if contains_workflow_review(event):
                self._block_workflow("subscribe", key, event)
            yield event

    def _call_json(
        self,
        operation: str,
        key: Mapping[str, Any],
        call: Callable[[], dict[str, Any] | None],
        *,
        estimated_hits: int,
        cacheable: bool = True,
        update: bool = False,
        budget_confirm: str | None = None,
    ) -> dict[str, Any] | None:
        self._raise_if_blocked(operation, key)
        cache_key = _hash_payload(key)
        if not update and cacheable and self._cache_enabled(operation):
            cached_entry = self._read_cache_entry(cache_key)
            if cached_entry is not _CACHE_MISS and self._cache_entry_is_usable(key, cached_entry):
                cached = cached_entry.get("payload") if isinstance(cached_entry, Mapping) else cached_entry
                self._write_ledger(operation, key, estimated_hits=estimated_hits, cache_hit=True)
                return self._with_cache_metadata(
                    cached,
                    operation=operation,
                    key=key,
                    estimated_hits=estimated_hits,
                    cache_hit=True,
                    cache_source="exact",
                    raw_complete=True,
                    cache_entry=cached_entry if isinstance(cached_entry, Mapping) else None,
                )

        enforce_budget(operation, key, estimated_units=estimated_hits, budget_confirm=budget_confirm)

        try:
            payload = call()
        except Exception as exc:
            if contains_workflow_review(str(exc)):
                self._block_workflow(operation, key, str(exc))
            raise

        if contains_workflow_review(payload):
            self._block_workflow(operation, key, payload)

        if cacheable and self._cache_enabled(operation):
            self._write_cache(cache_key, payload)
        self._write_ledger(operation, key, estimated_hits=estimated_hits, cache_hit=False)
        return self._with_cache_metadata(
            payload,
            operation=operation,
            key=key,
            estimated_hits=estimated_hits,
            cache_hit=False,
            cache_source="live",
            raw_complete=True,
        )

    def _cache_enabled(self, operation: str) -> bool:
        return (
            operation in CACHEABLE_OPERATIONS
            and self._config.cache_enabled
        )

    def _synthetic_cache_lookup(self, operation: str, payload: Mapping[str, Any]) -> tuple[str, Mapping[str, Any]] | None:
        try:
            if operation == "bdp":
                candidate = self._read_bdp_cell_cache(
                    _string_list_payload(payload.get("securities")),
                    _string_list_payload(payload.get("fields")),
                    overrides=_mapping_payload(payload.get("overrides")),
                )
                return ("bdp_cell", candidate[1]) if candidate is not None else None
            if operation == "bdh":
                candidate = self._read_bdh_range_cache(
                    _string_list_payload(payload.get("securities")),
                    _string_list_payload(payload.get("fields")),
                    start_date=str(payload.get("start_date") or ""),
                    end_date=str(payload.get("end_date") or ""),
                    periodicity=str(payload.get("periodicity") or "DAILY"),
                    overrides=_mapping_payload(payload.get("overrides")),
                    adjustment=normalize_historical_adjustment(payload.get("adjustment")),
                )
                return ("bdh_range", candidate[1]) if candidate is not None else None
            if operation == "bds":
                candidate = self._read_bds_snapshot_cache(
                    _string_list_payload(payload.get("securities")),
                    str(payload.get("field") or ""),
                    overrides=_mapping_payload(payload.get("overrides")),
                )
                return ("bds_snapshot", candidate[1]) if candidate is not None else None
        except (TypeError, ValueError):
            return None
        return None

    def _cache_entry_is_usable(self, key: Mapping[str, Any], cache_entry: Any) -> bool:
        if not isinstance(cache_entry, Mapping):
            return False
        state = _freshness_state(
            freshness_policy_for_request(key),
            cache_entry,
            now=self._clock(),
            cache_hit=True,
            serve_stale_cache=self._config.serve_stale_cache,
        )
        fresh = state.get("fresh")
        if fresh is True:
            return True
        return bool(self._config.serve_stale_cache)

    def _raise_if_blocked(self, operation: str, key: Mapping[str, Any]) -> None:
        if operation not in GUARDED_OPERATIONS or not self._config.guard_enabled:
            return
        blocks = self._read_blocks()
        request_hash = _hash_payload(key)
        block = blocks.get(request_hash)
        if not isinstance(block, Mapping):
            return
        expires_at = float(block.get("expires_at") or 0)
        if expires_at <= self._clock():
            self._remove_block(request_hash, blocks)
            return
        expires_text = _format_epoch(expires_at)
        self._write_ledger(operation, key, estimated_hits=0, cache_hit=False, blocked=True)
        raise BloombergUsageGuardBlockedError(
            f"Bloomberg workflow review guard is active for this {operation} request until {expires_text}. "
            "Wait, change the request, or set BBG_USAGE_GUARD=0 to bypass the local guard."
        )

    def _block_workflow(self, operation: str, key: Mapping[str, Any], evidence: Any) -> None:
        if not self._config.guard_enabled or self._config.workflow_block_seconds <= 0:
            raise BloombergWorkflowReviewError(_workflow_message(operation, None))
        request_hash = _hash_payload(key)
        expires_at = self._clock() + self._config.workflow_block_seconds
        blocks = self._read_blocks()
        blocks[request_hash] = {
            "operation": operation,
            "expires_at": expires_at,
            "summary": _summarize_key(key),
            "reason": _compact_reason(evidence),
        }
        self._write_blocks(blocks)
        self._write_ledger(operation, key, estimated_hits=0, cache_hit=False, blocked=True)
        raise BloombergWorkflowReviewError(_workflow_message(operation, expires_at))

    def _read_cache_entry(self, cache_key: str) -> Any:
        path = self._config.cache_dir / f"{cache_key}.json"
        try:
            envelope = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return _CACHE_MISS
        if not isinstance(envelope, Mapping):
            return _CACHE_MISS
        expires_at_value = envelope.get("expires_at")
        expires_at = float(expires_at_value or 0)
        if expires_at_value and expires_at <= self._clock():
            try:
                path.unlink()
            except OSError:
                pass
            return _CACHE_MISS
        return envelope

    def _write_cache(self, cache_key: str, payload: Any) -> None:
        envelope = {
            "created_at": self._clock(),
            "expires_at": (
                self._clock() + self._config.cache_ttl_seconds
                if self._config.cache_ttl_seconds > 0
                else None
            ),
            "payload": payload,
        }
        self._write_json(self._config.cache_dir / f"{cache_key}.json", envelope)

    def _with_cache_metadata(
        self,
        payload: Any,
        *,
        operation: str,
        key: Mapping[str, Any],
        estimated_hits: int,
        cache_hit: bool,
        cache_source: str,
        raw_complete: bool,
        cache_entry: Mapping[str, Any] | None = None,
    ) -> Any:
        if not isinstance(payload, Mapping):
            return payload
        metadata: dict[str, Any] = {
            "enabled": self._cache_enabled(operation),
            "hit": bool(cache_hit),
            "source": cache_source,
            "raw_complete": bool(raw_complete),
            "request_hash": _hash_payload(key),
            "estimated_units": max(0, int(estimated_hits)),
            "estimated_units_saved": max(0, int(estimated_hits)) if cache_hit else 0,
            "freshness": freshness_policy_for_request(key),
        }
        if cache_entry is not None:
            created_at = cache_entry.get("created_at")
            expires_at = cache_entry.get("expires_at")
            if created_at is not None:
                metadata["created_at"] = _format_epoch(float(created_at))
            if expires_at is not None:
                metadata["expires_at"] = _format_epoch(float(expires_at))
            metadata.update(
                _freshness_state(
                    metadata["freshness"],
                    cache_entry,
                    now=self._clock(),
                    cache_hit=cache_hit,
                    serve_stale_cache=self._config.serve_stale_cache,
                )
            )
        elif not cache_hit:
            metadata["fresh"] = True
            metadata["stale_hit_served"] = False
        metadata["serve_stale_cache"] = bool(self._config.serve_stale_cache)
        updated = dict(payload)
        updated["bbg2pc_cache"] = metadata
        return updated

    def _read_bdp_cell_cache(
        self,
        securities: list[str],
        fields: list[str],
        *,
        overrides: Mapping[str, Any],
    ) -> tuple[dict[str, Any], Mapping[str, Any]] | None:
        cells: dict[tuple[str, str], Any] = {}
        entries: list[Mapping[str, Any]] = []
        for security in securities:
            for field in fields:
                entry = self._read_cache_entry(_bdp_cell_hash(security, field, overrides))
                if not isinstance(entry, Mapping):
                    return None
                cached = entry.get("payload")
                if not isinstance(cached, Mapping):
                    return None
                cells[(security, field)] = cached.get("value")
                entries.append(entry)
        payload = _synthesize_bdp_payload(securities, fields, cells)
        return payload, _combine_cache_entries(entries, payload=payload)

    def _read_bdp_cell_payload(
        self,
        securities: list[str],
        fields: list[str],
        *,
        overrides: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        cache = self._read_bdp_cell_cache(securities, fields, overrides=overrides)
        return cache[0] if cache is not None else None

    def _write_bdp_cells(self, payload: Any, *, fields: list[str], overrides: Mapping[str, Any]) -> None:
        for security, field_values in _extract_bdp_field_values(payload):
            if not isinstance(security, str) or not security:
                continue
            for field in fields:
                if field in field_values:
                    self._write_cache(
                        _bdp_cell_hash(security, field, overrides),
                        {
                            "operation": "bdp_cell",
                            "security": security,
                            "field": field,
                            "value": field_values[field],
                        },
                    )

    def _read_bds_snapshot_cache(
        self,
        securities: list[str],
        field: str,
        *,
        overrides: Mapping[str, Any],
    ) -> tuple[dict[str, Any], Mapping[str, Any]] | None:
        snapshots: dict[str, Any] = {}
        entries: list[Mapping[str, Any]] = []
        for security in securities:
            entry = self._read_cache_entry(_bds_snapshot_hash(security, field, overrides))
            if not isinstance(entry, Mapping):
                return None
            cached = entry.get("payload")
            if not isinstance(cached, Mapping):
                return None
            snapshots[security] = cached.get("rows")
            entries.append(entry)
        payload = _synthesize_bds_payload(securities, field, snapshots)
        return payload, _combine_cache_entries(entries, payload=payload)

    def _read_bds_snapshot_payload(
        self,
        securities: list[str],
        field: str,
        *,
        overrides: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        cache = self._read_bds_snapshot_cache(securities, field, overrides=overrides)
        return cache[0] if cache is not None else None

    def _write_bds_snapshots(self, payload: Any, *, field: str, overrides: Mapping[str, Any]) -> None:
        for security, rows in _extract_bds_rows(payload, field):
            if not isinstance(security, str) or not security:
                continue
            self._write_cache(
                _bds_snapshot_hash(security, field, overrides),
                {
                    "operation": "bds_snapshot",
                    "security": security,
                    "field": field,
                    "rows": rows,
                },
            )

    def _read_bdh_range_cache(
        self,
        securities: list[str],
        fields: list[str],
        *,
        start_date: str,
        end_date: str,
        periodicity: str,
        overrides: Mapping[str, Any],
        adjustment: str | None,
    ) -> tuple[dict[str, Any], Mapping[str, Any]] | None:
        results: list[dict[str, Any]] = []
        entries: list[Mapping[str, Any]] = []
        for security in securities:
            entry = self._read_cache_entry(_bdh_range_hash(security, fields, periodicity, overrides, adjustment))
            if not isinstance(entry, Mapping):
                return None
            cached = entry.get("payload")
            if not isinstance(cached, Mapping):
                return None
            coverage_start = str(cached.get("coverage_start") or "")
            coverage_end = str(cached.get("coverage_end") or "")
            if not _date_range_covers(coverage_start, coverage_end, start_date, end_date):
                return None
            rows = cached.get("rows")
            if not isinstance(rows, list):
                return None
            results.append(
                {
                    "security": security,
                    "rows": _filter_rows_by_date(rows, start_date, end_date),
                    "field_exceptions": [],
                    "security_error": None,
                }
            )
            entries.append(entry)
        payload = {
            "status": "success",
            "operation": "bdh",
            "results": results,
            "response_errors": [],
        }
        metadata = _bdh_adjustment_metadata(adjustment)
        if metadata is not None:
            payload["adjustment"] = metadata
        return payload, _combine_cache_entries(entries, payload=payload)

    def _read_bdh_range_payload(
        self,
        securities: list[str],
        fields: list[str],
        *,
        start_date: str,
        end_date: str,
        periodicity: str,
        overrides: Mapping[str, Any],
        adjustment: str | None,
    ) -> dict[str, Any] | None:
        cache = self._read_bdh_range_cache(
            securities,
            fields,
            start_date=start_date,
            end_date=end_date,
            periodicity=periodicity,
            overrides=overrides,
            adjustment=adjustment,
        )
        return cache[0] if cache is not None else None

    def _write_bdh_ranges(
        self,
        payload: Any,
        *,
        fields: list[str],
        start_date: str,
        end_date: str,
        periodicity: str,
        overrides: Mapping[str, Any],
        adjustment: str | None,
    ) -> None:
        for security, rows in _extract_bdh_rows(payload):
            if not isinstance(security, str) or not security:
                continue
            self._write_cache(
                _bdh_range_hash(security, fields, periodicity, overrides, adjustment),
                {
                    "operation": "bdh_range",
                    "security": security,
                    "fields": list(fields),
                    "periodicity": periodicity,
                    "adjustment": adjustment,
                    "adjustment_metadata": _bdh_adjustment_metadata(adjustment),
                    "coverage_start": start_date,
                    "coverage_end": end_date,
                    "rows": rows,
                },
            )

    def _read_blocks(self) -> dict[str, Any]:
        try:
            payload = json.loads(self._config.block_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        blocks = payload.get("blocks") if isinstance(payload, Mapping) else None
        return dict(blocks) if isinstance(blocks, Mapping) else {}

    def _write_blocks(self, blocks: Mapping[str, Any]) -> None:
        self._write_json(self._config.block_path, {"blocks": dict(blocks)})

    def _remove_block(self, request_hash: str, blocks: Mapping[str, Any]) -> None:
        updated = dict(blocks)
        updated.pop(request_hash, None)
        self._write_blocks(updated)

    def _write_ledger(
        self,
        operation: str,
        key: Mapping[str, Any],
        *,
        estimated_hits: int,
        cache_hit: bool,
        blocked: bool = False,
    ) -> None:
        record = {
            "ts": _format_epoch(self._clock()),
            "operation": operation,
            "request_hash": _hash_payload(key),
            "estimated_hits": max(0, int(estimated_hits)),
            "cache_hit": bool(cache_hit),
            "blocked": bool(blocked),
            "summary": _summarize_key(key),
        }
        try:
            self._config.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            with self._config.ledger_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, sort_keys=True, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass

    def _write_json(self, path: Path, payload: Mapping[str, Any]) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
            tmp_path.write_text(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str), encoding="utf-8")
            tmp_path.replace(path)
        except OSError:
            pass


_CACHE_MISS = object()


def contains_workflow_review(value: Any) -> bool:
    if isinstance(value, Mapping):
        upper_items = {
            str(key).lower(): str(item).upper()
            for key, item in value.items()
            if isinstance(item, (str, int, float, bool))
        }
        if upper_items.get("subcategory") == WORKFLOW_REVIEW_SUBCATEGORY:
            return True
        joined = " ".join(upper_items.values())
        if WORKFLOW_REVIEW_SUBCATEGORY in joined or "WORKFLOW REVIEW NEEDED" in joined:
            return True
        return any(contains_workflow_review(item) for item in value.values())
    if isinstance(value, (list, tuple, set)):
        return any(contains_workflow_review(item) for item in value)
    if isinstance(value, str):
        text = value.upper()
        return WORKFLOW_REVIEW_SUBCATEGORY in text or "WORKFLOW REVIEW NEEDED" in text
    return False


def _request_key(operation: str, **payload: Any) -> dict[str, Any]:
    return {"operation": operation, **payload}


def normalize_operation_name(operation: Any) -> str:
    text = str(operation or "").strip()
    if text.startswith("bbg_"):
        text = text[4:]
    aliases = {
        "request_template": "template",
        "price_history": "bdh",
        "total_return_history": "bdh",
    }
    return aliases.get(text, text)


def _preflight_request_key(operation: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    op = str(operation or "").strip()
    if op == "bdp":
        return _request_key(
            "bdp",
            securities=_string_list_payload(payload.get("securities")),
            fields=_string_list_payload(payload.get("fields")),
            overrides=_mapping_payload(payload.get("overrides")),
        )
    if op == "bdh":
        return _request_key(
            "bdh",
            securities=_string_list_payload(payload.get("securities")),
            fields=_string_list_payload(payload.get("fields")),
            start_date=str(payload.get("start_date") or ""),
            end_date=str(payload.get("end_date") or ""),
            periodicity=str(payload.get("periodicity") or "DAILY"),
            overrides=_mapping_payload(payload.get("overrides")),
            adjustment=normalize_historical_adjustment(payload.get("adjustment")),
        )
    if op in {"bds", "index_members", "etf_holdings", "chain"}:
        return _request_key(
            op,
            securities=_string_list_payload(payload.get("securities")),
            field=str(payload.get("field") or ""),
            overrides=_mapping_payload(payload.get("overrides")),
        )
    if op == "bond_analytics":
        return _request_key(
            "bond_analytics",
            securities=_string_list_payload(payload.get("securities")),
            fields=_string_list_payload(payload.get("fields")),
            overrides=_mapping_payload(payload.get("overrides")),
        )
    if op == "request":
        return _request_key(
            "request",
            service=str(payload.get("service") or ""),
            request_type=str(payload.get("request_type") or ""),
            payload=_mapping_payload(payload.get("payload")),
        )
    return _request_key(op, **dict(payload))


def _hash_payload(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(_json_safe(payload), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _json_safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in sorted(value.items(), key=lambda item: str(item[0]))}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, set):
        return [_json_safe(item) for item in sorted(value, key=str)]
    return value


def _summarize_key(key: Mapping[str, Any]) -> dict[str, Any]:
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


def _estimate_payload_hits(payload: Mapping[str, Any]) -> int:
    security_count = _max_count_for_keys(
        payload,
        {"security", "securities", "ticker", "tickers", "topic", "topics", "instrument", "instruments", "id", "ids"},
    )
    field_count = _max_count_for_keys(
        payload,
        {"field", "fields", "fieldid", "fieldids", "eventtype", "eventtypes", "event_type", "event_types"},
    )
    matrix_estimate = security_count * field_count
    recursive_estimate = _estimate_recursive_payload_units(payload)
    return max(1, matrix_estimate, recursive_estimate)


def estimate_operation_units(operation: str, payload: Mapping[str, Any]) -> int:
    op = str(operation or "").strip()
    if op == "bdp":
        return len(_string_list_payload(payload.get("securities"))) * len(_string_list_payload(payload.get("fields")))
    if op == "bdh":
        return (
            len(_string_list_payload(payload.get("securities")))
            * len(_string_list_payload(payload.get("fields")))
            * estimate_date_rows(str(payload.get("start_date") or ""), str(payload.get("end_date") or ""), str(payload.get("periodicity") or "DAILY"))
        )
    if op in {"bds", "index_members", "etf_holdings", "chain"}:
        return max(1, len(_string_list_payload(payload.get("securities"))))
    if op == "bond_analytics":
        return max(1, len(_string_list_payload(payload.get("securities"))) * len(_string_list_payload(payload.get("fields")) or [None]))
    if op in {"intraday_bars"}:
        return 1
    if op in {"intraday_ticks"}:
        return max(1, len(_string_list_payload(payload.get("event_types"))))
    if op in {"stream_mktdata", "subscribe"}:
        max_events = _positive_int_or_zero(payload.get("max_events")) or 1
        return max(
            1,
            len(_string_list_payload(payload.get("securities")))
            * len(_string_list_payload(payload.get("fields")))
            * max_events,
        )
    if op in {"request"}:
        raw_payload = payload.get("payload")
        return _estimate_payload_hits(raw_payload if isinstance(raw_payload, Mapping) else payload)
    if op in {"schema", "services", "capabilities", "template", "request_template"}:
        return 0
    return max(1, _estimate_payload_hits(payload))


def _string_list_payload(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if str(item)]
    return [str(value)] if str(value) else []


def _mapping_payload(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _cache_entry_times(entry: Mapping[str, Any] | None) -> dict[str, Any]:
    if entry is None:
        return {}
    metadata: dict[str, Any] = {}
    if entry.get("created_at") is not None:
        metadata["created_at"] = _format_epoch(float(entry["created_at"]))
    if entry.get("expires_at") is not None:
        metadata["expires_at"] = _format_epoch(float(entry["expires_at"]))
    return metadata


def _combine_cache_entries(entries: list[Mapping[str, Any]], *, payload: Any) -> dict[str, Any]:
    combined: dict[str, Any] = {
        "payload": payload,
        "synthetic_component_count": len(entries),
    }
    created_at_values = [
        float(entry["created_at"])
        for entry in entries
        if entry.get("created_at") is not None
    ]
    expires_at_values = [
        float(entry["expires_at"])
        for entry in entries
        if entry.get("expires_at") is not None
    ]
    if created_at_values:
        combined["created_at"] = min(created_at_values)
    if expires_at_values:
        combined["expires_at"] = min(expires_at_values)
    return combined


def _freshness_state(
    policy: Mapping[str, Any],
    cache_entry: Mapping[str, Any] | None,
    *,
    now: float,
    cache_hit: bool,
    serve_stale_cache: bool = False,
) -> dict[str, Any]:
    if not cache_hit:
        return {"fresh": True, "stale_hit_served": False}
    if cache_entry is None or cache_entry.get("created_at") is None:
        return {"fresh": None, "stale_hit_served": False}
    created_at = float(cache_entry["created_at"])
    age_seconds = max(0, int(now - created_at))
    max_age_seconds = _positive_int_or_zero(policy.get("max_age_seconds"))
    fresh = max_age_seconds > 0 and age_seconds <= max_age_seconds
    return {
        "age_seconds": age_seconds,
        "fresh": fresh,
        "stale_hit_served": bool(not fresh and serve_stale_cache),
    }


def _read_recent_ledger_records(path: Path, *, limit: int) -> list[dict[str, Any]]:
    max_records = max(0, int(limit))
    if max_records == 0:
        return []
    recent: deque[dict[str, Any]] = deque(maxlen=max_records)
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(payload, dict):
                    recent.append(payload)
    except OSError:
        return []
    return list(recent)


def _max_count_for_keys(payload: Mapping[str, Any], names: set[str]) -> int:
    count = 1
    for key, value in payload.items():
        if str(key).lower() in names:
            count = max(count, _count_payload_items(value))
        if isinstance(value, Mapping):
            count = max(count, _max_count_for_keys(value, names))
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, Mapping):
                    count = max(count, _max_count_for_keys(item, names))
    return count


def _estimate_recursive_payload_units(value: Any) -> int:
    if isinstance(value, Mapping):
        total = 0
        for key, item in value.items():
            normalized_key = str(key).lower()
            if normalized_key in {"maxresults", "max_results", "limit", "count"}:
                total += _positive_int_or_zero(item)
            elif normalized_key in {
                "security",
                "securities",
                "ticker",
                "tickers",
                "topic",
                "topics",
                "instrument",
                "instruments",
                "id",
                "ids",
                "field",
                "fields",
                "fieldid",
                "fieldids",
                "eventtype",
                "eventtypes",
                "event_type",
                "event_types",
            }:
                total += _count_payload_items(item)
            else:
                total += _estimate_recursive_payload_units(item)
        return total
    if isinstance(value, list):
        nested = sum(_estimate_recursive_payload_units(item) for item in value)
        return max(len(value), nested)
    return 0


def _count_payload_items(value: Any) -> int:
    if isinstance(value, list):
        return max(1, len(value))
    if isinstance(value, tuple):
        return max(1, len(value))
    if isinstance(value, Mapping):
        return max(1, len(value))
    return 1 if value not in (None, "") else 0


def _positive_int_or_zero(value: Any) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, parsed)


def _bdp_cell_hash(security: str, field: str, overrides: Mapping[str, Any]) -> str:
    return _hash_payload(
        {
            "operation": "bdp_cell",
            "security": security,
            "field": field,
            "overrides": dict(overrides),
        }
    )


def _bds_snapshot_hash(security: str, field: str, overrides: Mapping[str, Any]) -> str:
    return _hash_payload(
        {
            "operation": "bds_snapshot",
            "security": security,
            "field": field,
            "overrides": dict(overrides),
        }
    )


def _bdh_range_hash(
    security: str,
    fields: list[str],
    periodicity: str,
    overrides: Mapping[str, Any],
    adjustment: str | None,
) -> str:
    return _hash_payload(
        {
            "operation": "bdh_range_v2",
            "security": security,
            "fields": sorted(str(field) for field in fields),
            "periodicity": str(periodicity or "DAILY").upper(),
            "overrides": dict(overrides),
            "adjustment": adjustment,
        }
    )


def _extract_bdp_field_values(payload: Any) -> list[tuple[str, dict[str, Any]]]:
    if not isinstance(payload, Mapping):
        return []

    results = payload.get("results")
    if isinstance(results, list):
        extracted: list[tuple[str, dict[str, Any]]] = []
        for item in results:
            if not isinstance(item, Mapping):
                continue
            if item.get("security_error") or item.get("field_exceptions"):
                continue
            security = str(item.get("security") or "")
            field_data = item.get("field_data")
            if isinstance(field_data, Mapping):
                extracted.append((security, dict(field_data)))
        return extracted

    extracted = []
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return extracted
    for message in messages:
        if not isinstance(message, Mapping):
            continue
        message_payload = message.get("payload")
        if not isinstance(message_payload, Mapping):
            continue
        security_data = message_payload.get("securityData")
        if not isinstance(security_data, list):
            continue
        for item in security_data:
            if not isinstance(item, Mapping):
                continue
            if item.get("securityError") or item.get("security_error") or item.get("fieldExceptions") or item.get("field_exceptions"):
                continue
            security = str(item.get("security") or "")
            field_data = item.get("fieldData") or item.get("field_data")
            if isinstance(field_data, Mapping):
                extracted.append((security, dict(field_data)))
    return extracted


def _synthesize_bdp_payload(
    securities: list[str],
    fields: list[str],
    cells: Mapping[tuple[str, str], Any],
) -> dict[str, Any]:
    security_data = []
    for index, security in enumerate(securities):
        security_data.append(
            {
                "security": security,
                "eidData": [],
                "fieldExceptions": [],
                "fieldData": {field: cells[(security, field)] for field in fields},
                "sequenceNumber": index,
            }
        )
    return {
        "service": "//blp/refdata",
        "requestType": "ReferenceDataRequest",
        "messages": [
            {
                "eventType": "RESPONSE",
                "messageType": "ReferenceDataResponse",
                "payload": {"securityData": security_data},
            }
        ],
    }


def _extract_bdh_rows(payload: Any) -> list[tuple[str, list[dict[str, Any]]]]:
    if not isinstance(payload, Mapping):
        return []

    results = payload.get("results")
    if isinstance(results, list):
        extracted: list[tuple[str, list[dict[str, Any]]]] = []
        for item in results:
            if not isinstance(item, Mapping):
                continue
            if item.get("security_error") or item.get("field_exceptions"):
                continue
            security = str(item.get("security") or "")
            rows = item.get("rows")
            if isinstance(rows, list):
                extracted.append((security, [dict(row) for row in rows if isinstance(row, Mapping)]))
        return extracted

    extracted = []
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return extracted
    for message in messages:
        if not isinstance(message, Mapping):
            continue
        message_payload = message.get("payload")
        if not isinstance(message_payload, Mapping):
            continue
        security_data = message_payload.get("securityData")
        items = security_data if isinstance(security_data, list) else [security_data]
        for item in items:
            if not isinstance(item, Mapping):
                continue
            if item.get("securityError") or item.get("security_error") or item.get("fieldExceptions") or item.get("field_exceptions"):
                continue
            security = str(item.get("security") or "")
            rows = item.get("fieldData") or item.get("field_data")
            if isinstance(rows, list):
                extracted.append((security, [dict(row) for row in rows if isinstance(row, Mapping)]))
    return extracted


def _date_range_covers(coverage_start: str, coverage_end: str, start_date: str, end_date: str) -> bool:
    try:
        return date.fromisoformat(coverage_start) <= date.fromisoformat(start_date) and date.fromisoformat(coverage_end) >= date.fromisoformat(end_date)
    except ValueError:
        return False


def _filter_rows_by_date(rows: list[Any], start_date: str, end_date: str) -> list[dict[str, Any]]:
    filtered: list[dict[str, Any]] = []
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
    except ValueError:
        return [dict(row) for row in rows if isinstance(row, Mapping)]
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        row_date = _row_date(row)
        if row_date is None or start <= row_date <= end:
            filtered.append(dict(row))
    return filtered


def _row_date(row: Mapping[str, Any]) -> date | None:
    value = row.get("date") or row.get("DATE")
    if value is None:
        return None
    text = str(value)
    if "T" in text:
        text = text.split("T", 1)[0]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _bdh_adjustment_metadata(adjustment: str | None) -> dict[str, Any]:
    if adjustment is None:
        return {
            "policy": "bloomberg_default_unspecified",
            "source": "HistoricalDataRequest",
            "request_elements": {},
            "schema_verified": False,
            "verification_method": "static_mapping_unverified",
        }
    flags: dict[str, Any]
    if adjustment == "raw":
        flags = {
            "adjustmentNormal": False,
            "adjustmentAbnormal": False,
            "adjustmentSplit": False,
            "adjustmentFollowDPDF": False,
        }
    elif adjustment == "split":
        flags = {
            "adjustmentNormal": False,
            "adjustmentAbnormal": False,
            "adjustmentSplit": True,
            "adjustmentFollowDPDF": False,
        }
    elif adjustment == "split_and_dividend":
        flags = {
            "adjustmentNormal": True,
            "adjustmentAbnormal": True,
            "adjustmentSplit": True,
            "adjustmentFollowDPDF": False,
        }
    elif adjustment == "terminal_default":
        flags = {"adjustmentFollowDPDF": True}
    else:
        flags = {}
    return {
        "policy": adjustment,
        "source": "HistoricalDataRequest",
        "request_elements": flags,
        "schema_verified": False,
        "verification_method": "static_mapping_unverified",
    }


def _extract_bds_rows(payload: Any, field: str) -> list[tuple[str, list[Any]]]:
    if not isinstance(payload, Mapping):
        return []

    results = payload.get("results")
    if isinstance(results, list):
        extracted: list[tuple[str, list[Any]]] = []
        for item in results:
            if not isinstance(item, Mapping):
                continue
            if item.get("security_error") or item.get("field_exceptions"):
                continue
            security = str(item.get("security") or "")
            rows = item.get("rows")
            extracted.append((security, list(rows) if isinstance(rows, list) else []))
        return extracted

    extracted = []
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return extracted
    for message in messages:
        if not isinstance(message, Mapping):
            continue
        message_payload = message.get("payload")
        if not isinstance(message_payload, Mapping):
            continue
        security_data = message_payload.get("securityData")
        if not isinstance(security_data, list):
            continue
        for item in security_data:
            if not isinstance(item, Mapping):
                continue
            if item.get("securityError") or item.get("security_error") or item.get("fieldExceptions") or item.get("field_exceptions"):
                continue
            security = str(item.get("security") or "")
            field_data = item.get("fieldData") or item.get("field_data")
            if not isinstance(field_data, Mapping):
                continue
            raw_rows = field_data.get(field)
            rows = raw_rows if isinstance(raw_rows, list) else ([] if raw_rows in (None, "") else [{"value": raw_rows}])
            extracted.append((security, list(rows)))
    return extracted


def _synthesize_bds_payload(
    securities: list[str],
    field: str,
    snapshots: Mapping[str, Any],
) -> dict[str, Any]:
    security_data = []
    for index, security in enumerate(securities):
        security_data.append(
            {
                "security": security,
                "eidData": [],
                "fieldExceptions": [],
                "fieldData": {field: list(snapshots.get(security) or [])},
                "sequenceNumber": index,
            }
        )
    return {
        "service": "//blp/refdata",
        "requestType": "ReferenceDataRequest",
        "messages": [
            {
                "eventType": "RESPONSE",
                "messageType": "ReferenceDataResponse",
                "payload": {"securityData": security_data},
            }
        ],
    }


def estimate_date_rows(start_date: str, end_date: str, periodicity: str = "DAILY") -> int:
    try:
        start = date.fromisoformat(str(start_date))
        end = date.fromisoformat(str(end_date))
    except ValueError:
        return 1
    days = max(1, (end - start).days + 1)
    periodicity_text = str(periodicity or "DAILY").upper()
    if periodicity_text.startswith("W"):
        return max(1, (days + 6) // 7)
    if periodicity_text.startswith("M"):
        return max(1, (days + 30) // 31)
    if periodicity_text.startswith("Q"):
        return max(1, (days + 91) // 92)
    if periodicity_text.startswith("Y") or periodicity_text.startswith("A"):
        return max(1, (days + 364) // 365)
    return days


def _compact_reason(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str) if not isinstance(value, str) else value
    text = " ".join(text.split())
    return text[:500]


def _workflow_message(operation: str, expires_at: float | None) -> str:
    suffix = f" Local retry guard expires at {_format_epoch(expires_at)}." if expires_at else ""
    return (
        f"Bloomberg returned WORKFLOW_REVIEW_NEEDED for {operation}. "
        "Stop retrying this request and contact Bloomberg Help Desk. "
        f"Full Name: {BLOOMBERG_HELPDESK_CONTACT['full_name']}; "
        f"Phone: {BLOOMBERG_HELPDESK_CONTACT['phone']}; "
        f"Corporate Email: {BLOOMBERG_HELPDESK_CONTACT['corporate_email']}; "
        f"Department and Position: {BLOOMBERG_HELPDESK_CONTACT['department_and_position']}."
        f"{suffix}"
    )


def _format_epoch(value: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(value))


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
