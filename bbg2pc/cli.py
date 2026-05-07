from __future__ import annotations

import argparse
import json
from typing import Any

from bbg2pc.cli_config import (
    add_config_subparsers,
    add_init_subparsers,
    run_config_command,
    run_init_command,
)
from bbg2pc.cli_client import (
    add_client_global_options,
    build_client_subparsers,
    run_client_command,
)
from bbg2pc.cli_runtime import add_runtime_subparsers, run_runtime_command
from bbg2pc.doctor import run_doctor
from bbg2pc.http_server import BloombergApiServerConfig, build_api_token, run_server, validate_http_server_security


def _serialize(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)


def main() -> int:
    parser = argparse.ArgumentParser(description="Bloomberg two-PC bridge")
    subparsers = parser.add_subparsers(dest="command", required=True)

    serve_parser = subparsers.add_parser("serve", help="Run the Bloomberg HTTP API server")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8787)
    serve_parser.add_argument("--api-token")
    serve_parser.add_argument("--cors-origin", default="*")
    serve_parser.add_argument("--request-timeout-seconds", type=int, default=300)
    serve_parser.add_argument("--max-body-bytes", type=int, default=16 * 1024 * 1024)

    doctor_parser = subparsers.add_parser("doctor", help="Check blpapi and Bloomberg session on this machine")
    doctor_parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 1 unless bloomberg.session_ok is true",
    )

    mcp_parser = subparsers.add_parser("mcp", help="Run the Bloomberg MCP server")
    from bbg2pc.mcp_server import add_mcp_arguments

    add_mcp_arguments(mcp_parser)
    add_init_subparsers(subparsers)
    add_config_subparsers(subparsers)
    add_runtime_subparsers(subparsers)

    home_parser = subparsers.add_parser(
        "home",
        help="Run home-side client commands, optionally through an SSH tunnel",
    )
    add_client_global_options(home_parser)
    home_child_options = argparse.ArgumentParser(add_help=False)
    add_client_global_options(home_child_options, suppress_defaults=True)
    home_subparsers = home_parser.add_subparsers(dest="home_command", required=True)
    build_client_subparsers(home_subparsers, parents=[home_child_options])

    args = parser.parse_args()

    if args.command == "home":
        return run_client_command(args)

    if args.command == "init":
        return run_init_command(args)

    if args.command == "config":
        return run_config_command(args)

    if args.command in {
        "version",
        "smoke",
        "token",
        "runtime-capabilities",
        "install",
        "uninstall",
        "update",
        "deployment",
        "support",
        "verify",
    }:
        return run_runtime_command(args)

    if args.command == "mcp":
        from bbg2pc.mcp_server import run_from_parsed_args

        return run_from_parsed_args(parser, args)

    if args.command == "doctor":
        payload = run_doctor()
        print(_serialize(payload))
        if args.strict:
            bloomberg = payload.get("bloomberg") or {}
            if not bool(bloomberg.get("session_ok")):
                return 1
        return 0

    if args.command == "serve":
        try:
            validate_http_server_security(host=args.host, cors_origin=args.cors_origin)
        except ValueError as exc:
            parser.error(str(exc))
        token = build_api_token(args.api_token)
        config = BloombergApiServerConfig(
            host=args.host,
            port=int(args.port),
            api_token=token,
            cors_origin=args.cors_origin,
            request_timeout_seconds=int(args.request_timeout_seconds),
            max_body_bytes=int(args.max_body_bytes),
        )
        print(
            _serialize(
                {
                    "status": "starting",
                    "service": "bbg-2pc",
                    "host": config.host,
                    "port": config.port,
                    "api_token": "<redacted>" if config.api_token else "",
                    "cors_origin": config.cors_origin,
                    "request_timeout_seconds": config.request_timeout_seconds,
                    "max_body_bytes": config.max_body_bytes,
                }
            )
        )
        run_server(config)
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
