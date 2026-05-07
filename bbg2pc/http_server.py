from __future__ import annotations

import hmac
import json
import os
import secrets
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Mapping
from urllib.parse import urlparse

from bbg2pc import service as bloomberg_service

try:
    from typing import Protocol
except ImportError:  # pragma: no cover - Python < 3.8
    from typing_extensions import Protocol


class BloombergServiceProtocol(Protocol):
    def bloomberg_service_health(self) -> dict[str, Any]: ...

    def run_bdp_request(
        self,
        *,
        securities: list[str],
        fields: list[str],
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int = 300,
    ) -> dict[str, Any]: ...

    def run_bdh_request(
        self,
        *,
        securities: list[str],
        fields: list[str],
        start_date: str,
        end_date: str,
        periodicity: str = "DAILY",
        overrides: Mapping[str, Any] | None = None,
        adjustment: str | None = None,
        timeout_seconds: int = 300,
    ) -> dict[str, Any]: ...

    def run_bds_request(
        self,
        *,
        securities: list[str],
        field: str,
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int = 300,
    ) -> dict[str, Any]: ...

    def run_intraday_bar_request(
        self,
        *,
        security: str,
        event_type: str,
        interval: int,
        start_datetime: str,
        end_datetime: str,
        gap_fill_initial_bar: bool = False,
        timeout_seconds: int = 300,
    ) -> dict[str, Any]: ...

    def run_index_members_request(
        self,
        *,
        securities: list[str],
        field: str = "INDX_MEMBERS",
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int = 300,
    ) -> dict[str, Any]: ...

    def run_etf_holdings_request(
        self,
        *,
        securities: list[str],
        field: str = "ETF_UNDL_HOLDINGS",
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int = 300,
    ) -> dict[str, Any]: ...

    def run_chain_request(
        self,
        *,
        securities: list[str],
        field: str = "CHAIN_TICKERS",
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int = 300,
    ) -> dict[str, Any]: ...

    def run_bond_analytics_request(
        self,
        *,
        securities: list[str],
        fields: list[str] | None = None,
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int = 300,
    ) -> dict[str, Any]: ...

    def run_generic_request(
        self,
        *,
        service: str,
        request_type: str,
        payload: Mapping[str, Any] | None = None,
        timeout_seconds: int = 300,
    ) -> dict[str, Any]: ...

    def run_validate_request(
        self,
        *,
        service: str,
        request_type: str,
        payload: Mapping[str, Any] | None = None,
        timeout_seconds: int = 300,
    ) -> dict[str, Any]: ...

    def run_capabilities_request(
        self,
        *,
        service: str | None = None,
        services: list[str] | None = None,
        timeout_seconds: int = 300,
    ) -> dict[str, Any]: ...

    def run_template_request(
        self,
        *,
        service: str,
        request_type: str,
        include_optional: bool = False,
        timeout_seconds: int = 300,
    ) -> dict[str, Any]: ...

    def run_schema_request(
        self,
        *,
        service: str,
        request_type: str | None = None,
        timeout_seconds: int = 300,
    ) -> dict[str, Any]: ...


@dataclass(frozen=True)
class BloombergApiServerConfig:
    host: str = "127.0.0.1"
    port: int = 8787
    api_token: str | None = None
    cors_origin: str = "*"
    request_timeout_seconds: int = 300
    max_body_bytes: int = 16 * 1024 * 1024


LOCAL_HTTP_HOSTS = {"", "127.0.0.1", "localhost", "::1", "[::1]"}


def validate_http_server_security(*, host: str, cors_origin: str) -> None:
    normalized_host = str(host or "").strip().lower()
    if normalized_host in LOCAL_HTTP_HOSTS:
        return
    origin = str(cors_origin or "").strip()
    if origin in {"", "*"}:
        raise ValueError("Non-local HTTP binds require an explicit --cors-origin; wildcard CORS is only allowed for localhost binds.")


class ApiRequestError(Exception):
    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        code: str | None = None,
        origin: str = "python_http",
        retryable: bool | None = None,
        details: Mapping[str, Any] | None = None,
    ):
        super().__init__(message)
        self.status_code = int(status_code)
        self.message = str(message)
        self.code = code or _error_code_for_status(self.status_code)
        self.origin = str(origin or "python_http")
        self.retryable = _retryable_for_status(self.status_code) if retryable is None else bool(retryable)
        self.details = dict(details) if details is not None else None


