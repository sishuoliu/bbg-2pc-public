from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Mapping
from urllib import error, parse, request


@dataclass(frozen=True)
class BloombergHttpClientConfig:
    base_url: str
    api_token: str
    timeout_seconds: int = 30


class BloombergApiError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        method: str | None = None,
        path: str | None = None,
        payload: Any | None = None,
        body: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = str(message)
        self.status_code = status_code
        self.method = method
        self.path = path
        self.payload = payload
        self.body = body

    def as_dict(self) -> dict[str, Any]:
        return {
            "error": self.message,
            "status_code": self.status_code,
            "method": self.method,
            "path": self.path,
            "payload": self.payload,
            "body": self.body,
        }


class BloombergHttpClient:
    def __init__(
        self,
        base_url: str | None = None,
        api_token: str | None = None,
        *,
        timeout: int | None = None,
        timeout_seconds: int | None = None,
        session: Any | None = None,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        resolved_timeout = timeout_seconds if timeout_seconds is not None else timeout
        if resolved_timeout is None:
            resolved_timeout = 30

        normalized_base_url = (
            base_url
            or os.getenv("BBG_API_BASE_URL")
            or "http://127.0.0.1:18787"
        ).rstrip("/")
        normalized_api_token = api_token or os.getenv("BBG_API_TOKEN") or ""

        self.config = BloombergHttpClientConfig(
            base_url=normalized_base_url,
            api_token=normalized_api_token,
            timeout_seconds=int(resolved_timeout),
        )
        self.base_url = self.config.base_url
        self.api_token = self.config.api_token
        self.timeout = self.config.timeout_seconds
        self.session = session
        self._opener = opener or _default_opener_for_base_url(normalized_base_url)

    @classmethod
    def from_env(
        cls,
        *,
        base_url_env: str = "BBG_API_BASE_URL",
        token_env: str = "BBG_API_TOKEN",
        timeout_seconds: int = 30,
        session: Any | None = None,
        opener: Callable[..., Any] | None = None,
    ) -> "BloombergHttpClient":
        return cls(
            base_url=os.getenv(base_url_env),
            api_token=os.getenv(token_env),
            timeout_seconds=timeout_seconds,
            session=session,
            opener=opener,
        )

    def health(self) -> dict[str, Any] | None:
        return self._request_json("GET", "/healthz", auth=False)

    def bloomberg_health(self) -> dict[str, Any] | None:
        return self._request_json("GET", "/api/v1/health", auth=True)

    def mktdata_status(self) -> dict[str, Any] | None:
        return self._request_json("GET", "/api/v1/mktdata/status", auth=True)

    def reset_mktdata_connection(self) -> dict[str, Any] | None:
        return self._request_json("POST", "/api/v1/mktdata/reset", {}, auth=True)

    def bdp(
        self,
        securities: list[str],
        fields: list[str],
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {
            "securities": list(securities),
            "fields": list(fields),
            "overrides": dict(overrides or {}),
        }
        if timeout_seconds is not None:
            payload["timeout_seconds"] = int(timeout_seconds)
        return self._request_json(
            "POST",
            "/api/v1/bdp",
            payload,
            auth=True,
            timeout_seconds=timeout_seconds,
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
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {
            "securities": list(securities),
            "fields": list(fields),
            "start_date": start_date,
            "end_date": end_date,
            "periodicity": periodicity,
            "overrides": dict(overrides or {}),
        }
        if adjustment is not None:
            payload["adjustment"] = adjustment
        if timeout_seconds is not None:
            payload["timeout_seconds"] = int(timeout_seconds)
        return self._request_json(
            "POST",
            "/api/v1/bdh",
            payload,
            auth=True,
            timeout_seconds=timeout_seconds,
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
        )

    def bds(
        self,
        securities: list[str],
        field: str,
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {
            "securities": list(securities),
            "field": field,
            "overrides": dict(overrides or {}),
        }
        if timeout_seconds is not None:
            payload["timeout_seconds"] = int(timeout_seconds)
        return self._request_json(
            "POST",
            "/api/v1/bds",
            payload,
            auth=True,
            timeout_seconds=timeout_seconds,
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
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {
            "security": security,
            "event_type": event_type,
            "interval": int(interval),
            "start_datetime": start_datetime,
            "end_datetime": end_datetime,
            "gap_fill_initial_bar": bool(gap_fill_initial_bar),
        }
        if timeout_seconds is not None:
            payload["timeout_seconds"] = int(timeout_seconds)
        return self._request_json(
            "POST",
            "/api/v1/intraday-bars",
            payload,
            auth=True,
            timeout_seconds=timeout_seconds,
        )

    def intraday_ticks(
        self,
        security: str,
        event_types: list[str],
        start_datetime: str,
        end_datetime: str,
        timeout_seconds: int | None = None,
        **flags: Any,
    ) -> dict[str, Any] | None:
        payload = {
            "security": security,
            "event_types": list(event_types),
            "start_datetime": start_datetime,
            "end_datetime": end_datetime,
        }
        payload.update(flags)
        if timeout_seconds is not None:
            payload["timeout_seconds"] = int(timeout_seconds)
        return self._request_json(
            "POST",
            "/api/v1/intraday-ticks",
            payload,
            auth=True,
            timeout_seconds=timeout_seconds,
        )

    def index_members(
        self,
        securities: list[str],
        field: str = "INDX_MEMBERS",
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {
            "securities": list(securities),
            "field": field,
        }
        if overrides:
            payload["overrides"] = dict(overrides)
        if timeout_seconds is not None:
            payload["timeout_seconds"] = int(timeout_seconds)
        return self._request_json(
            "POST",
            "/api/v1/index-members",
            payload,
            auth=True,
            timeout_seconds=timeout_seconds,
        )

    def etf_holdings(
        self,
        securities: list[str],
        field: str = "ETF_UNDL_HOLDINGS",
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {
            "securities": list(securities),
            "field": field,
        }
        if overrides:
            payload["overrides"] = dict(overrides)
        if timeout_seconds is not None:
            payload["timeout_seconds"] = int(timeout_seconds)
        return self._request_json(
            "POST",
            "/api/v1/etf-holdings",
            payload,
            auth=True,
            timeout_seconds=timeout_seconds,
        )

    def chain(
        self,
        securities: list[str],
        field: str = "CHAIN_TICKERS",
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {
            "securities": list(securities),
            "field": field,
        }
        if overrides:
            payload["overrides"] = dict(overrides)
        if timeout_seconds is not None:
            payload["timeout_seconds"] = int(timeout_seconds)
        return self._request_json(
            "POST",
            "/api/v1/chain",
            payload,
            auth=True,
            timeout_seconds=timeout_seconds,
        )

    def bond_analytics(
        self,
        securities: list[str],
        fields: list[str] | None = None,
        overrides: Mapping[str, Any] | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {"securities": list(securities)}
        if fields:
            payload["fields"] = list(fields)
        if overrides:
            payload["overrides"] = dict(overrides)
        if timeout_seconds is not None:
            payload["timeout_seconds"] = int(timeout_seconds)
        return self._request_json(
            "POST",
            "/api/v1/bond-analytics",
            payload,
            auth=True,
            timeout_seconds=timeout_seconds,
        )

    def request(
        self,
        service: str,
        request_type: str,
        payload: Mapping[str, Any],
        timeout_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        body: dict[str, Any] = {
            "service": service,
            "request_type": request_type,
            "payload": dict(payload),
        }
        if timeout_seconds is not None:
            body["timeout_seconds"] = int(timeout_seconds)
        return self._request_json(
            "POST",
            "/api/v1/blp/request",
            body,
            auth=True,
            timeout_seconds=timeout_seconds,
        )

    def validate_request(
        self,
        service: str,
        request_type: str,
        payload: Mapping[str, Any],
        timeout_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        body: dict[str, Any] = {
            "service": service,
            "request_type": request_type,
            "payload": dict(payload),
        }
        if timeout_seconds is not None:
            body["timeout_seconds"] = int(timeout_seconds)
        return self._request_json(
            "POST",
            "/api/v1/blp/validate",
            body,
            auth=True,
            timeout_seconds=timeout_seconds,
        )

    def services(self) -> dict[str, Any] | None:
        return self._request_json("GET", "/api/v1/blp/services", auth=True)

    def capabilities(
        self,
        service: str | None = None,
        services: list[str] | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        if service or services:
            body: dict[str, Any] = {}
            if service:
                body["service"] = service
            if services:
                body["services"] = list(services)
            if timeout_seconds is not None:
                body["timeout_seconds"] = int(timeout_seconds)
            return self._request_json(
                "POST",
                "/api/v1/blp/capabilities",
                body,
                auth=True,
                timeout_seconds=timeout_seconds,
            )
        return self._request_json(
            "GET",
            "/api/v1/blp/capabilities",
            auth=True,
            timeout_seconds=timeout_seconds,
        )

    def schema(
        self,
        service: str,
        request_type: str | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {"service": service}
        if request_type:
            payload["request_type"] = request_type
        if timeout_seconds is not None:
            payload["timeout_seconds"] = int(timeout_seconds)
        return self._request_json(
            "POST",
            "/api/v1/blp/schema",
            payload,
            auth=True,
            timeout_seconds=timeout_seconds,
        )

    def request_template(
        self,
        service: str,
        request_type: str,
        include_optional: bool = False,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {
            "service": service,
            "request_type": request_type,
            "include_optional": bool(include_optional),
        }
        if timeout_seconds is not None:
            payload["timeout_seconds"] = int(timeout_seconds)
        return self._request_json(
            "POST",
            "/api/v1/blp/template",
            payload,
            auth=True,
            timeout_seconds=timeout_seconds,
        )

    def field_search(
        self,
        query: str,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        return self.request(
            service="//blp/apiflds",
            request_type="FieldSearchRequest",
            payload={"searchSpec": str(query)},
            timeout_seconds=timeout_seconds,
        )

    def field_info(
        self,
        fields: list[str],
        timeout_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        return self.request(
            service="//blp/apiflds",
            request_type="FieldInfoRequest",
            payload={"id": list(fields)},
            timeout_seconds=timeout_seconds,
        )

    def instrument_lookup(
        self,
        query: str,
        yellow_key_filter: str | None = None,
        max_results: int | None = None,
        timeout_seconds: int | None = None,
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
        )

    def stream_mktdata(
        self,
        securities: list[str],
        fields: list[str],
        options: list[str] | None = None,
        max_events: int = 10,
        timeout_seconds: int = 30,
    ) -> Iterator[dict[str, Any]]:
        payload = {
            "securities": list(securities),
            "fields": list(fields),
            "options": list(options or ["interval=1"]),
            "max_events": max_events,
            "timeout_seconds": timeout_seconds,
        }
        yield from self._stream_sse(
            "/api/v1/mktdata/stream",
            payload,
            timeout_seconds=timeout_seconds,
        )

    def subscribe(
        self,
        securities: list[str],
        fields: list[str],
        service: str = "//blp/mktdata",
        options: list[str] | None = None,
        max_events: int = 10,
        timeout_seconds: int = 30,
    ) -> Iterator[dict[str, Any]]:
        payload = {
            "service": service,
            "securities": list(securities),
            "fields": list(fields),
            "options": list(options or ["interval=1"]),
            "max_events": max_events,
            "timeout_seconds": timeout_seconds,
        }
        yield from self._stream_sse(
            "/api/v1/blp/subscribe",
            payload,
            timeout_seconds=timeout_seconds,
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_payload: dict[str, Any] | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        return self._request_json(
            method,
            path,
            json_payload,
            auth=True,
            timeout_seconds=timeout_seconds,
        )

    def _request_json(
        self,
        method: str,
        path: str,
        payload: Mapping[str, Any] | None = None,
        auth: bool = False,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        headers = {"Content-Type": "application/json"}
        if auth:
            self._apply_auth(headers)

        request_timeout = int(timeout_seconds) if timeout_seconds is not None else self.timeout
        if self.session is not None:
            response = self.session.request(
                method=method,
                url=self.base_url + path,
                headers=headers,
                json=dict(payload) if payload is not None else None,
                timeout=request_timeout,
            )
            try:
                response.raise_for_status()
            except Exception as exc:
                raise self._api_error_from_session_response(
                    exc,
                    method=method,
                    path=path,
                    response=response,
                ) from exc
            return self._normalize_response_payload(response.json(), method=method, path=path)

        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with self._opener(req, timeout=request_timeout) as response:
                content = response.read().decode("utf-8")
        except error.HTTPError as exc:
            detail = exc.read().decode("utf-8")
            raise self._api_error_from_http_error(exc, method=method, path=path, body=detail) from exc

        if not content:
            return None

        return self._normalize_response_payload(json.loads(content), method=method, path=path)

    def _normalize_response_payload(self, payload: Any, *, method: str | None = None, path: str | None = None) -> Any:
        if not isinstance(payload, dict):
            return payload
        if payload.get("ok") is False:
            raise BloombergApiError(
                _error_message_from_payload(payload),
                status_code=_status_code_from_payload(payload),
                method=method,
                path=path,
                payload=payload,
            )
        if payload.get("ok") is True and "data" in payload:
            data = payload.get("data")
            if data is None or isinstance(data, dict):
                return data
        return payload

    def _api_error_from_http_error(
        self,
        exc: error.HTTPError,
        *,
        method: str,
        path: str,
        body: str,
    ) -> BloombergApiError:
        payload = _decode_json_object(body)
        message = _error_message_from_payload(payload) if payload is not None else (body or str(exc))
        return BloombergApiError(
            message,
            status_code=int(exc.code),
            method=method,
            path=path,
            payload=payload,
            body=body,
        )

    def _api_error_from_session_response(
        self,
        exc: Exception,
        *,
        method: str,
        path: str,
        response: Any,
    ) -> BloombergApiError:
        payload: Any | None = None
        body: str | None = None
        try:
            payload = response.json()
        except Exception:
            text = getattr(response, "text", None)
            body = str(text) if text is not None else None
            payload = _decode_json_object(body or "")
        status_code = _optional_int(getattr(response, "status_code", None))
        message = _error_message_from_payload(payload) if isinstance(payload, dict) else (body or str(exc))
        return BloombergApiError(
            message,
            status_code=status_code,
            method=method,
            path=path,
            payload=payload,
            body=body,
        )

    def _stream_sse(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        timeout_seconds: int | None = None,
    ) -> Iterator[dict[str, Any]]:
        headers = {"Content-Type": "application/json"}
        self._apply_auth(headers)
        req = request.Request(
            self.base_url + path,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )

        try:
            request_timeout = int(timeout_seconds) if timeout_seconds is not None else self.timeout
            response = self._opener(req, timeout=request_timeout)
        except error.HTTPError as exc:
            detail = exc.read().decode("utf-8")
            raise self._api_error_from_http_error(exc, method="POST", path=path, body=detail) from exc

        event_name = None
        data_lines: list[str] = []

        try:
            for raw_line in response:
                line = raw_line.decode("utf-8").rstrip("\r\n")

                if not line:
                    if data_lines:
                        data_text = "\n".join(data_lines)
                        try:
                            payload_obj: Any = json.loads(data_text)
                        except ValueError:
                            payload_obj = data_text
                        yield {"event": event_name or "message", "data": payload_obj}
                    event_name = None
                    data_lines = []
                    continue

                if line.startswith(":"):
                    yield {"event": "comment", "data": line[1:].strip()}
                    continue

                if line.startswith("event:"):
                    event_name = line.split(":", 1)[1].strip()
                    continue

                if line.startswith("data:"):
                    data_lines.append(line.split(":", 1)[1].strip())
            if data_lines:
                data_text = "\n".join(data_lines)
                try:
                    payload_obj: Any = json.loads(data_text)
                except ValueError:
                    payload_obj = data_text
                yield {"event": event_name or "message", "data": payload_obj}
        finally:
            response.close()

    def _apply_auth(self, headers: dict[str, str]) -> None:
        if not self.api_token:
            raise RuntimeError("BBG_API_TOKEN is not set.")
        headers["Authorization"] = "Bearer " + self.api_token


def _decode_json_object(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def _default_opener_for_base_url(base_url: str) -> Callable[..., Any]:
    if _should_bypass_proxy_for_url(base_url):
        return request.build_opener(request.ProxyHandler({})).open
    return request.urlopen


def _should_bypass_proxy_for_url(base_url: str) -> bool:
    if _env_truthy("BBG_API_USE_PROXY") or _env_truthy("BBG2PC_API_USE_PROXY"):
        return False

    hostname = parse.urlparse(base_url).hostname
    if hostname is None:
        return False

    normalized = hostname.strip().lower()
    return normalized in {"localhost", "127.0.0.1", "::1"}


def _env_truthy(name: str) -> bool:
    value = os.getenv(name)
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _error_message_from_payload(payload: Any) -> str:
    if isinstance(payload, dict):
        error_info = payload.get("error_info")
        if isinstance(error_info, dict) and error_info.get("message"):
            return str(error_info["message"])
        error_value = payload.get("error")
        if isinstance(error_value, dict) and error_value.get("message"):
            return str(error_value["message"])
        if isinstance(error_value, str) and error_value:
            return error_value
        for key in ("error", "message", "detail"):
            value = payload.get(key)
            if value:
                return str(value)
    return "Bloomberg API request failed."


def _status_code_from_payload(payload: Any) -> int | None:
    if not isinstance(payload, dict):
        return None
    for key in ("status", "status_code"):
        parsed = _optional_int(payload.get(key))
        if parsed is not None:
            return parsed
    error_info = payload.get("error_info")
    if isinstance(error_info, dict):
        parsed = _optional_int(error_info.get("http_status") or error_info.get("status_code"))
        if parsed is not None:
            return parsed
    error_value = payload.get("error")
    if isinstance(error_value, dict):
        parsed = _optional_int(error_value.get("http_status") or error_value.get("status_code"))
        if parsed is not None:
            return parsed
    return None


def _optional_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
