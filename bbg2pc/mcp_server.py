from __future__ import annotations

import hashlib
import json
import os
import sys
from collections.abc import Iterable, Mapping
from contextlib import nullcontext
from datetime import date, datetime, timezone
from typing import Any, Callable, Sequence
from urllib.error import HTTPError, URLError

from bbg2pc.cli_client import default_client_args, resolve_tunnel_config
from bbg2pc.client import BloombergApiError, BloombergHttpClient
from bbg2pc.capability_registry import capability_by_tool, capability_registry_payload
from bbg2pc.corporate_actions import compare_bdh_adjustment_payloads
from bbg2pc.envelope import error_envelope, success_envelope
from bbg2pc.history_checks import total_return_response_check
from bbg2pc.quota_guard import BloombergBudgetExceededError
from bbg2pc.records import apply_output_format
from bbg2pc.result_store import ResultStore, encode_json
from bbg2pc.runtime_capabilities import runtime_capabilities_payload
from bbg2pc.semantics import history_semantics_metadata, intraday_semantics_metadata, reference_semantics_metadata
from bbg2pc.tunnel import ensure_ssh_tunnel
from bbg2pc.usage_guard import (
    BLOOMBERG_HELPDESK_CONTACT,
    BLOOMBERG_WORKFLOW_REVIEW_HINT,
    GuardedBloombergClient,
    contains_workflow_review,
)
from bbg2pc.version import __version__


SERVER_NAME = "bbg-2pc"
SERVER_VERSION = __version__
SUPPORTED_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
LOCAL_HTTP_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}


class BloombergToolRunner:
    def __init__(self) -> None:
        self._args = default_client_args()
        self._tunnel_config = resolve_tunnel_config(self._args)
        self._tunnel_context: Any | None = None
        self._client: GuardedBloombergClient | None = None

    def close(self) -> None:
        try:
            if self._tunnel_context is not None:
                self._tunnel_context.__exit__(None, None, None)
        finally:
            self._tunnel_context = None
            self._client = None

    def _open_client(self) -> GuardedBloombergClient:
        if self._tunnel_config is not None:
            tunnel_context = ensure_ssh_tunnel(self._tunnel_config)
            tunnel_context.__enter__()
            base_url = self._tunnel_config.base_url
        else:
            tunnel_context = nullcontext(False)
            tunnel_context.__enter__()
            base_url = self._args.base_url

        self._tunnel_context = tunnel_context
        return GuardedBloombergClient(
            BloombergHttpClient(
                base_url=base_url,
                api_token=self._args.api_token,
                timeout_seconds=int(self._args.timeout),
            )
        )

    def client(self, *, require_healthy: bool = False) -> GuardedBloombergClient:
        if self._client is None:
            self._client = self._open_client()

        if require_healthy:
            health_error = self._health_check_error(self._client)
            if health_error is not None:
                self.rebuild_client()
                health_error = self._health_check_error(self._client)
                if health_error is not None:
                    self._raise_health_check_failed(health_error)
        return self._client

    def rebuild_client(self, *, require_healthy: bool = False) -> GuardedBloombergClient:
        self.close()
        return self.client(require_healthy=require_healthy)

    def _health_check_error(self, client: BloombergHttpClient) -> Exception | None:
        try:
            client.health()
        except Exception as exc:
            return exc
        return None

    def _raise_health_check_failed(self, exc: Exception) -> None:
        raise RuntimeError(f"Bloomberg bridge health check failed: {exc}") from exc

    def _is_recoverable_client_error(self, exc: Exception) -> bool:
        if isinstance(exc, HTTPError):
            return False
        return isinstance(exc, (ConnectionError, TimeoutError, URLError))

    def run_tool(self, name: str, arguments: Mapping[str, Any]) -> Any:
        if name == "bbg_result_get":
            return tool_result_get(None, arguments)

        handlers: dict[str, Callable[[BloombergHttpClient, Mapping[str, Any]], Any]] = {
            "bbg_health": tool_health,
            "bbg_runtime_capabilities": tool_runtime_capabilities,
            "bbg_tool_catalog": tool_tool_catalog,
            "bbg_coverage": tool_tool_catalog,
            "bbg_bdp": tool_bdp,
            "bbg_bdh": tool_bdh,
            "bbg_price_history": tool_price_history,
            "bbg_corporate_action_audit": tool_corporate_action_audit,
            "bbg_total_return_history": tool_total_return_history,
            "bbg_bds": tool_bds,
            "bbg_dividend": tool_dividend,
            "bbg_turnover": tool_turnover,
            "bbg_beqs": tool_beqs,
            "bbg_earning": tool_earning,
            "bbg_bsrch": tool_bsrch,
            "bbg_intraday_bars": tool_intraday_bars,
            "bbg_bdib": tool_intraday_bars,
            "bbg_intraday_ticks": tool_intraday_ticks,
            "bbg_bdtick": tool_intraday_ticks,
            "bbg_security_master": tool_security_master,
            "bbg_market_snapshot": tool_market_snapshot,
            "bbg_fx_snapshot": tool_fx_snapshot,
            "bbg_fx_history": tool_fx_history,
            "bbg_index_constituents": tool_index_constituents,
            "bbg_futures_contracts": tool_futures_contracts,
            "bbg_futures_chain": tool_futures_chain,
            "bbg_option_chain": tool_option_chain,
            "bbg_option_contract_snapshot": tool_option_contract_snapshot,
            "bbg_portfolio_data": tool_portfolio_data,
            "bbg_news_search": tool_news_search,
            "bbg_index_members": tool_index_members,
            "bbg_etf_holdings": tool_etf_holdings,
            "bbg_chain": tool_chain,
            "bbg_bond_terms": tool_bond_terms,
            "bbg_bond_cashflows": tool_bond_cashflows,
            "bbg_bond_analytics": tool_bond_analytics,
            "bbg_services": tool_services,
            "bbg_capabilities": tool_capabilities,
            "bbg_schema": tool_schema,
            "bbg_field_search": tool_field_search,
            "bbg_field_info": tool_field_info,
            "bbg_instrument_lookup": tool_instrument_lookup,
            "bbg_request_template": tool_request_template,
            "bbg_request_validate": tool_request_validate,
            "bbg_request": tool_request,
            "bbg_cache_preflight": tool_cache_preflight,
            "bbg_usage_summary": tool_usage_summary,
            "bbg_mktdata_status": tool_mktdata_status,
            "bbg_mktdata_reset": tool_mktdata_reset,
            "bbg_watch": tool_watch,
        }
        if name not in handlers:
            raise KeyError(f"Unknown tool: {name}")
        handler = handlers[name]
        client = self.client()
        try:
            return handler(client, arguments)
        except Exception as exc:
            if not self._is_recoverable_client_error(exc):
                raise
            client = self.rebuild_client()
            health_error = self._health_check_error(client)
            if health_error is not None:
                self._raise_health_check_failed(health_error)
            return handler(client, arguments)


class McpServer:
    def __init__(self, runner: BloombergToolRunner | None = None) -> None:
        self.runner = runner or BloombergToolRunner()

    def close(self) -> None:
        self.runner.close()

    def handle_message(self, message: Any) -> Any | None:
        if isinstance(message, list):
            responses = [response for item in message if (response := self.handle_message(item)) is not None]
            return responses or None
        if not isinstance(message, dict):
            return error_response(None, -32600, "Invalid request.")

        request_id = message.get("id")
        method = message.get("method")
        if not method:
            return error_response(request_id, -32600, "Missing method.")

        params_for_error: Mapping[str, Any] = message.get("params") if isinstance(message.get("params"), Mapping) else {}
        try:
            if method == "initialize":
                return result_response(request_id, self.initialize_result(message.get("params") or {}))
            if method == "ping":
                return result_response(request_id, {})
            if method == "tools/list":
                return result_response(request_id, {"tools": TOOLS})
            if method == "tools/call":
                return result_response(request_id, self.call_tool(message.get("params") or {}))
            if method.startswith("notifications/"):
                return None
            return error_response(request_id, -32601, f"Method not found: {method}")
        except KeyError as exc:
            return error_response(request_id, -32602, str(exc))
        except Exception as exc:
            if method == "tools/call":
                return result_response(request_id, tool_error_from_exception(exc, params=params_for_error))
            return error_response(request_id, -32000, str(exc))

    def initialize_result(self, params: Mapping[str, Any]) -> dict[str, Any]:
        requested = str(params.get("protocolVersion") or "")
        protocol_version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
        return {
            "protocolVersion": protocol_version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": mcp_instructions(),
        }

    def call_tool(self, params: Mapping[str, Any]) -> dict[str, Any]:
        name = require_str(params, "name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, Mapping):
            raise ValueError("Tool arguments must be an object.")
        payload = self.runner.run_tool(name, arguments)
        response_mode = str(arguments.get("response_mode") or ("inline" if name == "bbg_result_get" else "auto"))
        response_format = str(arguments.get("response_format") or "legacy")
        output_format = str(arguments.get("output_format") or "raw")
        return tool_result(
            payload,
            response_mode=response_mode,
            response_format=response_format,
            output_format=output_format,
            tool_name=name,
        )


def run_stdio(server: McpServer | None = None) -> int:
    active_server = server or McpServer()
    try:
        for line in sys.stdin:
            text = line.strip()
            if not text:
                continue
            try:
                message = json.loads(text)
            except json.JSONDecodeError as exc:
                write_message(error_response(None, -32700, f"Parse error: {exc.msg}"))
                continue

            response = active_server.handle_message(message)
            if response is not None:
                write_message(response)
    finally:
        active_server.close()
    return 0


def run_with_options(*, profile: str = "", client_env: str = "", server: McpServer | None = None) -> int:
    if profile:
        os.environ["BBG_PROFILE"] = profile
    if client_env:
        os.environ["BBG_CLIENT_ENV"] = client_env
    return run_stdio(server)


def run_streamable_http_with_options(
    *,
    profile: str = "",
    client_env: str = "",
    host: str = "127.0.0.1",
    port: int = 8000,
    path: str = "/mcp",
    stateless_http: bool = True,
    json_response: bool = True,
    allow_remote_bind: bool = False,
    allowed_hosts: Sequence[str] | None = None,
    allowed_origins: Sequence[str] | None = None,
    runner: BloombergToolRunner | None = None,
) -> int:
    if profile:
        os.environ["BBG_PROFILE"] = profile
    if client_env:
        os.environ["BBG_CLIENT_ENV"] = client_env
    os.environ["BBG2PC_MCP_TRANSPORT"] = "mcp_streamable_http"

    server, close = build_streamable_http_server(
        host=host,
        port=port,
        path=path,
        stateless_http=stateless_http,
        json_response=json_response,
        allow_remote_bind=allow_remote_bind,
        allowed_hosts=allowed_hosts or [],
        allowed_origins=allowed_origins or [],
        runner=runner,
    )
    try:
        server.run(transport="streamable-http")
    finally:
        close()
    return 0


def build_streamable_http_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    path: str = "/mcp",
    stateless_http: bool = True,
    json_response: bool = True,
    allow_remote_bind: bool = False,
    allowed_hosts: Sequence[str] | None = None,
    allowed_origins: Sequence[str] | None = None,
    runner: BloombergToolRunner | None = None,
) -> tuple[Any, Callable[[], None]]:
    try:
        from mcp.server.fastmcp import FastMCP
        from mcp.types import CallToolResult, TextContent, Tool
    except ImportError as exc:  # pragma: no cover - depends on optional package state
        raise RuntimeError(
            "Streamable HTTP MCP transport requires the optional MCP SDK dependency. "
            "Install it with: pip install 'bbg-2pc[http]'"
        ) from exc

    normalized_path = normalize_http_path(path)
    security_settings = streamable_http_security_settings(
        host=host,
        allow_remote_bind=allow_remote_bind,
        allowed_hosts=allowed_hosts or [],
        allowed_origins=allowed_origins or [],
    )
    active = McpServer(runner=runner)
    server = FastMCP(
        SERVER_NAME,
        instructions=mcp_instructions(),
        host=host,
        port=int(port),
        streamable_http_path=normalized_path,
        stateless_http=bool(stateless_http),
        json_response=bool(json_response),
        transport_security=security_settings,
    )

    @server._mcp_server.list_tools()  # type: ignore[attr-defined]
    async def list_tools() -> list[Any]:
        return [
            Tool(
                name=str(tool["name"]),
                description=str(tool.get("description") or ""),
                inputSchema=dict(tool["inputSchema"]),
            )
            for tool in TOOLS
        ]

    @server._mcp_server.call_tool(validate_input=False)  # type: ignore[attr-defined]
    async def call_tool(name: str, arguments: dict[str, Any]) -> Any:
        response = active.handle_message(
            {
                "jsonrpc": "2.0",
                "id": "streamable-http",
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments or {}},
            }
        )
        if not isinstance(response, Mapping) or "result" not in response:
            error = response.get("error") if isinstance(response, Mapping) else None
            message = error.get("message") if isinstance(error, Mapping) else "MCP tool call failed."
            raise ValueError(str(message))
        result = response["result"]
        content = [
            TextContent(type="text", text=str(item.get("text", "")))
            for item in result.get("content", [])
            if isinstance(item, Mapping) and item.get("type") == "text"
        ]
        if not content:
            content = [TextContent(type="text", text=summarize_tool_payload(result.get("structuredContent", {})))]
        structured = result.get("structuredContent")
        return CallToolResult(
            content=content,
            structuredContent=dict(structured) if isinstance(structured, Mapping) else None,
            isError=bool(result.get("isError")),
        )

    return server, active.close


def mcp_instructions() -> str:
    return (
        "Bloomberg Desktop API tools. Calls use BBG_API_TOKEN and BBG_SSH_TARGET "
        "from environment or the default bbg-2pc client.env file."
    )


def normalize_http_path(path: str) -> str:
    text = str(path or "/mcp").strip() or "/mcp"
    return text if text.startswith("/") else f"/{text}"


def is_local_http_host(host: str) -> bool:
    return str(host or "").strip().lower() in LOCAL_HTTP_HOSTS


def validate_streamable_http_security(
    *,
    host: str,
    allow_remote_bind: bool,
    allowed_hosts: Sequence[str],
    allowed_origins: Sequence[str],
) -> None:
    if is_local_http_host(host):
        return
    if not allow_remote_bind:
        raise ValueError(
            "Streamable HTTP MCP transport binds to localhost by default. "
            "Pass --allow-remote-http-bind only behind a private network or reverse proxy."
        )
    if not allowed_hosts:
        raise ValueError("--http-allowed-host is required when binding Streamable HTTP MCP outside localhost.")
    if not allowed_origins:
        raise ValueError("--http-allowed-origin is required when binding Streamable HTTP MCP outside localhost.")


def streamable_http_security_settings(
    *,
    host: str,
    allow_remote_bind: bool,
    allowed_hosts: Sequence[str],
    allowed_origins: Sequence[str],
) -> Any | None:
    try:
        from mcp.server.transport_security import TransportSecuritySettings
    except ImportError as exc:  # pragma: no cover - depends on optional package state
        raise RuntimeError(
            "Streamable HTTP MCP transport requires the optional MCP SDK dependency. "
            "Install it with: pip install 'bbg-2pc[http]'"
        ) from exc

    validate_streamable_http_security(
        host=host,
        allow_remote_bind=allow_remote_bind,
        allowed_hosts=allowed_hosts,
        allowed_origins=allowed_origins,
    )
    if is_local_http_host(host) and not allowed_hosts and not allowed_origins:
        return None
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=list(allowed_hosts),
        allowed_origins=list(allowed_origins),
    )


