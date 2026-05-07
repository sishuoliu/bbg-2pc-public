from __future__ import annotations

import contextlib
import shlex
import socket
import subprocess
import time
from dataclasses import dataclass, field
from typing import Iterator, Sequence
from urllib import request


DEFAULT_SSH_OPTIONS: tuple[tuple[str, str], ...] = (
    ("ExitOnForwardFailure", "yes"),
    ("ServerAliveInterval", "30"),
    ("BatchMode", "yes"),
    ("ConnectTimeout", "10"),
)


@dataclass(frozen=True)
class SshTunnelConfig:
    target: str
    local_host: str = "127.0.0.1"
    local_port: int = 18787
    remote_host: str = "127.0.0.1"
    remote_port: int = 8787
    ready_timeout_seconds: float = 10.0
    ssh_executable: str = "ssh"
    ssh_options: tuple[str, ...] = field(default_factory=tuple)

    @property
    def base_url(self) -> str:
        return f"http://{self.local_host}:{self.local_port}"


def is_tcp_port_open(host: str, port: int, timeout_seconds: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout_seconds):
            return True
    except OSError:
        return False


def find_free_tcp_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind((host, 0))
        return int(listener.getsockname()[1])


def is_http_health_ready(base_url: str, timeout_seconds: float = 1.0) -> bool:
    try:
        with request.urlopen(base_url.rstrip("/") + "/healthz", timeout=timeout_seconds) as response:
            return response.status == 200
    except Exception:
        return False


def build_ssh_tunnel_command(config: SshTunnelConfig) -> list[str]:
    forward = (
        f"{config.local_host}:{int(config.local_port)}:"
        f"{config.remote_host}:{int(config.remote_port)}"
    )
    ssh_options = tuple(config.ssh_options)
    return [
        config.ssh_executable,
        "-N",
        "-L",
        forward,
        *default_ssh_options(ssh_options),
        *ssh_options,
        config.target,
    ]


def wait_for_http_health(base_url: str, timeout_seconds: float) -> bool:
    deadline = time.monotonic() + float(timeout_seconds)
    while time.monotonic() < deadline:
        if is_http_health_ready(base_url):
            return True
        time.sleep(0.2)
    return False


@contextlib.contextmanager
def ensure_ssh_tunnel(config: SshTunnelConfig) -> Iterator[bool]:
    """Ensure a local SSH tunnel exists for the lifetime of the context.

    Yields True when this process started a tunnel, False when an existing
    listener/server was already usable.
    """

    if is_http_health_ready(config.base_url):
        yield False
        return

    if is_tcp_port_open(config.local_host, config.local_port):
        raise RuntimeError(
            f"{config.local_host}:{config.local_port} is already in use, "
            "but /healthz did not respond."
        )

    process = subprocess.Popen(
        build_ssh_tunnel_command(config),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        if wait_for_http_health(config.base_url, config.ready_timeout_seconds):
            yield True
            return

        stderr = ""
        if process.poll() is not None and process.stderr is not None:
            stderr = process.stderr.read().strip()
        raise RuntimeError(
            "SSH tunnel did not become ready before timeout."
            + (f" ssh stderr: {stderr}" if stderr else "")
        )
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)


def normalize_ssh_options(options: Sequence[str] | None) -> tuple[str, ...]:
    normalized: list[str] = []
    for option in options or ():
        if not option:
            continue
        normalized.extend(shlex.split(option))
    return tuple(normalized)


def default_ssh_options(explicit_options: Sequence[str]) -> tuple[str, ...]:
    explicit_keys = explicit_ssh_option_keys(explicit_options)
    defaults: list[str] = []
    for key, value in DEFAULT_SSH_OPTIONS:
        if key.lower() in explicit_keys:
            continue
        defaults.extend(["-o", f"{key}={value}"])
    return tuple(defaults)


def explicit_ssh_option_keys(options: Sequence[str]) -> set[str]:
    keys: set[str] = set()
    index = 0
    while index < len(options):
        option = options[index]
        if option == "-o" and index + 1 < len(options):
            key = ssh_config_option_key(options[index + 1])
            if key:
                keys.add(key)
            index += 2
            continue
        if option.startswith("-o") and len(option) > 2:
            key = ssh_config_option_key(option[2:])
            if key:
                keys.add(key)
        index += 1
    return keys


def ssh_config_option_key(option: str) -> str:
    text = option.strip()
    if not text:
        return ""
    separator = text.find("=")
    if separator >= 0:
        return text[:separator].strip().lower()
    return text.split(None, 1)[0].strip().lower()
