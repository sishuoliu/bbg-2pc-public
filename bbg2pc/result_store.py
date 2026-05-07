from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from bbg2pc.config import default_user_config_dir


@dataclass(frozen=True)
class StoredResult:
    handle: str
    path: Path
    created_at: str
    payload_sha256: str
    byte_size: int
    row_count: int | None
    preview: Any


class ResultStore:
    def __init__(self, state_dir: Path | None = None, *, clock: Any | None = None) -> None:
        self.state_dir = state_dir or default_state_dir()
        self.clock = clock or time.time

    @property
    def results_dir(self) -> Path:
        return self.state_dir / "results"

    def put(self, payload: Any) -> StoredResult:
        encoded = encode_json(payload)
        payload_sha256 = hashlib.sha256(encoded).hexdigest()
        created_epoch = float(self.clock())
        created_at = format_epoch(created_epoch)
        day = created_at[:10]
        handle_seed = f"{created_at}:{payload_sha256}:{os.getpid()}".encode("utf-8")
        handle = hashlib.sha256(handle_seed).hexdigest()[:32]
        directory = self.results_dir / day
        path = directory / f"{handle}.json"
        envelope = {
            "handle": handle,
            "created_at": created_at,
            "payload_sha256": payload_sha256,
            "byte_size": len(encoded),
            "row_count": count_rows(payload),
            "payload": payload,
        }
        directory.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp_path.write_bytes(encode_json(envelope))
        tmp_path.replace(path)
        return StoredResult(
            handle=handle,
            path=path,
            created_at=created_at,
            payload_sha256=payload_sha256,
            byte_size=len(encoded),
            row_count=count_rows(payload),
            preview=preview_payload(payload),
        )

    def get(self, handle: str) -> dict[str, Any]:
        clean = normalize_handle(handle)
        for path in self.results_dir.glob(f"*/{clean}.json"):
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                return payload
        raise FileNotFoundError(f"Result handle not found: {clean}")


def default_state_dir() -> Path:
    state_dir = (
        os.getenv("BBG2PC_STATE_DIR")
        or os.getenv("BBG_USAGE_STATE_DIR")
        or os.getenv("BBG_STATE_DIR")
    )
    return Path(state_dir).expanduser() if state_dir else default_user_config_dir() / "state"


def normalize_handle(handle: str) -> str:
    clean = str(handle or "").strip()
    if not clean or len(clean) > 128 or any(char not in "0123456789abcdefABCDEF-" for char in clean):
        raise ValueError("Invalid result handle.")
    return clean


def encode_json(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def count_rows(payload: Any) -> int | None:
    if isinstance(payload, list):
        return len(payload)
    if isinstance(payload, Mapping):
        for key in ("rows", "events", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return len(value)
        messages = payload.get("messages")
        if isinstance(messages, list):
            return len(messages)
    return None


def preview_payload(payload: Any, *, max_items: int = 5) -> Any:
    if isinstance(payload, list):
        return payload[:max_items]
    if isinstance(payload, Mapping):
        preview: dict[str, Any] = {}
        for key, value in payload.items():
            if isinstance(value, list):
                preview[str(key)] = value[:max_items]
            elif isinstance(value, Mapping):
                preview[str(key)] = dict(list(value.items())[:max_items])
            else:
                preview[str(key)] = value
            if len(preview) >= max_items:
                break
        return preview
    return payload


def format_epoch(value: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(value))