def _error_payload(
    *,
    status_code: int,
    message: str,
    code: str | None = None,
    origin: str = "python_http",
    retryable: bool | None = None,
    details: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    resolved_status = int(status_code)
    resolved_code = code or _error_code_for_status(resolved_status)
    resolved_retryable = _retryable_for_status(resolved_status) if retryable is None else bool(retryable)
    return {
        "ok": False,
        "schema_version": "bbg2pc.response.v1",
        "data": None,
        "issues": [],
        "error": str(message),
        "error_info": {
            "message": str(message),
            "code": resolved_code,
            "origin": str(origin or "python_http"),
            "retryable": resolved_retryable,
            "http_status": resolved_status,
            "details": dict(details) if details is not None else None,
        },
    }


def _error_code_for_status(status_code: int) -> str:
    return {
        400: "BAD_REQUEST",
        401: "UNAUTHORIZED",
        404: "NOT_FOUND",
        405: "METHOD_NOT_ALLOWED",
        413: "PAYLOAD_TOO_LARGE",
        431: "REQUEST_HEADERS_TOO_LARGE",
        500: "INTERNAL_ERROR",
        501: "NOT_IMPLEMENTED",
        503: "BLOOMBERG_UNAVAILABLE",
        504: "BLOOMBERG_TIMEOUT",
    }.get(int(status_code), "HTTP_ERROR")


def _retryable_for_status(status_code: int) -> bool:
    return int(status_code) in {408, 429, 500, 502, 503, 504}


def build_api_token(explicit_token: str | None = None) -> str:
    if explicit_token and str(explicit_token).strip():
        return str(explicit_token).strip()
    env_token = str(os.environ.get("BBG_API_TOKEN") or "").strip()
    if env_token:
        return env_token
    return secrets.token_urlsafe(24)


def dispatch_request(
    *,
    method: str,
    raw_path: str,
    headers: Mapping[str, str] | None,
    body: bytes,
    config: BloombergApiServerConfig,
    service: BloombergServiceProtocol = bloomberg_service,
) -> tuple[int, dict[str, Any]]:
    method_name = str(method or "").upper()
    path = _normalize_path(raw_path)

    try:
        if method_name == "GET" and path == "/":
            return 200, {
                "service": "bbg-2pc",
                "version": "v1",
                "endpoints": {
                    "healthz": "GET /healthz",
                    "bbg_health": "GET /api/v1/health",
                    "bdp": "POST /api/v1/bdp",
                    "bdh": "POST /api/v1/bdh",
                    "bds": "POST /api/v1/bds",
                    "intraday_bars": "POST /api/v1/intraday-bars",
                    "index_members": "POST /api/v1/index-members",
                    "etf_holdings": "POST /api/v1/etf-holdings",
                    "chain": "POST /api/v1/chain",
                    "bond_analytics": "POST /api/v1/bond-analytics",
                    "request": "POST /api/v1/request",
                    "blp_request": "POST /api/v1/blp/request",
                    "blp_schema": "POST /api/v1/blp/schema",
                    "blp_capabilities": "GET/POST /api/v1/blp/capabilities",
                    "blp_template": "POST /api/v1/blp/template",
                    "blp_services": "GET /api/v1/blp/services",
                },
                "auth": {
                    "mode": "bearer" if config.api_token else "none",
                    "header": "Authorization: Bearer <token>",
                },
            }

        if method_name == "GET" and path == "/healthz":
            return 200, {"status": "ok", "service": "bbg-2pc"}

        if path.startswith("/api/v1/"):
            _ensure_authorized(headers, config)

        if method_name == "GET" and path == "/api/v1/health":
            return 200, service.bloomberg_service_health()

        if method_name == "POST" and path == "/api/v1/bdp":
            payload = _parse_json_body(body)
            return 200, service.run_bdp_request(
                securities=_require_string_list(payload, "securities"),
                fields=_require_string_list(payload, "fields"),
                overrides=_optional_mapping(payload.get("overrides")),
                timeout_seconds=_optional_positive_int(
                    payload.get("timeout_seconds"),
                    default=config.request_timeout_seconds,
                ),
            )

        if method_name == "POST" and path == "/api/v1/bdh":
            payload = _parse_json_body(body)
            return 200, service.run_bdh_request(
                securities=_require_string_list(payload, "securities"),
                fields=_require_string_list(payload, "fields"),
                start_date=_require_string(payload, "start_date"),
                end_date=_require_string(payload, "end_date"),
                periodicity=str(payload.get("periodicity") or "DAILY"),
                overrides=_optional_mapping(payload.get("overrides")),
                adjustment=_optional_string(payload.get("adjustment") or payload.get("adjustment_policy")),
                timeout_seconds=_optional_positive_int(
                    payload.get("timeout_seconds"),
                    default=config.request_timeout_seconds,
                ),
            )

        if method_name == "POST" and path == "/api/v1/bds":
            payload = _parse_json_body(body)
            return 200, service.run_bds_request(
                securities=_require_string_list(payload, "securities"),
                field=_require_string(payload, "field"),
                overrides=_optional_mapping(payload.get("overrides")),
                timeout_seconds=_optional_positive_int(
                    payload.get("timeout_seconds"),
                    default=config.request_timeout_seconds,
                ),
            )

        if method_name == "POST" and path == "/api/v1/intraday-bars":
            payload = _parse_json_body(body)
            return 200, service.run_intraday_bar_request(
                security=_require_string(payload, "security"),
                event_type=_require_string(payload, "event_type"),
                interval=_optional_positive_int(payload.get("interval"), default=5),
                start_datetime=_require_string(payload, "start_datetime"),
                end_datetime=_require_string(payload, "end_datetime"),
                gap_fill_initial_bar=_optional_bool(payload.get("gap_fill_initial_bar"), default=False, field_name="gap_fill_initial_bar"),
                timeout_seconds=_optional_positive_int(
                    payload.get("timeout_seconds"),
                    default=config.request_timeout_seconds,
                ),
            )

        if path in {
            "/api/v1/intraday-ticks",
            "/api/v1/mktdata/status",
            "/api/v1/mktdata/reset",
            "/api/v1/mktdata/stream",
            "/api/v1/blp/subscribe",
        }:
            raise ApiRequestError(
                501,
                f"{path} is supported by the Windows .NET server, not the Python fallback server.",
            )

        if method_name == "POST" and path == "/api/v1/index-members":
            payload = _parse_json_body(body)
            return 200, service.run_index_members_request(
                securities=_require_string_list(payload, "securities"),
                field=str(payload.get("field") or "INDX_MEMBERS"),
                overrides=_optional_mapping(payload.get("overrides")),
                timeout_seconds=_optional_positive_int(
                    payload.get("timeout_seconds"),
                    default=config.request_timeout_seconds,
                ),
            )

        if method_name == "POST" and path == "/api/v1/etf-holdings":
            payload = _parse_json_body(body)
            return 200, service.run_etf_holdings_request(
                securities=_require_string_list(payload, "securities"),
                field=str(payload.get("field") or "ETF_UNDL_HOLDINGS"),
                overrides=_optional_mapping(payload.get("overrides")),
                timeout_seconds=_optional_positive_int(
                    payload.get("timeout_seconds"),
                    default=config.request_timeout_seconds,
                ),
            )

        if method_name == "POST" and path == "/api/v1/chain":
            payload = _parse_json_body(body)
            return 200, service.run_chain_request(
                securities=_require_string_list(payload, "securities"),
                field=str(payload.get("field") or "CHAIN_TICKERS"),
                overrides=_optional_mapping(payload.get("overrides")),
                timeout_seconds=_optional_positive_int(
                    payload.get("timeout_seconds"),
                    default=config.request_timeout_seconds,
                ),
            )

        if method_name == "POST" and path == "/api/v1/bond-analytics":
            payload = _parse_json_body(body)
            return 200, service.run_bond_analytics_request(
                securities=_require_string_list(payload, "securities"),
                fields=_optional_string_list(payload.get("fields"), field_name="fields"),
                overrides=_optional_mapping(payload.get("overrides")),
                timeout_seconds=_optional_positive_int(
                    payload.get("timeout_seconds"),
                    default=config.request_timeout_seconds,
                ),
            )

        if method_name == "POST" and path in {"/api/v1/request", "/api/v1/blp/request"}:
            payload = _parse_json_body(body)
            return 200, service.run_generic_request(
                service=_require_string(payload, "service"),
                request_type=_require_string(payload, "request_type"),
                payload=_optional_mapping(payload.get("payload"), field_name="payload") or {},
                timeout_seconds=_optional_positive_int(
                    payload.get("timeout_seconds"),
                    default=config.request_timeout_seconds,
                ),
            )

        if method_name == "POST" and path == "/api/v1/blp/validate":
            payload = _parse_json_body(body)
            return 200, service.run_validate_request(
                service=_require_string(payload, "service"),
                request_type=_require_string(payload, "request_type"),
                payload=_optional_mapping(payload.get("payload"), field_name="payload") or {},
                timeout_seconds=_optional_positive_int(
                    payload.get("timeout_seconds"),
                    default=config.request_timeout_seconds,
                ),
            )

        if method_name == "GET" and path == "/api/v1/blp/capabilities":
            return 200, service.run_capabilities_request(timeout_seconds=config.request_timeout_seconds)

        if method_name == "POST" and path == "/api/v1/blp/capabilities":
            payload = _parse_json_body(body)
            requested_services = _optional_string_list(payload.get("services"), field_name="services")
            if requested_services is not None and len(requested_services) > 25:
                raise ApiRequestError(400, "services may contain at most 25 service names.")
            return 200, service.run_capabilities_request(
                service=str(payload.get("service") or "").strip() or None,
                services=requested_services,
                timeout_seconds=_optional_positive_int(
                    payload.get("timeout_seconds"),
                    default=config.request_timeout_seconds,
                ),
            )

        if method_name == "POST" and path == "/api/v1/blp/template":
            payload = _parse_json_body(body)
            return 200, service.run_template_request(
                service=_require_string(payload, "service"),
                request_type=_require_string(payload, "request_type"),
                include_optional=_optional_bool(payload.get("include_optional"), default=False, field_name="include_optional"),
                timeout_seconds=_optional_positive_int(
                    payload.get("timeout_seconds"),
                    default=config.request_timeout_seconds,
                ),
            )

        if method_name == "GET" and path == "/api/v1/blp/services":
            return 200, {
                "knownServices": [
                    "//blp/refdata",
                    "//blp/apiflds",
                    "//blp/instruments",
                    "//blp/mktdata",
                    "//blp/mktbar",
                    "//blp/news",
                    "//blp/mktnews",
                ],
                "note": (
                    "This is a hint list, not a permission list. The bridge will attempt "
                    "to open any service name supplied to /api/v1/blp/request or "
                    "/api/v1/blp/schema on the local Desktop API session."
                ),
            }

        if method_name == "POST" and path == "/api/v1/blp/schema":
            payload = _parse_json_body(body)
            return 200, service.run_schema_request(
                service=_require_string(payload, "service"),
                request_type=str(payload.get("request_type") or "").strip() or None,
                timeout_seconds=_optional_positive_int(
                    payload.get("timeout_seconds"),
                    default=config.request_timeout_seconds,
                ),
            )

        if path in {
            "/api/v1/health",
            "/api/v1/bdp",
            "/api/v1/bdh",
            "/api/v1/bds",
            "/api/v1/intraday-bars",
            "/api/v1/index-members",
            "/api/v1/etf-holdings",
            "/api/v1/chain",
            "/api/v1/bond-analytics",
            "/api/v1/request",
            "/api/v1/blp/request",
            "/api/v1/blp/validate",
            "/api/v1/blp/capabilities",
            "/api/v1/blp/template",
            "/api/v1/blp/schema",
            "/api/v1/blp/services",
        }:
            raise ApiRequestError(405, f"Method {method_name} is not allowed for {path}.")

        raise ApiRequestError(404, f"Unknown route: {path}")
    except ApiRequestError as exc:
        return exc.status_code, _error_payload(
            status_code=exc.status_code,
            message=exc.message,
            code=exc.code,
            origin=exc.origin,
            retryable=exc.retryable,
            details=exc.details,
        )
    except Exception:
        return 500, _error_payload(
            status_code=500,
            message="Internal server error.",
            code="INTERNAL_ERROR",
            origin="python_http",
            retryable=False,
        )


class BloombergApiRequestHandler(BaseHTTPRequestHandler):
    server_version = "QuantBloombergHTTP/1.0"

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._write_cors_headers()
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        return None

    def _handle(self, method: str) -> None:
        try:
            content_length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self._write_json(
                400,
                _error_payload(
                    status_code=400,
                    message="Invalid Content-Length header.",
                    code="BAD_REQUEST",
                    origin="python_http",
                    retryable=False,
                ),
            )
            return
        if content_length < 0:
            self._write_json(
                400,
                _error_payload(
                    status_code=400,
                    message="Invalid Content-Length header.",
                    code="BAD_REQUEST",
                    origin="python_http",
                    retryable=False,
                ),
            )
            return
        if content_length > self.server.config.max_body_bytes:
            self._write_json(
                413,
                _error_payload(
                    status_code=413,
                    message="Request body is too large.",
                    code="PAYLOAD_TOO_LARGE",
                    origin="python_http",
                    retryable=False,
                ),
            )
            return

        body = self.rfile.read(content_length) if content_length > 0 else b""
        status_code, payload = dispatch_request(
            method=method,
            raw_path=self.path,
            headers=self.headers,
            body=body,
            config=self.server.config,
        )
        self._write_json(status_code, payload)

    def _write_json(self, status_code: int, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self._write_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _write_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", self.server.config.cors_origin)
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")


class BloombergApiHttpServer(ThreadingHTTPServer):
    config: BloombergApiServerConfig


def run_server(config: BloombergApiServerConfig) -> None:
    server = BloombergApiHttpServer((config.host, config.port), BloombergApiRequestHandler)
    server.config = config
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def _normalize_path(raw_path: str) -> str:
    parsed = urlparse(raw_path or "/")
    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    return path


def _ensure_authorized(headers: Mapping[str, str] | None, config: BloombergApiServerConfig) -> None:
    expected_token = str(config.api_token or "").strip()
    if not expected_token:
        return
    auth_header = str((headers or {}).get("Authorization") or "")
    if not auth_header.startswith("Bearer "):
        raise ApiRequestError(401, "Missing or invalid Authorization header.")
    actual_token = auth_header[len("Bearer ") :].strip()
    if not actual_token or not hmac.compare_digest(actual_token, expected_token):
        raise ApiRequestError(401, "Invalid API token.")


def _parse_json_body(body: bytes) -> dict[str, Any]:
    if not body:
        raise ApiRequestError(400, "Request body must be JSON.")
    try:
        payload = json.loads(body.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise ApiRequestError(400, f"Invalid JSON body: {exc.msg}") from exc
    if not isinstance(payload, dict):
        raise ApiRequestError(400, "JSON body must be an object.")
    return payload


def _require_string(payload: Mapping[str, Any], field_name: str) -> str:
    value = str(payload.get(field_name) or "").strip()
    if not value:
        raise ApiRequestError(400, f"{field_name} is required.")
    return value


def _require_string_list(payload: Mapping[str, Any], field_name: str) -> list[str]:
    raw = payload.get(field_name)
    if not isinstance(raw, list):
        raise ApiRequestError(400, f"{field_name} must be a JSON array.")
    cleaned = [str(item).strip() for item in raw if str(item).strip()]
    if not cleaned:
        raise ApiRequestError(400, f"{field_name} must contain at least one non-empty value.")
    return cleaned


def _optional_mapping(value: Any, *, field_name: str = "overrides") -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ApiRequestError(400, f"{field_name} must be a JSON object.")
    return value


def _optional_string(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_positive_int(value: Any, *, default: int) -> int:
    if value in (None, ""):
        return int(default)
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ApiRequestError(400, "timeout_seconds must be an integer.") from exc
    if parsed <= 0:
        raise ApiRequestError(400, "timeout_seconds must be greater than 0.")
    return parsed


def _optional_bool(value: Any, *, default: bool, field_name: str) -> bool:
    if value is None:
        return bool(default)
    if isinstance(value, bool):
        return value
    raise ApiRequestError(400, f"{field_name} must be a boolean.")


def _optional_string_list(value: Any, *, field_name: str) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list):
        raise ApiRequestError(400, f"{field_name} must be a JSON array.")
    cleaned = [str(item).strip() for item in value if str(item).strip()]
    if not cleaned:
        raise ApiRequestError(400, f"{field_name} must contain at least one non-empty value.")
    return cleaned
