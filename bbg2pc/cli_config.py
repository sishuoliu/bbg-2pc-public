from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

from bbg2pc.cli_client import default_client_args, resolve_ssh_target, resolve_tunnel_config
from bbg2pc.client import BloombergHttpClient
from bbg2pc.config import (
    client_env_path_for_profile,
    default_client_env_paths,
    effective_client_env,
    loaded_client_env_paths,
    normalize_profile_name,
    parse_env_file,
    profile_from_env,
    redact_env,
    windows_private_acl_repair_command,
    write_private_env_file,
)
from bbg2pc.tunnel import (
    SshTunnelConfig,
    build_ssh_tunnel_command,
    default_ssh_options,
    find_free_tcp_port,
    ensure_ssh_tunnel,
    is_http_health_ready,
    is_tcp_port_open,
    normalize_ssh_options,
)


def add_init_subparsers(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser("init", help="Create local bbg-2pc client and MCP config")
    init_subparsers = parser.add_subparsers(dest="init_command", required=True)

    ssh_client = init_subparsers.add_parser(
        "ssh-client",
        help="Create client.env for a non-Bloomberg machine that reaches a Bloomberg workstation by SSH tunnel",
    )
    add_env_write_options(ssh_client)
    ssh_client.add_argument("--api-token", default="")
    ssh_client.add_argument("--from-server-env", default="")
    ssh_client.add_argument(
        "--from-remote-server-env",
        default="",
        help="Read BBG_API_TOKEN from a server.env file on the SSH target without printing it.",
    )
    ssh_client.add_argument("--base-url", default="http://127.0.0.1:18787")
    ssh_client.add_argument("--ssh-target", default="")
    ssh_client.add_argument("--ssh-host", default="")
    ssh_client.add_argument("--ssh-user", default="")
    ssh_client.add_argument("--ssh-port", default="22")
    ssh_client.add_argument("--identity-file", default="")
    ssh_client.add_argument("--local-host", default="127.0.0.1")
    ssh_client.add_argument("--local-port", default="18787")
    ssh_client.add_argument("--remote-host", default="127.0.0.1")
    ssh_client.add_argument("--remote-port", default="8787")
    ssh_client.add_argument("--ssh-option", action="append", default=[])
    ssh_client.set_defaults(init_handler=handle_init_ssh_client)

    local_client = init_subparsers.add_parser(
        "local-client",
        aliases=["local-mcp"],
        help="Create client.env for an agent running on the same machine as the bridge server",
    )
    add_env_write_options(local_client)
    local_client.add_argument("--api-token", default="")
    local_client.add_argument("--from-server-env", default="")
    local_client.add_argument("--base-url", default="http://127.0.0.1:8787")
    local_client.add_argument("--timeout", default="30")
    local_client.set_defaults(init_handler=handle_init_local_client)

    server_env = init_subparsers.add_parser(
        "server-env",
        aliases=["local-server"],
        help="Create build/runtime/server.env for the Bloomberg workstation server",
    )
    server_env.add_argument("--path", default="", help="Explicit server.env output path.")
    server_env.add_argument("--overwrite", action="store_true")
    server_env.add_argument("--api-token", default="")
    server_env.add_argument("--no-generate-token", action="store_true", help="Write a placeholder token instead.")
    server_env.add_argument("--listen-host", default="127.0.0.1")
    server_env.add_argument("--port", default="8787")
    server_env.add_argument("--request-timeout-seconds", default="300")
    server_env.add_argument("--max-body-bytes", default="16777216")
    server_env.add_argument(
        "--allow-remote-bind",
        action="store_true",
        help="Allow the .NET bridge to bind a non-loopback host. Use only behind an authenticated gateway/private network.",
    )
    server_env.add_argument("--print-token", action="store_true")
    server_env.set_defaults(init_handler=handle_init_server_env)

    mcp_config = init_subparsers.add_parser("mcp-config", help="Print or write an MCP client config snippet")
    mcp_config.add_argument("--profile", default="")
    mcp_config.add_argument("--name", default="bbg-2pc")
    mcp_config.add_argument("--command", dest="mcp_command", default="bbg-mcp")
    mcp_config.add_argument("--output", default="")
    mcp_config.add_argument("--overwrite", action="store_true")
    mcp_config.set_defaults(init_handler=handle_init_mcp_config)


def add_config_subparsers(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser("config", help="Inspect bbg-2pc client configuration")
    config_subparsers = parser.add_subparsers(dest="config_command", required=True)

    paths = config_subparsers.add_parser("paths", help="Show config search paths")
    paths.add_argument("--profile", default="")
    paths.set_defaults(config_handler=handle_config_paths)

    show = config_subparsers.add_parser("show", help="Show effective client config")
    show.add_argument("--profile", default="")
    show.add_argument("--secrets", action="store_true", help="Print secret values instead of redacting them.")
    show.set_defaults(config_handler=handle_config_show)

    doctor = config_subparsers.add_parser("doctor", help="Diagnose client config and optionally run a live health check")
    doctor.add_argument("--profile", default="")
    doctor.add_argument("--live", action="store_true")
    doctor.set_defaults(config_handler=handle_config_doctor)


def add_env_write_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--profile", default="")
    parser.add_argument("--path", default="", help="Explicit client.env output path.")
    parser.add_argument("--overwrite", action="store_true")


def run_init_command(args: argparse.Namespace) -> int:
    return int(args.init_handler(args))


def run_config_command(args: argparse.Namespace) -> int:
    return int(args.config_handler(args))


def handle_init_ssh_client(args: argparse.Namespace) -> int:
    profile = resolve_profile(args.profile)
    api_token = resolve_token_arg(
        args.api_token,
        from_server_env=args.from_server_env,
        from_remote_server_env=args.from_remote_server_env,
        ssh_args=args,
    )
    values = {
        "BBG_API_BASE_URL": args.base_url,
        "BBG_API_TOKEN": api_token or "replace-with-server-token",
        "BBG_SSH_TARGET": args.ssh_target,
        "BBG_SSH_HOST": args.ssh_host,
        "BBG_SSH_USER": args.ssh_user,
        "BBG_SSH_PORT": args.ssh_port,
        "BBG_SSH_IDENTITY_FILE": args.identity_file,
        "BBG_SSH_OPTIONS": " ".join(args.ssh_option) if args.ssh_option else "",
        "BBG_TUNNEL_LOCAL_HOST": args.local_host,
        "BBG_TUNNEL_LOCAL_PORT": args.local_port,
        "BBG_TUNNEL_REMOTE_HOST": args.remote_host,
        "BBG_TUNNEL_REMOTE_PORT": args.remote_port,
    }
    path = client_env_path_for_profile(profile, args.path or None)
    write_private_env_file(path, values, overwrite=args.overwrite, title="bbg-2pc SSH client config")
    print_json(
        {
            "status": "written",
            "path": str(path),
            "profile": profile or "default",
            "ready": bool(api_token),
            "tokenSource": token_source(args, api_token),
            "next": [
                "bbg config doctor --live" if not profile else f"BBG_PROFILE={profile} bbg config doctor --live",
                "bbg mcp",
            ],
        }
    )
    return 0


def handle_init_local_client(args: argparse.Namespace) -> int:
    profile = resolve_profile(args.profile)
    api_token = resolve_token_arg(args.api_token, from_server_env=args.from_server_env)
    values = {
        "BBG_API_BASE_URL": args.base_url,
        "BBG_API_TOKEN": api_token or "replace-with-server-token",
        "BBG_API_TIMEOUT": args.timeout,
        "BBG_NO_TUNNEL": "1",
    }
    path = client_env_path_for_profile(profile, args.path or None)
    write_private_env_file(path, values, overwrite=args.overwrite, title="bbg-2pc local client/MCP config")
    print_json(
        {
            "status": "written",
            "path": str(path),
            "profile": profile or "default",
            "ready": bool(api_token),
            "next": [
                "bbg config doctor --live" if not profile else f"BBG_PROFILE={profile} bbg config doctor --live",
                "bbg mcp",
            ],
        }
    )
    return 0


def handle_init_server_env(args: argparse.Namespace) -> int:
    token = args.api_token or ("replace-with-a-strong-random-token" if args.no_generate_token else generate_api_token())
    path = Path(args.path).expanduser() if args.path else default_server_env_path()
    values = {
        "BBG_API_LISTEN_HOST": args.listen_host,
        "BBG_API_PORT": str(args.port),
        "BBG_API_TOKEN": token,
        "BBG_API_REQUEST_TIMEOUT_SECONDS": str(args.request_timeout_seconds),
        "BBG_API_MAX_BODY_BYTES": str(args.max_body_bytes),
    }
    if getattr(args, "allow_remote_bind", False):
        values["BBG_API_ALLOW_REMOTE_BIND"] = "1"
    write_private_env_file(
        path,
        values,
        overwrite=args.overwrite,
        title="bbg-2pc Bloomberg workstation server config",
    )
    payload: dict[str, Any] = {
        "status": "written",
        "path": str(path),
        "listen": f"{args.listen_host}:{args.port}",
        "apiToken": token if args.print_token else "<redacted>",
        "next": [
            f"bbg init local-client --from-server-env {path}",
            "bbg install windows-task --start-now",
            "bbg config doctor --live",
        ],
    }
    print_json(payload)
    return 0


def handle_init_mcp_config(args: argparse.Namespace) -> int:
    profile = resolve_profile(args.profile)
    server: dict[str, Any] = {"command": args.mcp_command}
    if profile:
        server["env"] = {"BBG_PROFILE": profile}
    payload = {"mcpServers": {args.name: server}}

    if args.output:
        path = Path(args.output).expanduser()
        if path.exists() and not args.overwrite:
            raise FileExistsError(f"{path} already exists. Pass --overwrite to replace it.")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print_json({"status": "written", "path": str(path), "profile": profile or "default"})
    else:
        print_json(payload)
    return 0


def handle_config_paths(args: argparse.Namespace) -> int:
    profile = resolve_profile(args.profile)
    paths = default_client_env_paths(profile)
    existing = loaded_client_env_paths(profile)
    print_json(
        {
            "profile": profile or "default",
            "writeTarget": str(client_env_path_for_profile(profile)),
            "paths": [str(path) for path in paths],
            "existing": [str(path) for path in existing],
        }
    )
    return 0


def handle_config_show(args: argparse.Namespace) -> int:
    profile = resolve_profile(args.profile)
    values = effective_client_env(profile)
    print_json(
        {
            "profile": profile or "default",
            "loadedPaths": [str(path) for path in loaded_client_env_paths(profile)],
            "values": dict(values) if args.secrets else redact_env(values),
        }
    )
    return 0


def handle_config_doctor(args: argparse.Namespace) -> int:
    profile = resolve_profile(args.profile)
    values = effective_client_env(profile)
    client_args = default_client_args(profile)
    tunnel_config = resolve_tunnel_config(client_args)
    missing: list[str] = []
    token = str(values.get("BBG_API_TOKEN") or "")
    token_configured = bool(token) and token != "replace-with-server-token"
    if not token_configured:
        missing.append("BBG_API_TOKEN")
    if tunnel_config is None and not client_args.base_url:
        missing.append("BBG_API_BASE_URL")

    mode = "ssh-tunnel" if tunnel_config is not None else "direct"
    warnings = config_security_warnings()
    security_errors = [warning for warning in warnings if warning.get("severity") == "error"]
    payload: dict[str, Any] = {
        "ok": not missing and not security_errors,
        "profile": profile or "default",
        "mode": mode,
        "loadedPaths": [str(path) for path in loaded_client_env_paths(profile)],
        "missing": missing,
        "baseUrl": tunnel_config.base_url if tunnel_config is not None else client_args.base_url,
        "apiTokenConfigured": token_configured,
        "sshCommand": build_ssh_tunnel_command(tunnel_config) if tunnel_config is not None else None,
        "warnings": warnings,
    }

    if args.live:
        payload["live"] = run_live_health(client_args, tunnel_config)
        payload["ok"] = payload["ok"] and bool(payload["live"].get("ok"))

    print_json(payload)
    return 0 if payload["ok"] else 1


def run_live_health(
    args: argparse.Namespace,
    tunnel_config: SshTunnelConfig | None,
    *,
    local_port: int | None = None,
    auto_local_port: bool = False,
) -> dict[str, Any]:
    try:
        if tunnel_config is None:
            client = BloombergHttpClient(
                base_url=args.base_url,
                api_token=args.api_token,
                timeout_seconds=int(args.timeout),
            )
            return health_payload(client)

        selected_config = rebind_live_tunnel_config(
            tunnel_config,
            local_port=local_port,
            auto_local_port=auto_local_port,
        )
        with ensure_ssh_tunnel(selected_config):
            client = BloombergHttpClient(
                base_url=selected_config.base_url,
                api_token=args.api_token,
                timeout_seconds=int(args.timeout),
            )
            payload = health_payload(client)
        if selected_config != tunnel_config:
            payload["tunnel"] = {
                "baseUrl": selected_config.base_url,
                "requestedBaseUrl": tunnel_config.base_url,
                "localPort": selected_config.local_port,
                "rebound": True,
            }
        return payload
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def rebind_live_tunnel_config(
    tunnel_config: SshTunnelConfig,
    *,
    local_port: int | None = None,
    auto_local_port: bool = False,
) -> SshTunnelConfig:
    if local_port:
        return replace(tunnel_config, local_port=int(local_port))

    if not auto_local_port:
        return tunnel_config

    if is_http_health_ready(tunnel_config.base_url):
        return tunnel_config

    if is_tcp_port_open(tunnel_config.local_host, tunnel_config.local_port):
        return replace(
            tunnel_config,
            local_port=find_free_tcp_port(tunnel_config.local_host),
        )

    return tunnel_config


def health_payload(client: BloombergHttpClient) -> dict[str, Any]:
    payload: dict[str, Any] = {"liveness": client.health()}
    if client.api_token:
        payload["desktop"] = client.bloomberg_health()
    payload["ok"] = bool(payload.get("liveness", {}).get("ok", True))
    if "desktop" in payload:
        payload["ok"] = payload["ok"] and bool(payload["desktop"].get("ok", False))
    return payload


def print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def resolve_profile(value: str | None) -> str:
    return normalize_profile_name(value) if value else profile_from_env()


def default_server_env_path() -> Path:
    return Path.cwd() / "build" / "runtime" / "server.env"


def config_security_warnings() -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    server_env = default_server_env_path()
    if server_env.exists():
        warning = server_env_acl_warning(server_env)
        if warning is not None:
            warnings.append(warning)
    return warnings


def server_env_acl_warning(path: Path) -> dict[str, Any] | None:
    if os.name != "nt":
        return None
    try:
        completed = subprocess.run(["icacls", str(path)], capture_output=True, text=True, check=False)
    except OSError:
        return {
            "code": "SERVER_ENV_ACL_UNCHECKED",
            "severity": "warning",
            "path": str(path),
            "message": "Could not inspect server.env ACL.",
        }
    output = (completed.stdout or "") + (completed.stderr or "")
    broad_markers = (
        "Everyone:",
        "Everyone:(",
        "BUILTIN\\Users:",
        "BUILTIN\\Users:(",
        "Authenticated Users:",
        "Authenticated Users:(",
        "NT AUTHORITY\\Authenticated Users:",
        "NT AUTHORITY\\Authenticated Users:(",
    )
    if completed.returncode != 0:
        return {
            "code": "SERVER_ENV_ACL_UNCHECKED",
            "severity": "warning",
            "path": str(path),
            "message": "icacls failed while inspecting server.env ACL.",
        }
    if any(marker in output for marker in broad_markers):
        return {
            "code": "SERVER_ENV_BROAD_ACL",
            "severity": "error",
            "path": str(path),
            "message": "server.env may be readable by a broad Windows group; restrict it to the current user, SYSTEM, and Administrators.",
            "repairCommand": windows_private_acl_repair_command(path),
        }
    return None


def generate_api_token(num_bytes: int = 32) -> str:
    return secrets.token_urlsafe(int(num_bytes))


def resolve_token_arg(
    api_token: str,
    *,
    from_server_env: str = "",
    from_remote_server_env: str = "",
    ssh_args: argparse.Namespace | None = None,
) -> str:
    if api_token:
        return api_token
    if from_server_env:
        values = parse_env_file(Path(from_server_env).expanduser())
        return values.get("BBG_API_TOKEN", "")
    if from_remote_server_env:
        if ssh_args is None:
            raise RuntimeError("--from-remote-server-env requires SSH options.")
        values = parse_env_text(read_remote_server_env(ssh_args, from_remote_server_env))
        return values.get("BBG_API_TOKEN", "")
    return ""


def token_source(args: argparse.Namespace, api_token: str) -> str:
    if not api_token:
        return "placeholder"
    if getattr(args, "api_token", ""):
        return "argument"
    if getattr(args, "from_server_env", ""):
        return "server-env"
    if getattr(args, "from_remote_server_env", ""):
        return "remote-server-env"
    return "unknown"


def read_remote_server_env(args: argparse.Namespace, remote_path: str) -> str:
    command = build_remote_server_env_read_command(args, remote_path)
    completed = subprocess.run(command, capture_output=True, text=True)
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip() or "remote server.env read failed"
        raise RuntimeError(f"Could not read remote server.env over SSH: {detail}")
    return completed.stdout


def build_remote_server_env_read_command(args: argparse.Namespace, remote_path: str) -> list[str]:
    target = resolve_ssh_target(args)
    if not target:
        raise RuntimeError("Pass --ssh-target/--ssh-host to read a remote server.env file.")

    command = ["ssh"]
    ssh_port = int(getattr(args, "ssh_port", 22) or 22)
    if ssh_port != 22:
        command.extend(["-p", str(ssh_port)])
    identity_file = getattr(args, "identity_file", "")
    if identity_file:
        command.extend(["-i", identity_file])
    ssh_options = normalize_ssh_options(getattr(args, "ssh_option", []) or [])
    command.extend(default_ssh_options(ssh_options))
    command.extend(ssh_options)

    escaped_path = remote_path.replace("'", "''")
    powershell_command = f"Get-Content -Raw -LiteralPath '{escaped_path}'"
    encoded_command = base64.b64encode(powershell_command.encode("utf-16le")).decode("ascii")
    remote_command = f"powershell -NoProfile -EncodedCommand {encoded_command}"
    command.extend([target, remote_command])
    return command


def parse_env_text(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        separator = line.find("=")
        if separator < 1:
            continue
        key = line[:separator].strip()
        value = line[separator + 1 :].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            values[key] = value
    return values