def result_response(request_id: Any, result: Mapping[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": dict(result)}


def error_response(request_id: Any, code: int, message: str, data: Any | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": int(code), "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def write_message(message: Any) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False, separators=(",", ":"), default=str) + "\n")
    sys.stdout.flush()


def tool_result(
    payload: Any,
    *,
    response_mode: str = "auto",
    response_format: str = "legacy",
    output_format: str = "raw",
    tool_name: str | None = None,
) -> dict[str, Any]:
    structured = structured_tool_payload(payload, response_mode=response_mode)
    structured = apply_output_format(structured, output_format=output_format)
    meta = mcp_response_meta(tool_name=tool_name, response_mode=response_mode, payload=structured)
    structured = attach_mcp_meta(structured, meta)
    structured = maybe_wrap_success_envelope(
        structured,
        response_format=response_format,
        tool_name=tool_name,
        response_mode=response_mode,
        meta=meta,
    )
    text = summarize_tool_payload(structured)
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": structured,
    }


def maybe_wrap_success_envelope(
    structured: dict[str, Any],
    *,
    response_format: str,
    tool_name: str | None,
    response_mode: str,
    meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    fmt = response_format.strip().lower()
    if fmt in {"", "legacy"}:
        return structured
    envelope = success_envelope(
        structured,
        meta=meta or mcp_response_meta(tool_name=tool_name, response_mode=response_mode, payload=structured),
    )
    if fmt == "envelope_v1":
        return envelope
    if fmt == "legacy_with_envelope":
        updated = dict(structured)
        updated["bbg2pc_envelope"] = envelope
        return updated
    raise ValueError("response_format must be legacy, envelope_v1, or legacy_with_envelope.")


def attach_mcp_meta(structured: dict[str, Any], meta: Mapping[str, Any]) -> dict[str, Any]:
    updated = dict(structured)
    updated["bbg2pc_meta"] = dict(meta)
    return updated


def mcp_response_meta(*, tool_name: str | None, response_mode: str | None = None, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "bridge": "bbg-2pc",
        "source": "Bloomberg Desktop API via bbg-2pc",
        "transport": os.getenv("BBG2PC_MCP_TRANSPORT") or "mcp_stdio",
        "client_mode": "ssh_tunnel" if os.getenv("BBG_SSH_TARGET") or os.getenv("BBG_SSH_HOST") else "direct",
        "client_host": os.getenv("COMPUTERNAME") or os.getenv("HOSTNAME") or "unknown",
        "bridge_host": os.getenv("BBG_SSH_TARGET") or os.getenv("BBG_SSH_HOST") or "localhost",
        "freshness": {
            "retrieved_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        },
    }
    if tool_name:
        meta["tool"] = tool_name
    if response_mode:
        meta["response_mode"] = response_mode
    if payload is not None:
        operation = payload.get("operation")
        if operation:
            meta["operation"] = operation
        service = payload.get("service")
        if service:
            meta["service"] = service
        request_type = payload.get("request_type") or payload.get("requestType")
        if request_type:
            meta["request_type"] = request_type
        cache = payload.get("bbg2pc_cache")
        if isinstance(cache, Mapping):
            meta["cache"] = dict(cache)
            if cache.get("request_hash"):
                meta["request_hash"] = cache["request_hash"]
        payload_sha = payload.get("payload_sha256")
        if not payload_sha:
            try:
                payload_sha = hashlib.sha256(encode_json(payload)).hexdigest()
            except Exception:
                payload_sha = None
        payload_meta: dict[str, Any] = {
            "inline": "result_handle" not in payload,
            "result_handle": payload.get("result_handle"),
            "payload_sha256": payload_sha,
        }
        if payload.get("byte_size") is not None:
            payload_meta["byte_size"] = payload.get("byte_size")
        meta["payload"] = payload_meta
    return meta


def structured_tool_payload(payload: Any, *, response_mode: str = "auto", max_inline_bytes: int | None = None) -> dict[str, Any]:
    mode = response_mode.strip().lower()
    if mode not in {"auto", "inline", "handle"}:
        raise ValueError("response_mode must be auto, inline, or handle.")
    structured = payload if isinstance(payload, dict) else {"result": payload}
    if mode == "inline":
        return structured

    inline_limit = max_inline_bytes if max_inline_bytes is not None else mcp_inline_max_bytes()
    byte_size = len(encode_json(payload))
    if mode == "auto" and byte_size <= inline_limit:
        return structured

    stored = ResultStore().put(payload)
    return {
        "result_handle": stored.handle,
        "payload_sha256": stored.payload_sha256,
        "byte_size": stored.byte_size,
        "row_count": stored.row_count,
        "created_at": stored.created_at,
        "preview": stored.preview,
        "summary": (
            "Large Bloomberg result stored locally without truncation. "
            "Use bbg_result_get with this result_handle to retrieve the exact JSON payload."
        ),
    }


def mcp_inline_max_bytes() -> int:
    value = os.getenv("BBG_MCP_INLINE_MAX_BYTES") or os.getenv("BBG2PC_MCP_INLINE_MAX_BYTES")
    if not value:
        return 16000
    try:
        return max(1024, int(value))
    except ValueError:
        return 16000


def summarize_tool_payload(payload: Any, *, max_text_bytes: int = 2400) -> str:
    text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    if len(text.encode("utf-8")) <= max_text_bytes:
        return text
    if isinstance(payload, dict):
        keys = ", ".join(str(key) for key in list(payload.keys())[:12])
        return (
            "Bloomberg tool returned a large structured result. "
            f"Use structuredContent for the full payload. Top-level keys: {keys}."
        )
    if isinstance(payload, list):
        return (
            "Bloomberg tool returned a large structured list. "
            f"Use structuredContent for the full payload. Items: {len(payload)}."
        )
    return "Bloomberg tool returned a large structured result. Use structuredContent for the full payload."


def tool_error_from_exception(exc: Exception, *, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return tool_error(structured_error(exc), params=params)


def tool_error(error: Mapping[str, Any] | str, *, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
    if isinstance(error, Mapping):
        payload = dict(error)
    else:
        payload = {"error": str(error), "error_type": "Error", "retryable": False}
    message = str(payload.get("error") or "Bloomberg tool failed.")
    response_format = "legacy"
    tool_name: str | None = None
    if isinstance(params, Mapping):
        arguments = params.get("arguments") if isinstance(params.get("arguments"), Mapping) else {}
        response_format = str(arguments.get("response_format") or "legacy") if isinstance(arguments, Mapping) else "legacy"
        raw_tool_name = params.get("name")
        tool_name = str(raw_tool_name) if raw_tool_name else None
    structured = maybe_wrap_error_envelope(
        payload,
        response_format=response_format,
        tool_name=tool_name,
    )
    return {
        "content": [{"type": "text", "text": message}],
        "structuredContent": structured,
        "isError": True,
    }


def maybe_wrap_error_envelope(
    payload: dict[str, Any],
    *,
    response_format: str,
    tool_name: str | None,
) -> dict[str, Any]:
    envelope = error_payload_envelope(payload, tool_name=tool_name)
    fmt = response_format.strip().lower()
    if fmt in {"", "legacy"}:
        updated = dict(payload)
        updated["bbg2pc_envelope"] = envelope
        return updated
    if fmt == "envelope_v1":
        return envelope
    if fmt == "legacy_with_envelope":
        updated = dict(payload)
        updated["bbg2pc_envelope"] = envelope
        return updated
    raise ValueError("response_format must be legacy, envelope_v1, or legacy_with_envelope.")


def error_payload_envelope(payload: Mapping[str, Any], *, tool_name: str | None) -> dict[str, Any]:
    error_type = str(payload.get("error_type") or "Error")
    status_code = payload.get("status_code")
    http_status = int(status_code) if isinstance(status_code, int) else None
    endpoint = str(payload.get("endpoint") or "")
    details = {key: value for key, value in payload.items() if key not in {"raw_error", "bloomberg_helpdesk_contact"}}
    details.setdefault(
        "where",
        {
            "layer": error_layer_from_payload(payload),
            "tool": tool_name,
            "endpoint": endpoint or None,
        },
    )
    details.setdefault(
        "ids",
        {
            "request_id": payload.get("request_id"),
            "correlation_id": payload.get("correlation_id"),
            "request_hash": payload.get("request_hash"),
        },
    )
    details.setdefault("bloomberg", bloomberg_error_details(payload))
    if payload.get("hint"):
        details.setdefault("user_action", payload.get("hint"))
    return error_envelope(
        str(payload.get("error") or "Bloomberg tool failed."),
        code=error_code_from_payload(payload),
        origin=error_origin_from_payload(payload),
        retryable=bool(payload.get("retryable")),
        http_status=http_status,
        details=details,
        helpdesk_contact=payload.get("bloomberg_helpdesk_contact"),
        raw_error=payload.get("raw_error"),
        meta={**mcp_response_meta(tool_name=tool_name), "error_type": error_type},
    )


def error_code_from_payload(payload: Mapping[str, Any]) -> str:
    error_type = str(payload.get("error_type") or "")
    if error_type == "AuthenticationError":
        return "CLIENT_AUTHENTICATION"
    if error_type == "TimeoutError":
        return "CLIENT_OR_BLOOMBERG_TIMEOUT"
    if error_type == "BloombergBudgetExceededError":
        return "BUDGET_GUARD_BLOCKED"
    if error_type == "BloombergWorkflowReviewError":
        return "BLOOMBERG_WORKFLOW_REVIEW"
    if error_type == "BloombergEntitlementError":
        return "BLOOMBERG_ENTITLEMENT"
    if error_type == "BloombergFieldError":
        return "BLOOMBERG_FIELD_EXCEPTION"
    if error_type:
        return error_type.upper()
    return "UNKNOWN"


def error_origin_from_payload(payload: Mapping[str, Any]) -> str:
    error_type = str(payload.get("error_type") or "")
    if error_type in {"AuthenticationError"}:
        return "client_config"
    if error_type in {"TimeoutError"}:
        return "client_network"
    if error_type == "BloombergBudgetExceededError":
        return "quota_guard"
    if error_type == "BloombergWorkflowReviewError":
        return "workflow_review"
    if error_type == "BloombergEntitlementError":
        return "bloomberg_entitlement"
    if error_type == "BloombergFieldError":
        return "bloomberg_field"
    if payload.get("status_code"):
        return "bridge_http"
    return "unknown"


def error_layer_from_payload(payload: Mapping[str, Any]) -> str:
    origin = error_origin_from_payload(payload)
    if origin.startswith("client_"):
        return "client"
    if origin.startswith("bridge_"):
        return "http_bridge"
    if origin.startswith("bloomberg_") or origin == "workflow_review":
        return "bloomberg"
    if origin == "quota_guard":
        return "client"
    return "unknown"


def bloomberg_error_details(payload: Mapping[str, Any]) -> dict[str, Any]:
    raw = payload.get("raw_error")
    source = raw.get("payload") if isinstance(raw, Mapping) and isinstance(raw.get("payload"), Mapping) else raw
    source_map = source if isinstance(source, Mapping) else {}
    reason = source_map.get("reason") if isinstance(source_map.get("reason"), Mapping) else {}
    return {
        "category": source_map.get("category") or reason.get("category"),
        "subcategory": source_map.get("subcategory") or reason.get("subcategory"),
        "source": source_map.get("source"),
        "code": source_map.get("code"),
        "field_id": source_map.get("field_id") or source_map.get("fieldId"),
        "security": source_map.get("security"),
        "raw": raw,
    }


def structured_error(exc: Exception) -> dict[str, Any]:
    message = str(exc) or exc.__class__.__name__
    payload: dict[str, Any] = {
        "error": message,
        "error_type": exc.__class__.__name__,
        "retryable": isinstance(exc, (ConnectionError, TimeoutError, URLError)),
    }
    if isinstance(exc, HTTPError):
        payload["status_code"] = int(exc.code)
        payload["retryable"] = int(exc.code) in {408, 429, 500, 502, 503, 504}
    if isinstance(exc, BloombergApiError):
        if exc.status_code is not None:
            payload["status_code"] = int(exc.status_code)
            payload["retryable"] = int(exc.status_code) in {408, 429, 500, 502, 503, 504}
        payload["raw_error"] = exc.as_dict()
        if exc.path:
            payload["endpoint"] = exc.path
        if exc.method:
            payload["method"] = exc.method

    decoded = decode_error_payload(message)
    if decoded:
        payload["raw_error"] = decoded
        if isinstance(decoded.get("error"), str) and decoded["error"]:
            payload["error"] = decoded["error"]
        if isinstance(decoded.get("status"), int):
            payload["status_code"] = decoded["status"]
        if isinstance(decoded.get("status_code"), int):
            payload["status_code"] = decoded["status_code"]

    error_text = str(payload.get("error") or "").lower()
    if isinstance(exc, BloombergBudgetExceededError):
        payload["error_type"] = "BloombergBudgetExceededError"
        payload["retryable"] = False
        payload["budget"] = exc.decision.as_dict()
        payload["hint"] = "Review the estimated Bloomberg request size. Pass budget_confirm with the confirm_token to run it anyway."
    elif int(payload.get("status_code") or 0) == 401 or "api token" in error_text or "authorization" in error_text:
        payload["error_type"] = "AuthenticationError"
        payload["retryable"] = False
        payload["hint"] = "Refresh the client config from the server env file or verify BBG_API_TOKEN matches the server."
    elif "timeout" in error_text or "timed out" in error_text:
        payload["error_type"] = "TimeoutError"
        payload["retryable"] = True
        payload["hint"] = "Retry with a larger timeout_seconds or check Bloomberg Desktop API health."
    elif "entitlement" in error_text or "not entitled" in error_text:
        payload["error_type"] = "BloombergEntitlementError"
        payload["retryable"] = False
        payload["hint"] = "The Bloomberg login may not be entitled for this security, field, or service."
    elif "field" in error_text and ("exception" in error_text or "invalid" in error_text):
        payload["error_type"] = "BloombergFieldError"
        payload["retryable"] = False
        payload["hint"] = "Verify the Bloomberg field mnemonic and overrides."
    elif contains_workflow_review(payload) or contains_workflow_review(message):
        payload["error_type"] = "BloombergWorkflowReviewError"
        payload["retryable"] = False
        payload["hint"] = BLOOMBERG_WORKFLOW_REVIEW_HINT
        payload["bloomberg_helpdesk_contact"] = BLOOMBERG_HELPDESK_CONTACT
    elif payload["retryable"]:
        payload["hint"] = "Check SSH tunnel, server health, and Bloomberg Desktop API status, then retry."

    return payload


def decode_error_payload(message: str) -> dict[str, Any] | None:
    text = message.strip()
    if not text or not text.startswith("{"):
        return None
    try:
        decoded = json.loads(text)
    except json.JSONDecodeError:
        return None
    return decoded if isinstance(decoded, dict) else None


def require_str(args: Mapping[str, Any], name: str, default: str | None = None) -> str:
    value = args.get(name, default)
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{name} is required.")
    return text


def optional_int(args: Mapping[str, Any], name: str) -> int | None:
    value = args.get(name)
    if value is None:
        return None
    return int(value)


def optional_bool(args: Mapping[str, Any], name: str, default: bool = False) -> bool:
    value = args.get(name, default)
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def optional_str(args: Mapping[str, Any], name: str) -> str | None:
    value = args.get(name)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def string_list(args: Mapping[str, Any], name: str, *, fallback: str | None = None) -> list[str]:
    value = args.get(name)
    if value is None and fallback:
        value = args.get(fallback)
    if value is None:
        raise ValueError(f"{name} is required.")
    if isinstance(value, str):
        items = [item.strip() for item in value.split(",")]
    elif isinstance(value, Iterable):
        items = [str(item).strip() for item in value]
    else:
        raise ValueError(f"{name} must be a string or array.")
    result = [item for item in items if item]
    if not result:
        raise ValueError(f"{name} must not be empty.")
    return result


def securities_list(args: Mapping[str, Any]) -> list[str]:
    value = args.get("securities")
    if value is None:
        value = args.get("security")
    if value is None:
        value = args.get("ticker")
    return string_list({"securities": value}, "securities")


def optional_mapping(args: Mapping[str, Any], name: str) -> Mapping[str, Any] | None:
    value = args.get(name)
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be an object.")
    return value


PRICE_HISTORY_FIELDS = {
    "PX_LAST",
    "PX_OPEN",
    "PX_HIGH",
    "PX_LOW",
    "OPEN",
    "HIGH",
    "LOW",
    "LAST_PRICE",
}


TOTAL_RETURN_FIELD_CANDIDATES: dict[tuple[str, str], dict[str, str]] = {
    ("gross", "index"): {
        "field": "TOT_RETURN_INDEX_GROSS_DVDS",
        "description": "Total Return Index (Gross Dividends)",
    },
    ("net", "index"): {
        "field": "TOT_RETURN_INDEX_NET_DVDS",
        "description": "Total Return Index (Net Dividends)",
    },
    ("gross", "daily_return"): {
        "field": "DAY_TO_DAY_TOT_RETURN_GROSS_DVDS",
        "description": "Day to Day Total Return (Gross Dividends)",
    },
    ("net", "daily_return"): {
        "field": "DAY_TO_DAY_TOT_RETURN_NET_DVDS",
        "description": "Day to Day Total Return (Net Dividends)",
    },
}

DIVIDEND_FIELD_BY_TYP = {
    "all": "DVD_Hist_All",
    "dvd": "DVD_Hist",
    "split": "Eqy_DVD_Hist_Splits",
}

BOND_ANALYTICS_DEFAULT_FIELDS = [
    "PX_LAST",
    "YLD_YTM_MID",
    "DUR_ADJ_MID",
    "CONVEXITY",
    "OAS_SPREAD_MID",
    "Z_SPRD_MID",
    "ASW_SPREAD_MID",
    "CRNCY",
]
SECURITY_MASTER_DEFAULT_FIELDS = [
    "NAME",
    "ID_BB_GLOBAL",
    "ID_ISIN",
    "ID_CUSIP",
    "TICKER",
    "SECURITY_TYP",
    "MARKET_SECTOR_DES",
    "CRNCY",
    "EXCH_CODE",
    "COUNTRY",
]
MARKET_SNAPSHOT_DEFAULT_FIELDS = [
    "PX_LAST",
    "BID",
    "ASK",
    "PX_VOLUME",
    "NAME",
    "CRNCY",
    "SECURITY_TYP",
    "MARKET_SECTOR_DES",
]
FX_HISTORY_DEFAULT_FIELDS = ["PX_LAST"]
FX_SNAPSHOT_DEFAULT_FIELDS = [
    "PX_LAST",
    "BID",
    "ASK",
    "CRNCY",
    "SETTLE_DT",
]
FUTURES_CHAIN_DEFAULT_FIELD = "FUT_CHAIN"
FUTURES_CONTRACT_METADATA_DEFAULT_FIELDS = [
    "FUT_NOTICE_FIRST",
    "LAST_TRADEABLE_DT",
    "FUT_DLV_DT_LAST",
    "FUT_CONTRACT_SIZE",
    "CRNCY",
    "PX_LAST",
    "VOLUME",
    "OPEN_INT",
]
OPTION_CONTRACT_SNAPSHOT_DEFAULT_FIELDS = [
    "PX_LAST",
    "OPT_STRIKE_PX",
    "OPT_EXPIRE_DT",
    "OPT_PUT_CALL",
    "UNDERLYING_SECURITY_DES",
    "CRNCY",
]
BOND_TERMS_DEFAULT_FIELDS = [
    "ISSUER",
    "CPN",
    "MATURITY",
    "CRNCY",
    "AMT_OUTSTANDING",
    "DAY_CNT_DES",
    "CALLABLE",
    "ID_ISIN",
    "SECURITY_TYP",
    "MARKET_SECTOR_DES",
]


def _bdh_needs_explicit_adjustment(fields: Sequence[str], start_date: str, end_date: str) -> bool:
    if not PRICE_HISTORY_FIELDS.intersection(str(field).strip().upper() for field in fields):
        return False
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
    except ValueError:
        return False
    return (end - start).days > 31


def _attach_history_metadata(payload: Any, metadata: Mapping[str, Any]) -> Any:
    if not isinstance(payload, Mapping):
        return payload
    updated = dict(payload)
    existing = updated.get("history_helper")
    if isinstance(existing, Mapping):
        merged = dict(existing)
        merged.update(metadata)
        updated["history_helper"] = merged
    else:
        updated["history_helper"] = dict(metadata)
    return updated


def _attach_convenience_metadata(payload: Any, metadata: Mapping[str, Any]) -> Any:
    if not isinstance(payload, Mapping):
        return payload
    updated = dict(payload)
    existing = updated.get("convenience_tool")
    if isinstance(existing, Mapping):
        merged = dict(existing)
        merged.update(metadata)
        updated["convenience_tool"] = merged
    else:
        updated["convenience_tool"] = dict(metadata)
    return updated


def _attach_data_semantics(payload: Any, metadata: Mapping[str, Any]) -> Any:
    if not isinstance(payload, Mapping):
        return payload
    updated = dict(payload)
    existing = updated.get("data_semantics")
    if isinstance(existing, Mapping):
        merged = dict(existing)
        merged.update(metadata)
        updated["data_semantics"] = merged
    else:
        updated["data_semantics"] = dict(metadata)
    return updated


def _metadata_optional_str(args: Mapping[str, Any], *names: str) -> str | None:
    for name in names:
        value = optional_str(args, name)
        if value is not None:
            return value
    return None


def _metadata_currency(args: Mapping[str, Any], overrides: Mapping[str, Any] | None = None) -> str | None:
    explicit = _metadata_optional_str(args, "currency", "ccy")
    if explicit is not None:
        return explicit
    for key, value in dict(overrides or {}).items():
        if str(key).strip().upper() in {"CURRENCY", "CRNCY", "EQY_FUND_CRNCY"}:
            text = str(value).strip()
            if text:
                return text
    return None


def _metadata_user_timezone(args: Mapping[str, Any]) -> str | None:
    return _metadata_optional_str(args, "user_timezone", "display_timezone")


def _history_data_semantics(
    args: Mapping[str, Any],
    *,
    semantic_type: str,
    securities: Sequence[str],
    fields: Sequence[str],
    start_date: str,
    end_date: str,
    periodicity: str,
    overrides: Mapping[str, Any] | None = None,
    adjustment: str | None = None,
    is_total_return: bool = False,
    return_policy: str | None = None,
    source_fields: Sequence[str] | None = None,
    adjustment_required_for_price_history: bool | None = None,
) -> dict[str, Any]:
    metadata = history_semantics_metadata(
        semantic_type=semantic_type,
        securities=securities,
        fields=fields,
        adjustment=adjustment,
        asset_class=_metadata_optional_str(args, "asset_class", "asset_type"),
        currency=_metadata_currency(args, overrides),
        calendar=_metadata_optional_str(args, "calendar"),
        requested_timezone=_metadata_optional_str(args, "timezone"),
        user_timezone=_metadata_user_timezone(args),
        exchange_timezone=_metadata_optional_str(args, "exchange_timezone"),
        source_fields=source_fields if source_fields is not None else fields,
        overrides=overrides,
        is_total_return=is_total_return,
        return_policy=return_policy,
        session_date=_metadata_optional_str(args, "session_date"),
        adjustment_required_for_price_history=adjustment_required_for_price_history,
    )
    metadata.update(
        {
            "underlying_operation": "bdh",
            "date_range": {"start_date": start_date, "end_date": end_date},
            "periodicity": periodicity,
        }
    )
    return metadata


def _intraday_data_semantics(
    args: Mapping[str, Any],
    *,
    semantic_type: str,
    security: str,
    fields: Sequence[str],
    source_fields: Sequence[str] | None = None,
    raw_timestamp_fields: Sequence[str] | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    metadata = intraday_semantics_metadata(
        semantic_type=semantic_type,
        securities=[security],
        fields=fields,
        asset_class=_metadata_optional_str(args, "asset_class", "asset_type"),
        currency=_metadata_currency(args),
        calendar=_metadata_optional_str(args, "calendar"),
        requested_timezone=_metadata_optional_str(args, "timezone"),
        user_timezone=_metadata_user_timezone(args),
        exchange_timezone=_metadata_optional_str(args, "exchange_timezone"),
        session_date=_metadata_optional_str(args, "session_date"),
        source_fields=source_fields if source_fields is not None else fields,
        raw_timestamp_fields=raw_timestamp_fields or ["time", "timestamp", "datetime"],
    )
    metadata.update(
        {
            "underlying_operation": semantic_type,
            "request_window": {
                "start_datetime": require_str(args, "start_datetime"),
                "end_datetime": require_str(args, "end_datetime"),
            },
        }
    )
    if extra:
        metadata.update(dict(extra))
    return metadata


def _reference_data_semantics(
    args: Mapping[str, Any],
    *,
    semantic_type: str,
    securities: Sequence[str],
    fields: Sequence[str],
    underlying_operation: str,
    data_shape: str = "reference",
    source_fields: Sequence[str] | None = None,
    overrides: Mapping[str, Any] | None = None,
    notes: Sequence[str] | None = None,
) -> dict[str, Any]:
    metadata = reference_semantics_metadata(
        semantic_type=semantic_type,
        securities=securities,
        fields=fields,
        data_shape=data_shape,
        asset_class=_metadata_optional_str(args, "asset_class", "asset_type"),
        currency=_metadata_currency(args, overrides),
        calendar=_metadata_optional_str(args, "calendar"),
        requested_timezone=_metadata_optional_str(args, "timezone"),
        user_timezone=_metadata_user_timezone(args),
        exchange_timezone=_metadata_optional_str(args, "exchange_timezone"),
        session_date=_metadata_optional_str(args, "session_date"),
        source_fields=source_fields if source_fields is not None else fields,
        overrides=overrides,
        notes=notes,
    )
    metadata["underlying_operation"] = underlying_operation
    return metadata


def _total_return_field_metadata(
    args: Mapping[str, Any],
    *,
    field_info_verified_fields: Iterable[str] | None = None,
) -> tuple[str, dict[str, Any]]:
    field_info_checked = field_info_verified_fields is not None
    verified_fields = {
        str(field).strip().upper()
        for field in (field_info_verified_fields or ())
        if str(field).strip()
    }
    static_candidate_fields = {
        candidate["field"]
        for candidate in TOTAL_RETURN_FIELD_CANDIDATES.values()
    }
    field = optional_str(args, "field") or optional_str(args, "total_return_field")
    if field:
        normalized = field.strip().upper()
        is_verified = normalized in verified_fields
        is_static_candidate = normalized in static_candidate_fields
        if not is_verified and not is_static_candidate and not optional_bool(args, "allow_unverified_field"):
            raise ValueError(
                "Custom total-return fields require allow_unverified_field=true. "
                "Use bbg_field_info first to verify the field for the requested security."
            )
        if is_verified:
            status = "verified_candidate"
            source = "field_info"
        elif is_static_candidate:
            status = "static_candidate"
            source = "static_total_return_field_candidates"
        else:
            status = "caller_supplied_unverified"
            source = "caller_supplied"
        return normalized, {
            "source": source,
            "status": status,
            "mnemonic": normalized,
            "field_info_checked": field_info_checked,
        }

    return_type = str(args.get("return_type") or "gross").strip().lower()
    series = str(args.get("series") or "index").strip().lower()
    candidate = TOTAL_RETURN_FIELD_CANDIDATES.get((return_type, series))
    if candidate is None:
        allowed = ", ".join(f"{key[0]}/{key[1]}" for key in sorted(TOTAL_RETURN_FIELD_CANDIDATES))
        raise ValueError(f"Unsupported total return policy. Allowed return_type/series pairs: {allowed}.")
    candidate_field = candidate["field"]
    is_verified = candidate_field in verified_fields
    return candidate_field, {
        "source": "field_info" if is_verified else "static_total_return_field_candidates",
        "status": "verified_candidate" if is_verified else "static_candidate",
        "mnemonic": candidate["field"],
        "description": candidate["description"],
        "field_info_checked": field_info_checked,
    }


def tool_health(client: BloombergHttpClient, _args: Mapping[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {"liveness": client.health()}
    if client.api_token:
        payload["desktop"] = client.bloomberg_health()
    payload["runtime_capabilities"] = runtime_capabilities_payload()
    return payload


def tool_runtime_capabilities(_client: BloombergHttpClient, _args: Mapping[str, Any]) -> dict[str, Any]:
    return runtime_capabilities_payload()


def tool_tool_catalog(_client: BloombergHttpClient, args: Mapping[str, Any]) -> dict[str, Any]:
    tool_name = optional_str(args, "tool_name") or optional_str(args, "name")
    if tool_name:
        record = capability_by_tool(tool_name)
        return {
            "schema_version": "bbg2pc.tool_catalog.lookup.v1",
            "tool_name": tool_name,
            "found": record is not None,
            "record": record,
        }

    payload = capability_registry_payload()
    status = optional_str(args, "status")
    category = optional_str(args, "category")
    coverage_level = optional_str(args, "coverage_level")
    semantic_layer = optional_str(args, "semantic_layer")
    bloomberg_service = optional_str(args, "bloomberg_service")
    entitlement_sensitive = optional_bool(args, "entitlement_sensitive") if "entitlement_sensitive" in args else None
    gated_only = optional_bool(args, "gated_only")
    records = payload["records"]
    if status:
        records = [record for record in records if str(record.get("status") or "") == status]
    if category:
        records = [record for record in records if str(record.get("category") or "") == category]
    if coverage_level:
        records = [record for record in records if str(record.get("coverage_level") or "") == coverage_level]
    if semantic_layer:
        records = [record for record in records if str(record.get("semantic_layer") or "") == semantic_layer]
    if bloomberg_service:
        records = [record for record in records if str(record.get("bloomberg_service") or "") == bloomberg_service]
    if entitlement_sensitive is not None:
        records = [record for record in records if bool(record.get("entitlement_sensitive")) is entitlement_sensitive]
    if gated_only:
        records = [
            record
            for record in records
            if str(record.get("semantic_layer") or "") == "gated"
            or str(record.get("status") or "") == "disabled"
            or bool(record.get("required_gates"))
        ]
    if len(records) != len(payload["records"]):
        payload = dict(payload)
        payload["records"] = records
        payload["summary"] = {
            "total": len(records),
            "status_counts": _tool_catalog_status_counts(records),
            "filtered": True,
            "filters": {
                "status": status,
                "category": category,
                "coverage_level": coverage_level,
                "semantic_layer": semantic_layer,
                "bloomberg_service": bloomberg_service,
                "entitlement_sensitive": entitlement_sensitive,
                "gated_only": gated_only,
            },
        }
    return payload


def _tool_catalog_status_counts(records: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in records:
        status = str(record.get("status") or "")
        if status:
            counts[status] = counts.get(status, 0) + 1
    return dict(sorted(counts.items()))


def tool_bdp(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    securities = string_list(args, "securities", fallback="security")
    fields = string_list(args, "fields")
    overrides = optional_mapping(args, "overrides")
    payload = client.bdp(
        securities,
        fields,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    return _attach_data_semantics(
        payload,
        _reference_data_semantics(
            args,
            semantic_type="reference_data",
            securities=securities,
            fields=fields,
            underlying_operation="bdp",
            data_shape="scalar_fields",
            overrides=overrides,
        ),
    )


def tool_bdh(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    adjustment = optional_str(args, "adjustment") or optional_str(args, "adjustment_policy")
    securities = string_list(args, "securities", fallback="security")
    fields = string_list(args, "fields")
    start_date = require_str(args, "start_date")
    end_date = require_str(args, "end_date")
    periodicity = str(args.get("periodicity") or "DAILY")
    overrides = optional_mapping(args, "overrides")
    if adjustment is None and _bdh_needs_explicit_adjustment(fields, start_date, end_date):
        raise ValueError(
            "bbg_bdh price history over more than 31 days requires an explicit adjustment policy. "
            "Pass adjustment='raw', 'split', 'split_and_dividend', or 'terminal_default'. "
            "For returns/backtests, prefer Bloomberg total-return fields when available."
        )
    payload = client.bdh(
        securities,
        fields,
        start_date=start_date,
        end_date=end_date,
        periodicity=periodicity,
        overrides=overrides,
        adjustment=adjustment,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    return _attach_data_semantics(
        payload,
        _history_data_semantics(
            args,
            semantic_type="historical_data",
            securities=securities,
            fields=fields,
            start_date=start_date,
            end_date=end_date,
            periodicity=periodicity,
            overrides=overrides,
            adjustment=adjustment,
            return_policy="historical_data",
            adjustment_required_for_price_history=bool(
                PRICE_HISTORY_FIELDS.intersection(str(field).strip().upper() for field in fields)
            ),
        ),
    )


def tool_price_history(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    adjustment = optional_str(args, "adjustment") or optional_str(args, "adjustment_policy")
    if adjustment is None:
        raise ValueError(
            "bbg_price_history requires adjustment='raw', 'split', 'split_and_dividend', or 'terminal_default'."
        )
    securities = string_list(args, "securities", fallback="security")
    fields = string_list(args, "fields") if args.get("fields") else ["PX_LAST"]
    start_date = require_str(args, "start_date")
    end_date = require_str(args, "end_date")
    periodicity = str(args.get("periodicity") or "DAILY")
    overrides = optional_mapping(args, "overrides")
    payload = client.price_history(
        securities,
        start_date=start_date,
        end_date=end_date,
        fields=fields,
        periodicity=periodicity,
        adjustment=adjustment,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    payload = _attach_history_metadata(
        payload,
        {
            "semantic_type": "price_history",
            "underlying_operation": "bdh",
            "fields": fields,
            "is_total_return": False,
            "adjustment_policy": adjustment,
            "field_validation": {"required": False, "method": "bdh_field_exceptions"},
        },
    )
    return _attach_data_semantics(
        payload,
        _history_data_semantics(
            args,
            semantic_type="price_history",
            securities=securities,
            fields=fields,
            start_date=start_date,
            end_date=end_date,
            periodicity=periodicity,
            overrides=overrides,
            adjustment=adjustment,
            return_policy="price_history",
            adjustment_required_for_price_history=True,
        ),
    )


def tool_corporate_action_audit(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    securities = string_list(args, "securities", fallback="security")
    fields = string_list(args, "fields") if args.get("fields") else ["PX_LAST"]
    start_date = require_str(args, "start_date")
    end_date = require_str(args, "end_date")
    periodicity = str(args.get("periodicity") or "DAILY")
    overrides = optional_mapping(args, "overrides")
    timeout_seconds = optional_int(args, "timeout_seconds")
    update = optional_bool(args, "update")
    budget_confirm = optional_str(args, "budget_confirm")
    payloads = {
        policy: client.price_history(
            securities,
            start_date=start_date,
            end_date=end_date,
            fields=fields,
            periodicity=periodicity,
            adjustment=policy,
            overrides=overrides,
            timeout_seconds=timeout_seconds,
            update=update,
            budget_confirm=budget_confirm,
        )
        for policy in ("raw", "split", "split_and_dividend")
    }
    comparison = compare_bdh_adjustment_payloads(
        raw_payload=payloads["raw"],
        split_payload=payloads["split"],
        split_and_dividend_payload=payloads["split_and_dividend"],
        fields=fields,
    )
    comparison["source_payloads"] = {
        policy: {
            "bbg2pc_cache": payload.get("bbg2pc_cache") if isinstance(payload, Mapping) else None,
            "adjustment": payload.get("adjustment") if isinstance(payload, Mapping) else None,
        }
        for policy, payload in payloads.items()
    }
    comparison["request"] = {
        "securities": securities,
        "fields": fields,
        "start_date": start_date,
        "end_date": end_date,
        "periodicity": periodicity,
    }
    metadata = _history_data_semantics(
        args,
        semantic_type="corporate_action_audit",
        securities=securities,
        fields=fields,
        start_date=start_date,
        end_date=end_date,
        periodicity=periodicity,
        overrides=overrides,
        return_policy="corporate_action_adjustment_audit",
        adjustment_required_for_price_history=True,
    )
    metadata["adjustment"]["policies_compared"] = list(comparison.get("policies") or ["raw", "split", "split_and_dividend"])
    return _attach_data_semantics(comparison, metadata)


def tool_total_return_history(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    field, field_validation = _total_return_field_metadata(args)
    securities = string_list(args, "securities", fallback="security")
    start_date = require_str(args, "start_date")
    end_date = require_str(args, "end_date")
    periodicity = str(args.get("periodicity") or "DAILY")
    overrides = optional_mapping(args, "overrides")
    payload = client.total_return_history(
        securities,
        start_date=start_date,
        end_date=end_date,
        field=field,
        periodicity=periodicity,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    field_validation = dict(field_validation)
    response_check = total_return_response_check(payload, field)
    field_validation["response_check"] = response_check
    if not response_check["usable"]:
        raise ValueError(
            "Bloomberg total-return request produced no usable non-null data. "
            "Check the security, entitlement, date range, and field with bbg_field_info. "
            f"Response check: {json.dumps(response_check, ensure_ascii=False, default=str)}"
        )
    payload = _attach_history_metadata(
        payload,
        {
            "semantic_type": "total_return_history",
            "underlying_operation": "bdh",
            "total_return_field": field,
            "is_total_return": True,
            "field_validation": field_validation,
            "adjustment": {
                "applied": False,
                "request_policy": "raw",
                "reason": "The selected Bloomberg total-return field controls the return methodology.",
            },
            "candidate_policy": "Static candidates are unverified until checked with Bloomberg FieldInfo for the requested workflow.",
        },
    )
    metadata = _history_data_semantics(
        args,
        semantic_type="total_return_history",
        securities=securities,
        fields=[field],
        source_fields=[field],
        start_date=start_date,
        end_date=end_date,
        periodicity=periodicity,
        overrides=overrides,
        is_total_return=True,
        return_policy="total_return",
        adjustment_required_for_price_history=False,
    )
    metadata["total_return_field"] = field
    metadata["field_validation"] = field_validation
    metadata["adjustment"].update(
        {
            "applied": False,
            "request_policy": "raw",
            "reason": "The selected Bloomberg total-return field controls the return methodology.",
        }
    )
    return _attach_data_semantics(payload, metadata)


def tool_bds(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    securities = string_list(args, "securities", fallback="security")
    field = require_str(args, "field")
    overrides = optional_mapping(args, "overrides")
    payload = client.bds(
        securities,
        field,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    return _attach_data_semantics(
        payload,
        _reference_data_semantics(
            args,
            semantic_type="bulk_data",
            securities=securities,
            fields=[field],
            underlying_operation="bds",
            data_shape="bulk_table",
            source_fields=[field],
            overrides=overrides,
        ),
    )


def tool_dividend(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    typ = str(args.get("typ") or "all").strip().lower()
    mapped_field = DIVIDEND_FIELD_BY_TYP.get(typ)
    if mapped_field is None:
        allowed = ", ".join(sorted(DIVIDEND_FIELD_BY_TYP))
        raise ValueError(f"Unsupported dividend typ: {typ}. Allowed values: {allowed}.")
    selected_field = optional_str(args, "field") or mapped_field
    overrides = dict(optional_mapping(args, "overrides") or {})
    date_overrides: dict[str, str] = {}
    for arg_name, override_name in (("start_date", "DVD_Start_Dt"), ("end_date", "DVD_End_Dt")):
        value = require_str(args, arg_name)
        if override_name not in overrides:
            overrides[override_name] = value
            date_overrides[override_name] = value

    payload = client.bds(
        string_list(args, "securities", fallback="security"),
        selected_field,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    securities = string_list(args, "securities", fallback="security")
    payload = _attach_history_metadata(
        payload,
        {
            "semantic_type": "dividend_history",
            "underlying_operation": "bds",
            "typ": typ,
            "field": selected_field,
            "mapped_field": mapped_field,
            "date_overrides": date_overrides,
            "field_availability": "Bloomberg dividend fields vary by security type, entitlement, and region.",
        },
    )
    return _attach_data_semantics(
        payload,
        _history_data_semantics(
            args,
            semantic_type="dividend_history",
            securities=securities,
            fields=[selected_field],
            source_fields=[selected_field],
            start_date=require_str(args, "start_date"),
            end_date=require_str(args, "end_date"),
            periodicity="BDS",
            overrides=overrides,
            return_policy="cash_distribution_history",
            adjustment_required_for_price_history=False,
        ),
    )


def tool_turnover(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    if args.get("fields") is not None:
        fields = string_list(args, "fields")
    elif args.get("field") is not None:
        fields = [require_str(args, "field")]
    else:
        fields = ["Turnover"]
    securities = string_list(args, "securities", fallback="security")
    start_date = require_str(args, "start_date")
    end_date = require_str(args, "end_date")
    periodicity = str(args.get("periodicity") or "DAILY")
    overrides = optional_mapping(args, "overrides")
    payload = client.bdh(
        securities,
        fields,
        start_date=start_date,
        end_date=end_date,
        periodicity=periodicity,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    payload = _attach_history_metadata(
        payload,
        {
            "semantic_type": "turnover_history",
            "underlying_operation": "bdh",
            "fields": fields,
            "caveat": "FX/fallback calculation is not applied; verify turnover field definitions with bbg_field_info for production workflows.",
        },
    )
    return _attach_data_semantics(
        payload,
        _history_data_semantics(
            args,
            semantic_type="turnover_history",
            securities=securities,
            fields=fields,
            start_date=start_date,
            end_date=end_date,
            periodicity=periodicity,
            overrides=overrides,
            return_policy="trading_value_history",
            adjustment_required_for_price_history=False,
        ),
    )


def tool_beqs(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    caller_payload = optional_mapping(args, "payload")
    screen = optional_str(args, "screen") or optional_str(args, "screen_name")
    if caller_payload is not None:
        payload = dict(caller_payload)
    else:
        if not screen:
            raise ValueError("screen or payload is required.")
        typ = str(args.get("typ") or "PRIVATE").strip().upper()
        group = str(args.get("group") or "General").strip()
        payload = {
            "screenName": screen,
            "screenType": typ,
            "Group": group,
        }
        asof = optional_str(args, "asof") or optional_str(args, "as_of_date")
        if asof:
            payload["asOfDate"] = asof.replace("-", "")
    response = client.request(
        service=str(args.get("service") or "//blp/refdata"),
        request_type=str(args.get("request_type") or "BeqsRequest"),
        payload=payload,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    response = _attach_convenience_metadata(
        response,
        {
            "semantic_type": "equity_screen",
            "underlying_operation": "request",
            "service": str(args.get("service") or "//blp/refdata"),
            "request_type": str(args.get("request_type") or "BeqsRequest"),
            "screen": screen,
            "schema_caveat": "BEQS payload element names vary across Bloomberg runtimes; verify with bbg_request_template and bbg_request_validate.",
        },
    )
    metadata = _reference_data_semantics(
        args,
        semantic_type="equity_screen",
        securities=[],
        fields=[],
        underlying_operation="request",
        data_shape="screen_results",
        notes=["Screen results depend on the saved Bloomberg screen definition, as-of date, entitlement, and runtime-specific BEQS schema."],
    )
    metadata["service"] = str(args.get("service") or "//blp/refdata")
    metadata["request_type"] = str(args.get("request_type") or "BeqsRequest")
    if screen:
        metadata["screen"] = screen
    return _attach_data_semantics(response, metadata)


def tool_earning(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    securities = securities_list(args)
    typ = str(args.get("typ") or "Revenue").strip()
    by = str(args.get("by") or "Geo").strip()
    data_field = optional_str(args, "field") or f"PG_{typ}"
    header_field = str(args.get("header_field") or "PG_Bulk_Header")
    overrides = dict(optional_mapping(args, "overrides") or {})
    overrides.setdefault("Product_Geo_Override", by)
    if args.get("ccy") is not None:
        overrides.setdefault("Eqy_Fund_Crncy", str(args["ccy"]))
    if args.get("level") is not None:
        overrides.setdefault("PG_Hierarchy_Level", str(args["level"]))
    if args.get("fund_year") is not None:
        overrides.setdefault("Eqy_Fund_Year", str(args["fund_year"]))
    if args.get("number_of_periods") is not None:
        overrides.setdefault("Number_Of_Periods", str(args["number_of_periods"]))

    common = {
        "overrides": overrides,
        "timeout_seconds": optional_int(args, "timeout_seconds"),
        "update": optional_bool(args, "update"),
        "budget_confirm": optional_str(args, "budget_confirm"),
    }
    header = client.bds(securities, header_field, **common)
    data = client.bds(securities, data_field, **common)
    result = {
        "operation": "earning",
        "header": header,
        "data": data,
        "convenience_tool": {
            "semantic_type": "earnings_breakdown",
            "underlying_operation": "bds",
            "securities": securities,
            "header_field": header_field,
            "data_field": data_field,
            "typ": typ,
            "by": by,
            "overrides": overrides,
            "postprocessing": "Raw BDS payloads are returned; xbbg-style column postprocessing is not applied.",
        },
    }
    return _attach_data_semantics(
        result,
        _reference_data_semantics(
            args,
            semantic_type="earnings_breakdown",
            securities=securities,
            fields=[header_field, data_field],
            underlying_operation="bds",
            data_shape="paired_bulk_tables",
            source_fields=[header_field, data_field],
            overrides=overrides,
            notes=["Header and data BDS payloads are returned separately; row/column alignment remains caller-owned."],
        ),
    )


def tool_bsrch(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    payload = dict(optional_mapping(args, "payload") or {})
    if not payload:
        domain = require_str(args, "domain")
        payload["Domain"] = domain
        overrides = optional_mapping(args, "overrides")
        if overrides:
            payload["Overrides"] = dict(overrides)
    response = client.request(
        service=str(args.get("service") or "//blp/exrsvc"),
        request_type=str(args.get("request_type") or "ExcelGetGridRequest"),
        payload=payload,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    response = _attach_convenience_metadata(
        response,
        {
            "semantic_type": "bloomberg_search",
            "underlying_operation": "request",
            "service": str(args.get("service") or "//blp/exrsvc"),
            "request_type": str(args.get("request_type") or "ExcelGetGridRequest"),
            "schema_caveat": "The //blp/exrsvc ExcelGetGridRequest service may be unavailable in some Desktop API runtimes; verify with bbg_capabilities and bbg_request_validate.",
        },
    )
    metadata = _reference_data_semantics(
        args,
        semantic_type="bloomberg_search",
        securities=[],
        fields=[],
        underlying_operation="request",
        data_shape="search_results",
        overrides=optional_mapping(args, "overrides"),
        notes=["Search result shape and availability depend on Bloomberg service availability, domain, entitlement, and runtime-specific schema."],
    )
    metadata["service"] = str(args.get("service") or "//blp/exrsvc")
    metadata["request_type"] = str(args.get("request_type") or "ExcelGetGridRequest")
    if args.get("domain"):
        metadata["domain"] = str(args["domain"])
    return _attach_data_semantics(response, metadata)


def tool_intraday_bars(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    security = require_str(args, "security")
    event_type = str(args.get("event_type") or "TRADE")
    interval = int(args.get("interval") or 15)
    payload = client.intraday_bars(
        security=security,
        start_datetime=require_str(args, "start_datetime"),
        end_datetime=require_str(args, "end_datetime"),
        event_type=event_type,
        interval=interval,
        gap_fill_initial_bar=optional_bool(args, "gap_fill_initial_bar"),
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    return _attach_data_semantics(
        payload,
        _intraday_data_semantics(
            args,
            semantic_type="intraday_bars",
            security=security,
            fields=[event_type],
            source_fields=[event_type],
            extra={"event_type": event_type, "interval": interval},
        ),
    )


def tool_intraday_ticks(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    flags: dict[str, Any] = {}
    if args.get("timeout_seconds") is not None:
        flags["timeout_seconds"] = int(args["timeout_seconds"])
    flags["update"] = optional_bool(args, "update")
    if args.get("budget_confirm") is not None:
        flags["budget_confirm"] = optional_str(args, "budget_confirm")
    for name in (
        "include_condition_codes",
        "include_exchange_codes",
        "include_broker_codes",
        "include_rps_codes",
        "include_bic_mic_codes",
    ):
        if name in args:
            flags[name] = optional_bool(args, name)
    security = require_str(args, "security")
    event_types = string_list(args, "event_types")
    payload = client.intraday_ticks(
        security=security,
        event_types=event_types,
        start_datetime=require_str(args, "start_datetime"),
        end_datetime=require_str(args, "end_datetime"),
        **flags,
    )
    return _attach_data_semantics(
        payload,
        _intraday_data_semantics(
            args,
            semantic_type="intraday_ticks",
            security=security,
            fields=event_types,
            source_fields=event_types,
            extra={"event_types": event_types},
        ),
    )


def tool_security_master(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    fields = string_list(args, "fields") if args.get("fields") else list(SECURITY_MASTER_DEFAULT_FIELDS)
    securities = string_list(args, "securities", fallback="security")
    overrides = optional_mapping(args, "overrides")
    payload = client.bdp(
        securities,
        fields,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    return _attach_data_semantics(
        payload,
        _reference_data_semantics(
            args,
            semantic_type="security_master",
            securities=securities,
            fields=fields,
            underlying_operation="bdp",
            data_shape="scalar_identifiers",
            source_fields=fields,
            overrides=overrides,
            notes=["Security master fields can change after ticker, identifier, listing, and corporate-action events; use point-in-time fields where required."],
        ),
    )


def tool_market_snapshot(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    fields = string_list(args, "fields") if args.get("fields") else list(MARKET_SNAPSHOT_DEFAULT_FIELDS)
    securities = string_list(args, "securities", fallback="security")
    overrides = optional_mapping(args, "overrides")
    payload = client.bdp(
        securities,
        fields,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    payload = _attach_convenience_metadata(
        payload,
        {
            "semantic_type": "market_snapshot",
            "underlying_operation": "bdp",
            "fields": fields,
            "field_policy": "Default fields are static candidates; callers should verify field definitions and entitlement for production workflows.",
        },
    )
    return _attach_data_semantics(
        payload,
        _reference_data_semantics(
            args,
            semantic_type="market_snapshot",
            securities=securities,
            fields=fields,
            underlying_operation="bdp",
            data_shape="point_in_time_snapshot",
            source_fields=fields,
            overrides=overrides,
            notes=[
                "Snapshot fields may be delayed, stale, or unavailable depending on Bloomberg entitlement and exchange rules.",
                "This helper does not consolidate venues, infer official close, or normalize quote conventions across asset classes.",
            ],
        ),
    )


def tool_fx_snapshot(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    fields = string_list(args, "fields") if args.get("fields") else list(FX_SNAPSHOT_DEFAULT_FIELDS)
    securities = string_list(args, "securities", fallback="security")
    overrides = optional_mapping(args, "overrides")
    payload = client.bdp(
        securities,
        fields,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    semantic_args = {**dict(args), "asset_class": "fx"}
    payload = _attach_convenience_metadata(
        payload,
        {
            "semantic_type": "fx_snapshot",
            "underlying_operation": "bdp",
            "fields": fields,
            "field_policy": "Default fields are static candidates; caller controls pair, source, and overrides.",
        },
    )
    metadata = _reference_data_semantics(
        semantic_args,
        semantic_type="fx_snapshot",
        securities=securities,
        fields=fields,
        underlying_operation="bdp",
        data_shape="fx_quote_snapshot",
        source_fields=fields,
        overrides=overrides,
        notes=[
            "FX snapshot fields do not define fixing source, pair orientation, settlement calendar, hedge convention, or cross-rate fallback.",
        ],
    )
    metadata["fx_caveat"] = (
        "This helper retrieves requested FX securities and fields; it does not convert currencies or infer direct/inverse pair orientation."
    )
    return _attach_data_semantics(payload, metadata)


def tool_fx_history(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    securities = string_list(args, "securities", fallback="security")
    fields = string_list(args, "fields") if args.get("fields") else list(FX_HISTORY_DEFAULT_FIELDS)
    start_date = require_str(args, "start_date")
    end_date = require_str(args, "end_date")
    periodicity = str(args.get("periodicity") or "DAILY")
    overrides = optional_mapping(args, "overrides")
    payload = client.bdh(
        securities,
        fields,
        start_date=start_date,
        end_date=end_date,
        periodicity=periodicity,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    semantic_args = {**dict(args), "asset_class": "fx"}
    metadata = _history_data_semantics(
        semantic_args,
        semantic_type="fx_history",
        securities=securities,
        fields=fields,
        start_date=start_date,
        end_date=end_date,
        periodicity=periodicity,
        overrides=overrides,
        return_policy="fx_rate_history",
        adjustment_required_for_price_history=False,
    )
    metadata["fx_caveat"] = (
        "This helper retrieves requested FX securities and fields; it does not infer fixing source, pair orientation, "
        "settlement calendar, hedge convention, or cross-rate fallback."
    )
    return _attach_data_semantics(payload, metadata)


def tool_index_constituents(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    securities = string_list(args, "securities", fallback="security")
    field = str(args.get("field") or "INDX_MEMBERS")
    overrides = optional_mapping(args, "overrides")
    payload = client.index_members(
        securities,
        field=field,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    semantic_args = {**dict(args), "asset_class": "index"}
    payload = _attach_convenience_metadata(
        payload,
        {
            "semantic_type": "index_constituents",
            "underlying_operation": "bds",
            "field": field,
            "field_policy": "Default field is a static membership candidate; use explicit fields/overrides for historical membership or weights.",
        },
    )
    return _attach_data_semantics(
        payload,
        _reference_data_semantics(
            semantic_args,
            semantic_type="index_constituents",
            securities=securities,
            fields=[field],
            underlying_operation="bds",
            data_shape="bulk_constituents",
            source_fields=[field],
            overrides=overrides,
            notes=[
                "Index constituent fields can be current, historical, weighted, or methodology-specific depending on field and overrides.",
                "This helper does not compute index weights, point-in-time membership, divisor effects, or benchmark returns.",
            ],
        ),
    )


def tool_futures_contracts(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    securities = string_list(args, "securities", fallback="security")
    chain_field = optional_str(args, "chain_field") or optional_str(args, "field") or FUTURES_CHAIN_DEFAULT_FIELD
    overrides = optional_mapping(args, "overrides")
    timeout_seconds = optional_int(args, "timeout_seconds")
    update = optional_bool(args, "update")
    budget_confirm = optional_str(args, "budget_confirm")
    chain_payload = client.chain(
        securities,
        field=chain_field,
        overrides=overrides,
        timeout_seconds=timeout_seconds,
        update=update,
        budget_confirm=budget_confirm,
    )
    contracts = string_list(args, "contracts") if args.get("contracts") else []
    include_metadata = optional_bool(args, "include_metadata") or optional_bool(args, "enrich")
    metadata_fields = (
        string_list(args, "metadata_fields")
        if args.get("metadata_fields")
        else list(FUTURES_CONTRACT_METADATA_DEFAULT_FIELDS)
    )
    contract_metadata = None
    if include_metadata and contracts:
        contract_metadata = client.bdp(
            contracts,
            metadata_fields,
            overrides=overrides,
            timeout_seconds=timeout_seconds,
            update=update,
            budget_confirm=budget_confirm,
        )
    performed_metadata_fields = metadata_fields if contract_metadata is not None else []
    semantic_args = {**dict(args), "asset_class": "futures"}
    result = {
        "operation": "futures_contracts",
        "chain": chain_payload,
        "contract_metadata": contract_metadata,
        "convenience_tool": {
            "semantic_type": "futures_contracts",
            "underlying_operation": "bds_plus_optional_bdp",
            "chain_field": chain_field,
            "metadata_fields": performed_metadata_fields,
            "metadata_enrichment": {
                "requested": include_metadata,
                "performed": contract_metadata is not None,
                "requires_explicit_contracts": True,
                "contract_count": len(contracts),
            },
        },
    }
    metadata = _reference_data_semantics(
        semantic_args,
        semantic_type="futures_contracts",
        securities=securities,
        fields=[chain_field] + performed_metadata_fields,
        underlying_operation="bds_plus_optional_bdp",
        data_shape="chain_with_optional_contract_metadata",
        source_fields=[chain_field] + performed_metadata_fields,
        overrides=overrides,
        notes=[
            "Futures contract enumeration starts from a Bloomberg chain field and optionally enriches caller-supplied contracts.",
            "This helper does not select the active contract, construct a continuous series, choose a roll calendar, or define roll price rules.",
        ],
    )
    metadata["contract_enrichment"] = result["convenience_tool"]["metadata_enrichment"]
    metadata["roll_policy"] = {
        "applied": False,
        "caller_must_define": [
            "active_contract_selection",
            "roll_calendar",
            "roll_price",
            "settlement_versus_last_trade",
            "contract_multiplier",
        ],
    }
    return _attach_data_semantics(result, metadata)


def tool_futures_chain(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    securities = string_list(args, "securities", fallback="security")
    field = str(args.get("field") or FUTURES_CHAIN_DEFAULT_FIELD)
    overrides = optional_mapping(args, "overrides")
    payload = client.chain(
        securities,
        field=field,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    semantic_args = {**dict(args), "asset_class": "futures"}
    return _attach_data_semantics(
        payload,
        _reference_data_semantics(
            semantic_args,
            semantic_type="futures_chain",
            securities=securities,
            fields=[field],
            underlying_operation="bds",
            data_shape="bulk_chain",
            source_fields=[field],
            overrides=overrides,
            notes=["Futures chains list contracts; they do not select active contracts or build continuous futures roll series."],
        ),
    )


def tool_option_chain(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    securities = string_list(args, "securities", fallback="security")
    field = require_str(args, "field")
    overrides = optional_mapping(args, "overrides")
    payload = client.chain(
        securities,
        field=field,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    semantic_args = {**dict(args), "asset_class": "option"}
    return _attach_data_semantics(
        payload,
        _reference_data_semantics(
            semantic_args,
            semantic_type="option_chain",
            securities=securities,
            fields=[field],
            underlying_operation="bds",
            data_shape="bulk_chain",
            source_fields=[field],
            overrides=overrides,
            notes=["Option chains enumerate contracts; verify multiplier, expiry, exercise style, strike convention, and adjusted contract terms before analytics use."],
        ),
    )


def tool_option_contract_snapshot(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    fields = string_list(args, "fields") if args.get("fields") else list(OPTION_CONTRACT_SNAPSHOT_DEFAULT_FIELDS)
    securities = string_list(args, "securities", fallback="security")
    overrides = optional_mapping(args, "overrides")
    payload = client.bdp(
        securities,
        fields,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    semantic_args = {**dict(args), "asset_class": "option"}
    payload = _attach_convenience_metadata(
        payload,
        {
            "semantic_type": "option_contract_snapshot",
            "underlying_operation": "bdp",
            "fields": fields,
            "field_policy": "Default option contract fields are static candidates; verify Greeks, implied volatility, and contract fields with bbg_field_info.",
        },
    )
    metadata = _reference_data_semantics(
        semantic_args,
        semantic_type="option_contract_snapshot",
        securities=securities,
        fields=fields,
        underlying_operation="bdp",
        data_shape="option_contract_snapshot",
        source_fields=fields,
        overrides=overrides,
        notes=[
            "Option contract snapshots require explicit option securities; this helper does not expand chains.",
            "Greeks, implied volatility, multiplier, strike, expiry, settlement, and corporate-action adjustments must be verified before analytics use.",
        ],
    )
    metadata["contract_checks"] = {
        "caller_must_verify": [
            "contract_multiplier",
            "strike_convention",
            "expiry_style",
            "exercise_style",
            "settlement_type",
            "corporate_action_adjustment_terms",
            "greek_model_inputs",
        ],
        "normalization_applied": False,
    }
    return _attach_data_semantics(payload, metadata)


def tool_portfolio_data(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    payload_arg = optional_mapping(args, "payload")
    if payload_arg is None:
        raise ValueError("payload is required.")
    service = require_str(args, "service")
    request_type = require_str(args, "request_type")
    response = client.request(
        service=service,
        request_type=request_type,
        payload=payload_arg,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    response = _attach_convenience_metadata(
        response,
        {
            "semantic_type": "portfolio_data",
            "underlying_operation": "request",
            "service": service,
            "request_type": request_type,
            "schema_caveat": "Portfolio request payload shapes vary by Bloomberg runtime and portfolio entitlement; validate the payload before live use.",
        },
    )
    metadata = _reference_data_semantics(
        args,
        semantic_type="portfolio_data",
        securities=[],
        fields=[],
        underlying_operation="request",
        data_shape="portfolio_payload",
        notes=["Portfolio data depends on portfolio identity, user entitlement, as-of settings, and request schema; this helper does not compute P&L or risk analytics."],
    )
    metadata["service"] = service
    metadata["request_type"] = request_type
    return _attach_data_semantics(response, metadata)


def tool_news_search(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    payload = optional_mapping(args, "payload")
    if payload is None:
        raise ValueError("payload is required.")
    service = require_str(args, "service")
    request_type = require_str(args, "request_type")
    response = client.request(
        service=service,
        request_type=request_type,
        payload=payload,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    response = _attach_convenience_metadata(
        response,
        {
            "semantic_type": "news_search",
            "underlying_operation": "request",
            "service": service,
            "request_type": request_type,
            "schema_caveat": "News request schema and story entitlements vary by Bloomberg runtime; verify with bbg_schema and bbg_request_validate.",
        },
    )
    metadata = _reference_data_semantics(
        args,
        semantic_type="news_search",
        securities=[],
        fields=[],
        underlying_operation="request",
        data_shape="news_results",
        notes=["News search results depend on source entitlements, language/source filters, time window, and request schema."],
    )
    metadata["service"] = service
    metadata["request_type"] = request_type
    return _attach_data_semantics(response, metadata)


def tool_index_members(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    securities = string_list(args, "securities", fallback="security")
    field = str(args.get("field") or "INDX_MEMBERS")
    overrides = optional_mapping(args, "overrides")
    payload = client.index_members(
        securities,
        field=field,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    return _attach_data_semantics(
        payload,
        _reference_data_semantics(
            args,
            semantic_type="index_members",
            securities=securities,
            fields=[field],
            underlying_operation="bds",
            data_shape="bulk_membership",
            source_fields=[field],
            overrides=overrides,
            notes=["Index membership fields may reflect current, historical, or methodology-specific membership depending on field and overrides."],
        ),
    )


def tool_etf_holdings(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    securities = string_list(args, "securities", fallback="security")
    field = str(args.get("field") or "ETF_UNDL_HOLDINGS")
    overrides = optional_mapping(args, "overrides")
    payload = client.etf_holdings(
        securities,
        field=field,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    return _attach_data_semantics(
        payload,
        _reference_data_semantics(
            args,
            semantic_type="etf_holdings",
            securities=securities,
            fields=[field],
            underlying_operation="bds",
            data_shape="bulk_holdings",
            source_fields=[field],
            overrides=overrides,
            notes=["ETF and fund holdings can have disclosure lags, as-of dates, cash rows, derivatives, and stale or estimated values."],
        ),
    )


def tool_chain(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    securities = string_list(args, "securities", fallback="security")
    field = str(args.get("field") or "CHAIN_TICKERS")
    overrides = optional_mapping(args, "overrides")
    payload = client.chain(
        securities,
        field=field,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    return _attach_data_semantics(
        payload,
        _reference_data_semantics(
            args,
            semantic_type="security_chain",
            securities=securities,
            fields=[field],
            underlying_operation="bds",
            data_shape="bulk_chain",
            source_fields=[field],
            overrides=overrides,
            notes=["Chains enumerate related instruments; they do not define roll rules, active contract selection, or continuous-series construction."],
        ),
    )


def tool_bond_terms(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    fields = string_list(args, "fields") if args.get("fields") else list(BOND_TERMS_DEFAULT_FIELDS)
    securities = string_list(args, "securities", fallback="security")
    overrides = optional_mapping(args, "overrides")
    payload = client.bdp(
        securities,
        fields,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    semantic_args = {**dict(args), "asset_class": "bond"}
    payload = _attach_convenience_metadata(
        payload,
        {
            "semantic_type": "bond_terms",
            "underlying_operation": "bdp",
            "fields": fields,
            "field_policy": "Default bond term fields are static candidates; caller can override fields for the target bond universe.",
        },
    )
    metadata = _reference_data_semantics(
        semantic_args,
        semantic_type="bond_terms",
        securities=securities,
        fields=fields,
        underlying_operation="bdp",
        data_shape="bond_terms_snapshot",
        source_fields=fields,
        overrides=overrides,
        notes=[
            "Bond term fields can vary for callable, floating-rate, amortizing, inflation-linked, defaulted, and structured instruments.",
            "This helper does not convert clean/dirty price, accrued interest, yield convention, settlement date, or curve assumptions.",
        ],
    )
    metadata["convention_checks"] = {
        "caller_must_verify": [
            "settlement_date",
            "clean_or_dirty_price",
            "accrued_interest",
            "day_count",
            "yield_convention",
            "call_schedule",
            "inflation_lag_or_index_ratio",
        ],
        "normalization_applied": False,
    }
    return _attach_data_semantics(payload, metadata)


def tool_bond_cashflows(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    securities = string_list(args, "securities", fallback="security")
    field = require_str(args, "field")
    overrides = optional_mapping(args, "overrides")
    payload = client.bds(
        securities,
        field,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    semantic_args = {**dict(args), "asset_class": "bond"}
    payload = _attach_convenience_metadata(
        payload,
        {
            "semantic_type": "bond_cashflows",
            "underlying_operation": "bds",
            "field": field,
            "field_policy": "Cash-flow bulk fields vary by bond type and runtime; caller must provide the Bloomberg BDS field explicitly.",
        },
    )
    metadata = _reference_data_semantics(
        semantic_args,
        semantic_type="bond_cashflows",
        securities=securities,
        fields=[field],
        underlying_operation="bds",
        data_shape="bond_cashflow_table",
        source_fields=[field],
        overrides=overrides,
        notes=[
            "Bond cash-flow rows depend on coupon type, callability, amortization, inflation linkage, defaults, and settlement assumptions.",
            "This helper returns Bloomberg bulk rows and does not compute discounting, accrued interest, yield, P&L, or reinvestment assumptions.",
        ],
    )
    metadata["cashflow_checks"] = {
        "caller_must_verify": [
            "cashflow_field_definition",
            "settlement_date",
            "coupon_type",
            "call_schedule",
            "amortization_schedule",
            "inflation_indexation",
            "principal_factor",
            "day_count",
        ],
        "normalization_applied": False,
    }
    return _attach_data_semantics(payload, metadata)


def tool_bond_analytics(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    fields = string_list(args, "fields") if args.get("fields") else None
    selected_fields = fields or list(BOND_ANALYTICS_DEFAULT_FIELDS)
    securities = string_list(args, "securities", fallback="security")
    overrides = optional_mapping(args, "overrides")
    payload = client.bond_analytics(
        securities,
        fields=fields,
        overrides=overrides,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )
    return _attach_data_semantics(
        payload,
        _reference_data_semantics(
            args,
            semantic_type="bond_analytics",
            securities=securities,
            fields=selected_fields,
            underlying_operation="bdp",
            data_shape="scalar_analytics",
            source_fields=selected_fields,
            overrides=overrides,
            notes=["Bond analytics fields encode Bloomberg conventions; clean/dirty, accrued interest, yield, curve, and settlement assumptions must be verified for production use."],
        ),
    )


def tool_services(client: BloombergHttpClient, _args: Mapping[str, Any]) -> Any:
    return client.services(update=optional_bool(_args, "update"))


def tool_capabilities(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    service = str(args.get("service") or "").strip() or None
    services = string_list(args, "services") if args.get("services") else None
    return client.capabilities(
        service=service,
        services=services,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
    )


def tool_schema(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    return client.schema(
        require_str(args, "service"),
        request_type=str(args.get("request_type") or "") or None,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
    )


def tool_field_search(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    payload: dict[str, Any] = {"searchSpec": require_str(args, "query")}
    return client.request(
        service="//blp/apiflds",
        request_type="FieldSearchRequest",
        payload=payload,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )


def tool_field_info(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    return client.request(
        service="//blp/apiflds",
        request_type="FieldInfoRequest",
        payload={"id": string_list(args, "fields")},
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )


def tool_instrument_lookup(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    payload: dict[str, Any] = {"query": require_str(args, "query")}
    if args.get("yellow_key_filter"):
        payload["yellowKeyFilter"] = str(args["yellow_key_filter"])
    if args.get("max_results") is not None:
        payload["maxResults"] = int(args["max_results"])
    return client.request(
        service="//blp/instruments",
        request_type="instrumentListRequest",
        payload=payload,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )


def tool_request(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    payload = args.get("payload") or {}
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be an object.")
    return client.request(
        service=require_str(args, "service"),
        request_type=require_str(args, "request_type"),
        payload=payload,
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
        budget_confirm=optional_str(args, "budget_confirm"),
    )


def tool_request_validate(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    payload = args.get("payload") or {}
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be an object.")
    return client.validate_request(
        service=require_str(args, "service"),
        request_type=require_str(args, "request_type"),
        payload=payload,
        timeout_seconds=optional_int(args, "timeout_seconds"),
    )


def tool_request_template(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    return client.request_template(
        service=require_str(args, "service"),
        request_type=require_str(args, "request_type"),
        include_optional=optional_bool(args, "include_optional"),
        timeout_seconds=optional_int(args, "timeout_seconds"),
        update=optional_bool(args, "update"),
    )


def tool_cache_preflight(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    payload = args.get("payload") or {}
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be an object.")
    return client.cache_preflight(
        require_str(args, "operation"),
        payload,
        estimated_units=optional_int(args, "estimated_units"),
    )


def tool_usage_summary(client: BloombergHttpClient, args: Mapping[str, Any]) -> Any:
    return client.usage_summary(limit=optional_int(args, "limit") or 200)


def tool_mktdata_status(client: BloombergHttpClient, _args: Mapping[str, Any]) -> Any:
    return client.mktdata_status()


def tool_mktdata_reset(client: BloombergHttpClient, _args: Mapping[str, Any]) -> Any:
    return client.reset_mktdata_connection()


def tool_watch(client: BloombergHttpClient, args: Mapping[str, Any]) -> dict[str, Any]:
    route = str(args.get("route") or "subscribe")
    max_events = min(max(int(args.get("max_events") or 5), 1), 100)
    timeout_seconds = int(args.get("timeout_seconds") or 30)
    options = string_list(args, "options") if args.get("options") else ["interval=1"]
    securities = string_list(args, "securities", fallback="security")
    fields = string_list(args, "fields")
    if route == "stream":
        stream = client.stream_mktdata(
            securities=securities,
            fields=fields,
            options=options,
            max_events=max_events,
            timeout_seconds=timeout_seconds,
            budget_confirm=optional_str(args, "budget_confirm"),
        )
    elif route == "subscribe":
        stream = client.subscribe(
            securities=securities,
            fields=fields,
            options=options,
            max_events=max_events,
            timeout_seconds=timeout_seconds,
            budget_confirm=optional_str(args, "budget_confirm"),
        )
    else:
        raise ValueError("route must be stream or subscribe.")
    return {
        "events": slim_watch_events(
            list(stream),
            fields=fields,
            include_raw=optional_bool(args, "include_raw"),
            include_status=optional_bool(args, "include_status"),
        )
    }


def slim_watch_events(
    events: list[Mapping[str, Any]],
    *,
    fields: list[str],
    include_raw: bool = False,
    include_status: bool = False,
) -> list[dict[str, Any]]:
    if include_raw:
        return [dict(event) for event in events]

    slim: list[dict[str, Any]] = []
    for index, event in enumerate(events):
        event_name = str(event.get("event") or "message")
        data = event.get("data")
        envelope = data if isinstance(data, Mapping) else {}
        payload = envelope.get("payload") if isinstance(envelope.get("payload"), Mapping) else envelope
        if event_name != "data":
            if include_status:
                slim.append(slim_status_event(index, event_name, envelope, data))
            continue

        field_values = extract_requested_fields(payload, fields)
        slim_event: dict[str, Any] = {
            "event": "data",
            "sequence": index,
            "eventType": envelope.get("eventType"),
            "messageType": envelope.get("messageType"),
            "security": extract_security(envelope, payload),
            "fields": field_values,
        }
        slim.append({key: value for key, value in slim_event.items() if value not in (None, {}, [])})
    return slim


def slim_status_event(index: int, event_name: str, envelope: Mapping[str, Any], data: Any) -> dict[str, Any]:
    payload = envelope.get("payload") if isinstance(envelope.get("payload"), Mapping) else envelope
    status: dict[str, Any] = {
        "event": event_name,
        "sequence": index,
        "eventType": envelope.get("eventType"),
        "messageType": envelope.get("messageType"),
    }
    if isinstance(payload, Mapping):
        for key in ("reason", "description", "message", "error", "ok", "dataMessages", "totalMessages"):
            if key in payload:
                status[key] = payload[key]
    elif data not in (None, ""):
        status["data"] = data
    return {key: value for key, value in status.items() if value is not None}


def extract_requested_fields(payload: Any, fields: list[str]) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        return {}
    containers: list[Mapping[str, Any]] = [payload]
    for key in ("fieldData", "fields", "values"):
        value = payload.get(key)
        if isinstance(value, Mapping):
            containers.append(value)

    result: dict[str, Any] = {}
    for field in fields:
        for container in containers:
            if field in container:
                result[field] = container[field]
                break
    return result


def extract_security(envelope: Mapping[str, Any], payload: Any) -> Any:
    if isinstance(payload, Mapping):
        for key in ("security", "Security", "topic", "ticker"):
            if payload.get(key):
                return payload[key]
    correlation = envelope.get("correlation")
    if isinstance(correlation, Mapping):
        for key in ("security", "value", "topic"):
            if correlation.get(key):
                return correlation[key]
    return correlation


def tool_result_get(_client: BloombergHttpClient | None, args: Mapping[str, Any]) -> Any:
    envelope = ResultStore().get(require_str(args, "handle"))
    mode = str(args.get("mode") or "full").lower()
    if mode == "metadata":
        return {key: value for key, value in envelope.items() if key != "payload"}
    payload = envelope["payload"]
    if mode == "full":
        return payload
    if mode == "slice":
        return slice_result_payload(
            payload,
            offset=optional_int(args, "offset") or 0,
            limit=optional_int(args, "limit") or 100,
            path=optional_str(args, "path"),
        )
    if mode == "path":
        path = optional_str(args, "path")
        if not path:
            raise ValueError("path mode requires path.")
        return path_result_payload(payload, path)
    raise ValueError("mode must be full, metadata, slice, or path.")


def slice_result_payload(payload: Any, *, offset: int, limit: int, path: str | None = None) -> dict[str, Any]:
    target = path_result_payload(payload, path) if path else default_slice_target(payload)
    if not isinstance(target, list):
        raise ValueError("slice mode target must be a list.")
    start = max(0, int(offset))
    count = max(0, min(int(limit), 10000))
    end = start + count
    return {
        "mode": "slice",
        "offset": start,
        "limit": count,
        "total": len(target),
        "items": target[start:end],
    }


def default_slice_target(payload: Any) -> Any:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, Mapping):
        for key in ("rows", "results", "events", "messages", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
    return payload


def path_result_payload(payload: Any, path: str) -> Any:
    target = payload
    for token in parse_payload_path(path):
        if isinstance(token, int):
            if not isinstance(target, list):
                raise ValueError(f"path segment [{token}] requires a list.")
            try:
                target = target[token]
            except IndexError as exc:
                raise ValueError(f"path index out of range: {token}.") from exc
            continue
        if not isinstance(target, Mapping):
            raise ValueError(f"path segment {token!r} requires an object.")
        if token not in target:
            raise ValueError(f"path not found: {token}.")
        target = target[token]
    return target


def parse_payload_path(path: str) -> list[str | int]:
    text = str(path or "").strip()
    if not text:
        raise ValueError("path is required.")
    if text.startswith("$"):
        text = text[1:]
    if text.startswith("."):
        text = text[1:]
    tokens: list[str | int] = []
    segment = ""
    index = 0
    while index < len(text):
        char = text[index]
        if char == ".":
            if segment:
                tokens.append(segment)
                segment = ""
            index += 1
            continue
        if char == "[":
            if segment:
                tokens.append(segment)
                segment = ""
            closing = text.find("]", index)
            if closing < 0:
                raise ValueError("path has an unterminated index.")
            raw_index = text[index + 1 : closing].strip()
            try:
                tokens.append(int(raw_index))
            except ValueError as exc:
                raise ValueError(f"path index must be an integer: {raw_index}.") from exc
            index = closing + 1
            continue
        segment += char
        index += 1
    if segment:
        tokens.append(segment)
    return tokens


def schema_object(
    properties: Mapping[str, Any],
    required: list[str] | None = None,
    any_of: list[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    # OpenAI function schemas reject top-level combinators; runtime validation handles legacy any_of rules.
    _ = any_of
    schema: dict[str, Any] = {
        "type": "object",
        "properties": dict(properties),
        "required": list(required or []),
        "additionalProperties": False,
    }
    return schema


STRING = {"type": "string"}
STRING_ARRAY = {"type": "array", "items": {"type": "string"}}
STRING_LIST = STRING_ARRAY
INTEGER = {"type": "integer"}
BOOLEAN = {"type": "boolean"}
OBJECT = {"type": "object", "additionalProperties": True}
SECURITIES = {
    "type": "array",
    "items": {"type": "string"},
    "description": "Bloomberg securities. For one security, pass a one-item array such as ['AAPL US Equity'].",
}
FIELDS = {
    "type": "array",
    "items": {"type": "string"},
    "description": "Bloomberg field mnemonics such as PX_LAST or CUR_MKT_CAP.",
}
OVERRIDES = {
    "type": "object",
    "additionalProperties": {"type": ["string", "number", "boolean"]},
    "description": "Bloomberg overrides keyed by field mnemonic. Values should be scalar strings, numbers, or booleans.",
}
ASSET_CLASS = {
    "type": "string",
    "description": "Optional asset-class hint for semantic caveats, such as equity, etf, fund, index, futures, bond, fx, option, or crypto.",
}
CALENDAR = {"type": "string", "description": "Optional exchange or market calendar label for semantic metadata."}
CURRENCY = {"type": "string", "description": "Optional currency hint for semantic metadata."}
EXCHANGE_TIMEZONE = {"type": "string", "description": "Optional exchange timezone hint, preferably an IANA timezone name."}
HISTORICAL_ADJUSTMENT = {
    "type": "string",
    "description": (
        "Explicit BDH corporate-action adjustment policy. Use raw for unadjusted history, split for split/consolidation "
        "adjustment, split_and_dividend for split plus normal/abnormal cash dividend adjustment, or terminal_default to "
        "follow the Bloomberg terminal DPDF setting. For total return analysis, prefer Bloomberg total return fields."
    ),
}
UPDATE = {
    "type": "boolean",
    "description": "Bypass the local cache and request fresh Bloomberg data.",
}
TIMEOUT_SECONDS = {"type": "integer", "description": "Per-request timeout in seconds."}
RESPONSE_MODE = {
    "type": "string",
    "description": "auto stores large results by handle; inline returns full structuredContent; handle always stores by handle.",
}
RESPONSE_FORMAT = {
    "type": "string",
    "description": "legacy keeps the current payload shape; envelope_v1 returns the bbg2pc response envelope; legacy_with_envelope adds the envelope under bbg2pc_envelope.",
}
OUTPUT_FORMAT = {
    "type": "string",
    "description": "raw keeps the current payload shape; records adds compact row records for BDP/BDH/BDS-style payloads; records_with_time_contract also labels date/timestamp fields without mutating them.",
}
BUDGET_CONFIRM = {
    "type": "string",
    "description": "Confirmation token returned by the budget guard for an intentionally large Bloomberg request.",
}
TIMEZONE_HINT = {
    "type": "string",
    "description": "Timezone semantics label for the output, such as raw, UTC, exchange, or an IANA timezone. Raw timestamps are preserved.",
}
USER_TIMEZONE = {
    "type": "string",
    "description": "Optional IANA timezone for user-display labels such as timestamp_user. Raw timestamps are preserved.",
}
SESSION_DATE = {
    "type": "string",
    "description": "Optional YYYY-MM-DD trading-session label for downstream alignment. It does not mutate raw timestamps.",
}
HISTORY_SEMANTIC_HINTS = {
    "asset_class": ASSET_CLASS,
    "asset_type": ASSET_CLASS,
    "currency": CURRENCY,
    "ccy": CURRENCY,
    "calendar": CALENDAR,
    "timezone": TIMEZONE_HINT,
    "user_timezone": USER_TIMEZONE,
    "display_timezone": USER_TIMEZONE,
    "exchange_timezone": EXCHANGE_TIMEZONE,
    "session_date": SESSION_DATE,
}
REFERENCE_SEMANTIC_HINTS = dict(HISTORY_SEMANTIC_HINTS)
INTRADAY_SEMANTIC_HINTS = dict(HISTORY_SEMANTIC_HINTS)

TOOLS: list[dict[str, Any]] = [
    {
        "name": "bbg_health",
        "description": "Check bridge liveness and Bloomberg Desktop API health.",
        "inputSchema": schema_object({}),
    },
    {
        "name": "bbg_runtime_capabilities",
        "description": "Report local runtime capabilities, BQL gate status, and the supported Bloomberg coverage model.",
        "inputSchema": schema_object({"response_mode": RESPONSE_MODE}),
    },
    {
        "name": "bbg_tool_catalog",
        "description": "Return the machine-readable Bloomberg MCP capability registry, including enabled, generic-only, and gated workflows.",
        "inputSchema": schema_object(
            {
                "tool_name": STRING,
                "name": STRING,
                "status": STRING,
                "category": STRING,
                "coverage_level": STRING,
                "semantic_layer": STRING,
                "bloomberg_service": STRING,
                "entitlement_sensitive": BOOLEAN,
                "gated_only": BOOLEAN,
                "response_mode": RESPONSE_MODE,
            },
        ),
    },
    {
        "name": "bbg_coverage",
        "description": "Alias for bbg_tool_catalog.",
        "inputSchema": schema_object(
            {
                "tool_name": STRING,
                "name": STRING,
                "status": STRING,
                "category": STRING,
                "coverage_level": STRING,
                "semantic_layer": STRING,
                "bloomberg_service": STRING,
                "entitlement_sensitive": BOOLEAN,
                "gated_only": BOOLEAN,
                "response_mode": RESPONSE_MODE,
            },
        ),
    },
    {
        "name": "bbg_bdp",
        "description": "Run Bloomberg reference data / BDP style requests. Pass securities; security is accepted only as a legacy alias.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "fields": FIELDS,
                "overrides": OVERRIDES,
                **REFERENCE_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities", "fields"],
        ),
    },
    {
        "name": "bbg_bdh",
        "description": "Run Bloomberg historical data / BDH style requests. Pass securities; dates use YYYY-MM-DD.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "fields": FIELDS,
                "start_date": {"type": "string", "description": "Start date as YYYY-MM-DD."},
                "end_date": {"type": "string", "description": "End date as YYYY-MM-DD."},
                "periodicity": STRING,
                "overrides": OVERRIDES,
                "adjustment": HISTORICAL_ADJUSTMENT,
                "adjustment_policy": HISTORICAL_ADJUSTMENT,
                **HISTORY_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities", "fields", "start_date", "end_date"],
        ),
    },
    {
        "name": "bbg_price_history",
        "description": "Fetch price history through BDH with an explicit corporate-action adjustment policy.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "fields": FIELDS,
                "start_date": {"type": "string", "description": "Start date as YYYY-MM-DD."},
                "end_date": {"type": "string", "description": "End date as YYYY-MM-DD."},
                "periodicity": STRING,
                "overrides": OVERRIDES,
                "adjustment": HISTORICAL_ADJUSTMENT,
                "adjustment_policy": HISTORICAL_ADJUSTMENT,
                **HISTORY_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities", "start_date", "end_date"],
        ),
    },
    {
        "name": "bbg_corporate_action_audit",
        "description": "Compare raw, split-adjusted, and split-plus-dividend BDH histories over the same window to surface corporate-action divergence dates.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "fields": FIELDS,
                "start_date": {"type": "string", "description": "Start date as YYYY-MM-DD."},
                "end_date": {"type": "string", "description": "End date as YYYY-MM-DD."},
                "periodicity": STRING,
                "overrides": OVERRIDES,
                **HISTORY_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities", "start_date", "end_date"],
        ),
    },
    {
        "name": "bbg_total_return_history",
        "description": "Fetch total-return history using Bloomberg total-return fields rather than PX_LAST adjustment.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "field": {"type": "string", "description": "Optional explicit Bloomberg total-return field mnemonic."},
                "total_return_field": {"type": "string", "description": "Alias for field."},
                "return_type": {"type": "string", "description": "gross or net. Used only when field is omitted."},
                "series": {"type": "string", "description": "index or daily_return. Used only when field is omitted."},
                "start_date": {"type": "string", "description": "Start date as YYYY-MM-DD."},
                "end_date": {"type": "string", "description": "End date as YYYY-MM-DD."},
                "periodicity": STRING,
                "overrides": OVERRIDES,
                **HISTORY_SEMANTIC_HINTS,
                "allow_unverified_field": {
                    "type": "boolean",
                    "description": "Allow caller-supplied total-return fields outside the static candidate list.",
                },
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities", "start_date", "end_date"],
        ),
    },
    {
        "name": "bbg_bds",
        "description": "Run Bloomberg bulk data / BDS style requests. Pass securities.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "field": STRING,
                "overrides": OVERRIDES,
                **REFERENCE_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities", "field"],
        ),
    },
    {
        "name": "bbg_dividend",
        "description": "xbbg-style dividend history convenience wrapper over Bloomberg BDS dividend fields.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "typ": {"type": "string", "description": "Dividend field preset: all, dvd, or split."},
                "field": {"type": "string", "description": "Optional explicit Bloomberg BDS dividend field override."},
                "start_date": {"type": "string", "description": "Start date as YYYY-MM-DD, mapped to DVD_Start_Dt unless overridden."},
                "end_date": {"type": "string", "description": "End date as YYYY-MM-DD, mapped to DVD_End_Dt unless overridden."},
                "overrides": OVERRIDES,
                **HISTORY_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities", "start_date", "end_date"],
        ),
    },
    {
        "name": "bbg_turnover",
        "description": "xbbg-style turnover history convenience wrapper over Bloomberg BDH, defaulting to the Turnover field.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "field": {"type": "string", "description": "Optional single Bloomberg turnover field override."},
                "fields": FIELDS,
                "start_date": {"type": "string", "description": "Start date as YYYY-MM-DD."},
                "end_date": {"type": "string", "description": "End date as YYYY-MM-DD."},
                "periodicity": STRING,
                "overrides": OVERRIDES,
                **HISTORY_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities", "start_date", "end_date"],
        ),
    },
    {
        "name": "bbg_beqs",
        "description": "Bloomberg Equity Screening convenience wrapper over a schema-validated BeqsRequest.",
        "inputSchema": schema_object(
            {
                "screen": {"type": "string", "description": "Bloomberg EQS screen name."},
                "screen_name": {"type": "string", "description": "Alias for screen."},
                "asof": {"type": "string", "description": "Optional as-of date as YYYY-MM-DD."},
                "as_of_date": {"type": "string", "description": "Alias for asof."},
                "typ": {"type": "string", "description": "Bloomberg screen type, commonly PRIVATE or GLOBAL."},
                "group": {"type": "string", "description": "Bloomberg screen group, commonly General."},
                "payload": OBJECT,
                "service": STRING,
                "request_type": STRING,
                **REFERENCE_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
        ),
    },
    {
        "name": "bbg_earning",
        "description": "xbbg-style earnings breakdown convenience wrapper over Product/Geography BDS fields.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "security": STRING,
                "ticker": STRING,
                "by": {"type": "string", "description": "Product_Geo_Override, commonly Geo or Product."},
                "typ": {"type": "string", "description": "Earnings breakdown type used in PG_<typ>, commonly Revenue."},
                "field": {"type": "string", "description": "Optional explicit BDS data field override."},
                "header_field": {"type": "string", "description": "Optional explicit BDS header field override."},
                "ccy": STRING,
                "level": STRING,
                "fund_year": STRING,
                "number_of_periods": STRING,
                "overrides": OVERRIDES,
                **REFERENCE_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
        ),
    },
    {
        "name": "bbg_bsrch",
        "description": "xbbg-style Bloomberg search wrapper over //blp/exrsvc ExcelGetGridRequest when available.",
        "inputSchema": schema_object(
            {
                "domain": {"type": "string", "description": "Bloomberg search domain."},
                "overrides": OVERRIDES,
                "payload": OBJECT,
                "service": STRING,
                "request_type": STRING,
                **REFERENCE_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
        ),
    },
    {
        "name": "bbg_intraday_bars",
        "description": "Fetch Bloomberg intraday bars.",
        "inputSchema": schema_object(
            {
                "security": STRING,
                "start_datetime": STRING,
                "end_datetime": STRING,
                "event_type": STRING,
                "interval": INTEGER,
                "gap_fill_initial_bar": BOOLEAN,
                **INTRADAY_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["security", "start_datetime", "end_datetime"],
        ),
    },
    {
        "name": "bbg_bdib",
        "description": "xbbg compatibility alias for bbg_intraday_bars / bdib intraday bar requests.",
        "inputSchema": schema_object(
            {
                "security": STRING,
                "start_datetime": STRING,
                "end_datetime": STRING,
                "event_type": STRING,
                "interval": INTEGER,
                "gap_fill_initial_bar": BOOLEAN,
                **INTRADAY_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["security", "start_datetime", "end_datetime"],
        ),
    },
    {
        "name": "bbg_intraday_ticks",
        "description": "Fetch Bloomberg intraday ticks.",
        "inputSchema": schema_object(
            {
                "security": STRING,
                "event_types": STRING_LIST,
                "start_datetime": STRING,
                "end_datetime": STRING,
                "include_condition_codes": BOOLEAN,
                "include_exchange_codes": BOOLEAN,
                "include_broker_codes": BOOLEAN,
                "include_rps_codes": BOOLEAN,
                "include_bic_mic_codes": BOOLEAN,
                **INTRADAY_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["security", "event_types", "start_datetime", "end_datetime"],
        ),
    },
    {
        "name": "bbg_bdtick",
        "description": "xbbg compatibility alias for bbg_intraday_ticks / bdtick intraday tick requests.",
        "inputSchema": schema_object(
            {
                "security": STRING,
                "event_types": STRING_LIST,
                "start_datetime": STRING,
                "end_datetime": STRING,
                "include_condition_codes": BOOLEAN,
                "include_exchange_codes": BOOLEAN,
                "include_broker_codes": BOOLEAN,
                "include_rps_codes": BOOLEAN,
                "include_bic_mic_codes": BOOLEAN,
                **INTRADAY_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["security", "event_types", "start_datetime", "end_datetime"],
        ),
    },
    {
        "name": "bbg_security_master",
        "description": "Fetch conservative security-master identifier fields through Bloomberg BDP. Caller can override fields.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "fields": FIELDS,
                "overrides": OVERRIDES,
                **REFERENCE_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities"],
        ),
    },
    {
        "name": "bbg_market_snapshot",
        "description": "Fetch a point-in-time market snapshot through Bloomberg BDP default quote and identity fields.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "fields": FIELDS,
                "overrides": OVERRIDES,
                **REFERENCE_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities"],
        ),
    },
    {
        "name": "bbg_fx_snapshot",
        "description": "Fetch FX spot/quote snapshot fields through Bloomberg BDP without applying FX conversion logic.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "fields": FIELDS,
                "overrides": OVERRIDES,
                **REFERENCE_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities"],
        ),
    },
    {
        "name": "bbg_fx_history",
        "description": "Fetch FX history through BDH, defaulting to PX_LAST without applying FX conversion or fixing-source inference.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "fields": FIELDS,
                "start_date": {"type": "string", "description": "Start date as YYYY-MM-DD."},
                "end_date": {"type": "string", "description": "End date as YYYY-MM-DD."},
                "periodicity": STRING,
                "overrides": OVERRIDES,
                **HISTORY_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities", "start_date", "end_date"],
        ),
    },
    {
        "name": "bbg_index_constituents",
        "description": "Fetch index constituents through a BDS membership field, defaulting to INDX_MEMBERS.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "field": STRING,
                "overrides": OVERRIDES,
                **REFERENCE_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities"],
        ),
    },
    {
        "name": "bbg_futures_chain",
        "description": "Fetch futures chains through BDS field FUT_CHAIN by default; no active-contract or roll-series logic is applied.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "field": STRING,
                "overrides": OVERRIDES,
                **REFERENCE_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities"],
        ),
    },
    {
        "name": "bbg_futures_contracts",
        "description": "Fetch futures contract chains with optional caller-supplied contract metadata enrichment; no active-contract or roll-series logic is applied.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "field": {"type": "string", "description": "Alias for chain_field."},
                "chain_field": {"type": "string", "description": "Bloomberg BDS chain field, defaulting to FUT_CHAIN."},
                "contracts": {"type": "array", "items": {"type": "string"}, "description": "Optional explicit futures contract securities to enrich via BDP."},
                "include_metadata": BOOLEAN,
                "enrich": BOOLEAN,
                "metadata_fields": FIELDS,
                "overrides": OVERRIDES,
                **REFERENCE_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities"],
        ),
    },
    {
        "name": "bbg_option_chain",
        "description": "Fetch option chains through a caller-supplied Bloomberg chain field; no default option-chain field is assumed.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "field": {"type": "string", "description": "Bloomberg option-chain BDS field to request. This is required because field names vary by runtime/workflow."},
                "overrides": OVERRIDES,
                **REFERENCE_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities", "field"],
        ),
    },
    {
        "name": "bbg_option_contract_snapshot",
        "description": "Fetch explicit option contract snapshot fields through Bloomberg BDP; no chain expansion or Greek normalization is applied.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "fields": FIELDS,
                "overrides": OVERRIDES,
                **REFERENCE_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities"],
        ),
    },
    {
        "name": "bbg_portfolio_data",
        "description": "Run an explicit Bloomberg portfolio-related request. The caller supplies service, request_type, and payload.",
        "inputSchema": schema_object(
            {
                "service": STRING,
                "request_type": STRING,
                "payload": OBJECT,
                **REFERENCE_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["service", "request_type", "payload"],
        ),
    },
    {
        "name": "bbg_news_search",
        "description": "Run an explicit Bloomberg news-related request. The caller supplies service, request_type, and payload.",
        "inputSchema": schema_object(
            {
                "service": STRING,
                "request_type": STRING,
                "payload": OBJECT,
                **REFERENCE_SEMANTIC_HINTS,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["service", "request_type", "payload"],
        ),
    },
    {
        "name": "bbg_index_members",
        "description": "Fetch index members. Pass securities.",
        "inputSchema": schema_object(
            {"securities": SECURITIES, "field": STRING, "overrides": OVERRIDES, **REFERENCE_SEMANTIC_HINTS, "timeout_seconds": TIMEOUT_SECONDS, "update": UPDATE, "response_mode": RESPONSE_MODE, "budget_confirm": BUDGET_CONFIRM},
            ["securities"],
        ),
    },
    {
        "name": "bbg_etf_holdings",
        "description": "Fetch ETF holdings. Pass securities.",
        "inputSchema": schema_object(
            {"securities": SECURITIES, "field": STRING, "overrides": OVERRIDES, **REFERENCE_SEMANTIC_HINTS, "timeout_seconds": TIMEOUT_SECONDS, "update": UPDATE, "response_mode": RESPONSE_MODE, "budget_confirm": BUDGET_CONFIRM},
            ["securities"],
        ),
    },
    {
        "name": "bbg_chain",
        "description": "Fetch chain tickers such as futures chains. Pass securities.",
        "inputSchema": schema_object(
            {"securities": SECURITIES, "field": STRING, "overrides": OVERRIDES, **REFERENCE_SEMANTIC_HINTS, "timeout_seconds": TIMEOUT_SECONDS, "update": UPDATE, "response_mode": RESPONSE_MODE, "budget_confirm": BUDGET_CONFIRM},
            ["securities"],
        ),
    },
    {
        "name": "bbg_bond_terms",
        "description": "Fetch conservative bond term fields through Bloomberg BDP. Caller can override fields.",
        "inputSchema": schema_object(
            {"securities": SECURITIES, "fields": FIELDS, "overrides": OVERRIDES, **REFERENCE_SEMANTIC_HINTS, "timeout_seconds": TIMEOUT_SECONDS, "update": UPDATE, "response_mode": RESPONSE_MODE, "budget_confirm": BUDGET_CONFIRM},
            ["securities"],
        ),
    },
    {
        "name": "bbg_bond_cashflows",
        "description": "Fetch bond cash-flow bulk rows through a caller-supplied Bloomberg BDS field.",
        "inputSchema": schema_object(
            {"securities": SECURITIES, "field": {"type": "string", "description": "Explicit Bloomberg BDS cash-flow field. Required because cash-flow fields vary by instrument and workflow."}, "overrides": OVERRIDES, **REFERENCE_SEMANTIC_HINTS, "timeout_seconds": TIMEOUT_SECONDS, "update": UPDATE, "response_mode": RESPONSE_MODE, "budget_confirm": BUDGET_CONFIRM},
            ["securities", "field"],
        ),
    },
    {
        "name": "bbg_bond_analytics",
        "description": "Fetch common bond analytics fields. Pass securities.",
        "inputSchema": schema_object(
            {"securities": SECURITIES, "fields": FIELDS, "overrides": OVERRIDES, **REFERENCE_SEMANTIC_HINTS, "timeout_seconds": TIMEOUT_SECONDS, "update": UPDATE, "response_mode": RESPONSE_MODE, "budget_confirm": BUDGET_CONFIRM},
            ["securities"],
        ),
    },
    {
        "name": "bbg_services",
        "description": "List Bloomberg service hints exposed by the bridge.",
        "inputSchema": schema_object({"update": UPDATE, "response_mode": RESPONSE_MODE}),
    },
    {
        "name": "bbg_capabilities",
        "description": "List live Bloomberg service capabilities and request schema digests exposed by the bridge.",
        "inputSchema": schema_object(
            {"service": STRING, "services": STRING_LIST, "timeout_seconds": TIMEOUT_SECONDS, "update": UPDATE, "response_mode": RESPONSE_MODE},
        ),
    },
    {
        "name": "bbg_schema",
        "description": "Describe a Bloomberg service or request schema.",
        "inputSchema": schema_object(
            {"service": STRING, "request_type": STRING, "timeout_seconds": TIMEOUT_SECONDS, "update": UPDATE, "response_mode": RESPONSE_MODE},
            ["service"],
        ),
    },
    {
        "name": "bbg_field_search",
        "description": "Search Bloomberg field mnemonics via //blp/apiflds FieldSearchRequest.",
        "inputSchema": schema_object(
            {"query": STRING, "timeout_seconds": TIMEOUT_SECONDS, "update": UPDATE, "response_mode": RESPONSE_MODE, "budget_confirm": BUDGET_CONFIRM},
            ["query"],
        ),
    },
    {
        "name": "bbg_field_info",
        "description": "Fetch Bloomberg field metadata via //blp/apiflds FieldInfoRequest.",
        "inputSchema": schema_object({"fields": FIELDS, "timeout_seconds": TIMEOUT_SECONDS, "update": UPDATE, "response_mode": RESPONSE_MODE, "budget_confirm": BUDGET_CONFIRM}, ["fields"]),
    },
    {
        "name": "bbg_instrument_lookup",
        "description": "Search Bloomberg instruments via //blp/instruments instrumentListRequest.",
        "inputSchema": schema_object(
            {
                "query": STRING,
                "yellow_key_filter": {
                    "type": "string",
                    "description": "Optional yellow-key filter such as Equity, Corp, Govt, Mtge, M-Mkt, Muni, Pfd, Comdty, Index, or Curncy.",
                },
                "max_results": INTEGER,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["query"],
        ),
    },
    {
        "name": "bbg_request_template",
        "description": "Generate a minimal JSON payload template and element metadata from a Bloomberg request schema.",
        "inputSchema": schema_object(
            {
                "service": STRING,
                "request_type": STRING,
                "include_optional": BOOLEAN,
                "timeout_seconds": TIMEOUT_SECONDS,
                "update": UPDATE,
                "response_mode": RESPONSE_MODE,
            },
            ["service", "request_type"],
        ),
    },
    {
        "name": "bbg_request_validate",
        "description": "Validate a generic Bloomberg request payload against the local Desktop API schema without sending the request.",
        "inputSchema": schema_object(
            {"service": STRING, "request_type": STRING, "payload": OBJECT, "timeout_seconds": TIMEOUT_SECONDS, "response_mode": RESPONSE_MODE},
            ["service", "request_type"],
        ),
    },
    {
        "name": "bbg_request",
        "description": "Run a generic Bloomberg request pass-through.",
        "inputSchema": schema_object(
            {"service": STRING, "request_type": STRING, "payload": OBJECT, "timeout_seconds": TIMEOUT_SECONDS, "update": UPDATE, "response_mode": RESPONSE_MODE, "budget_confirm": BUDGET_CONFIRM},
            ["service", "request_type"],
        ),
    },
    {
        "name": "bbg_cache_preflight",
        "description": "Estimate cache availability and budget confirmation for a Bloomberg request without sending it.",
        "inputSchema": schema_object(
            {
                "operation": STRING,
                "payload": OBJECT,
                "estimated_units": INTEGER,
                "response_mode": RESPONSE_MODE,
            },
            ["operation"],
        ),
    },
    {
        "name": "bbg_usage_summary",
        "description": "Summarize the local bbg-2pc usage ledger, cache hits, and workflow-review blocks.",
        "inputSchema": schema_object(
            {"limit": INTEGER, "response_mode": RESPONSE_MODE},
        ),
    },
    {
        "name": "bbg_mktdata_status",
        "description": "Get realtime market-data hub status.",
        "inputSchema": schema_object({}),
    },
    {
        "name": "bbg_mktdata_reset",
        "description": "Reset the realtime market-data hub connection.",
        "inputSchema": schema_object({}),
    },
    {
        "name": "bbg_watch",
        "description": "Collect a bounded number of realtime market-data SSE events. Pass securities.",
        "inputSchema": schema_object(
            {
                "securities": SECURITIES,
                "fields": FIELDS,
                "route": {"type": "string", "enum": ["stream", "subscribe"]},
                "options": STRING_LIST,
                "max_events": INTEGER,
                "timeout_seconds": TIMEOUT_SECONDS,
                "include_raw": BOOLEAN,
                "include_status": BOOLEAN,
                "response_mode": RESPONSE_MODE,
                "budget_confirm": BUDGET_CONFIRM,
            },
            ["securities", "fields"],
        ),
    },
    {
        "name": "bbg_result_get",
        "description": "Retrieve a previously stored large Bloomberg MCP result by handle.",
        "inputSchema": schema_object(
            {
                "handle": STRING,
                "mode": {"type": "string", "description": "full returns the exact payload; metadata returns envelope metadata only; slice pages a list; path returns a dotted/JSON-style path such as $.results[0].rows."},
                "path": STRING,
                "offset": INTEGER,
                "limit": INTEGER,
                "response_mode": RESPONSE_MODE,
            },
            ["handle"],
        ),
    },
]


for _tool in TOOLS:
    _schema = _tool.get("inputSchema")
    if isinstance(_schema, dict):
        _properties = _schema.get("properties")
        if isinstance(_properties, dict):
            _properties.setdefault("response_format", RESPONSE_FORMAT)
            _properties.setdefault("output_format", OUTPUT_FORMAT)


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Run the bbg-2pc MCP server")
    add_mcp_arguments(parser)
    args = parser.parse_args(list(argv) if argv is not None else None)
    return run_from_parsed_args(parser, args)


def http_main(argv: Sequence[str] | None = None) -> int:
    args = ["--transport", "streamable-http"]
    args.extend(list(argv) if argv is not None else sys.argv[1:])
    return main(args)


def add_mcp_arguments(parser: Any) -> None:
    import argparse

    parser.add_argument("--profile", default="", help="Config profile name, equivalent to BBG_PROFILE.")
    parser.add_argument("--client-env", default="", help="Explicit client.env path, equivalent to BBG_CLIENT_ENV.")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
        help="MCP transport. stdio is default; streamable-http requires the optional http dependency.",
    )
    parser.add_argument(
        "--http",
        action="store_const",
        dest="transport",
        const="streamable-http",
        help="Alias for --transport streamable-http.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Streamable HTTP bind host.")
    parser.add_argument("--port", type=int, default=8000, help="Streamable HTTP bind port.")
    parser.add_argument("--path", default="/mcp", help="Streamable HTTP MCP endpoint path.")
    parser.add_argument(
        "--stateless-http",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Use stateless Streamable HTTP sessions.",
    )
    parser.add_argument(
        "--json-response",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Prefer JSON responses for Streamable HTTP calls.",
    )
    parser.add_argument(
        "--allow-remote-http-bind",
        action="store_true",
        help="Allow Streamable HTTP to bind outside localhost. Requires explicit allowed host and origin.",
    )
    parser.add_argument(
        "--http-allowed-host",
        action="append",
        default=[],
        help="Allowed Host header for non-local Streamable HTTP binds, e.g. bbg-mcp.example.com:*.",
    )
    parser.add_argument(
        "--http-allowed-origin",
        action="append",
        default=[],
        help="Allowed Origin header for non-local Streamable HTTP binds, e.g. https://bbg-mcp.example.com.",
    )


def run_from_parsed_args(parser: Any, args: Any) -> int:
    if args.transport == "stdio":
        return run_with_options(profile=args.profile, client_env=args.client_env)

    path = normalize_http_path(args.path)
    try:
        validate_streamable_http_security(
            host=args.host,
            allow_remote_bind=bool(args.allow_remote_http_bind),
            allowed_hosts=list(args.http_allowed_host),
            allowed_origins=list(args.http_allowed_origin),
        )
    except ValueError as exc:
        parser.error(str(exc))

    return run_streamable_http_with_options(
        profile=args.profile,
        client_env=args.client_env,
        host=args.host,
        port=int(args.port),
        path=path,
        stateless_http=bool(args.stateless_http),
        json_response=bool(args.json_response),
        allow_remote_bind=bool(args.allow_remote_http_bind),
        allowed_hosts=list(args.http_allowed_host),
        allowed_origins=list(args.http_allowed_origin),
    )


if __name__ == "__main__":
    raise SystemExit(main())
