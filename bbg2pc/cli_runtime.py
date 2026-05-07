from __future__ import annotations

import argparse
import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bbg2pc.runtime_capabilities import runtime_capabilities_payload
from bbg2pc.tunnel import SshTunnelConfig, is_http_health_ready, is_tcp_port_open
from bbg2pc.usage_guard import BLOOMBERG_HELPDESK_CONTACT
from bbg2pc.version import __version__


DEFAULT_UPDATE_BRANCH = "main"


def add_runtime_subparsers(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    version = subparsers.add_parser("version", help="Show bbg-2pc version and runtime metadata")
    version.add_argument("--plain", action="store_true", help="Print only the package version.")
    version.set_defaults(runtime_handler=handle_version)

    smoke = subparsers.add_parser("smoke", help="Run CI-safe installation smoke checks")
    smoke.add_argument("--profile", default="")
    smoke.add_argument("--client-env", default="")
    smoke.add_argument("--live", action="store_true", help="Also run a live bridge/Bloomberg health check.")
    smoke.add_argument("--local-port", type=int, default=0, help="Override the SSH tunnel local port for live smoke.")
    smoke.add_argument(
        "--auto-local-port",
        action="store_true",
        help="Use a temporary free local port when the configured tunnel port is occupied.",
    )
    smoke.set_defaults(runtime_handler=handle_smoke)

    token = subparsers.add_parser("token", help="Generate a random API token")
    token.add_argument("--bytes", type=int, default=32, help="Number of random bytes before URL-safe encoding.")
    token.add_argument("--plain", action="store_true", help="Print only the token.")
    token.set_defaults(runtime_handler=handle_token)

    runtime_capabilities = subparsers.add_parser(
        "runtime-capabilities",
        help="Print local bbg-2pc runtime, Desktop API, and BQL gate capabilities",
    )
    runtime_capabilities.set_defaults(runtime_handler=handle_runtime_capabilities)

    install = subparsers.add_parser("install", help="Install bbg-2pc runtime helpers")
    install_subparsers = install.add_subparsers(dest="install_command", required=True)
    windows_task = install_subparsers.add_parser(
        "windows-task",
        aliases=["task"],
        help="Install the Bloomberg workstation Windows Scheduled Task wrapper",
    )
    add_windows_task_install_options(windows_task)
    windows_task.set_defaults(runtime_handler=handle_install_windows_task)
    watchdog = install_subparsers.add_parser(
        "watchdog",
        aliases=["windows-watchdog"],
        help="Install a Windows Scheduled Task that restarts the server task after health failures",
    )
    add_watchdog_install_options(watchdog)
    watchdog.set_defaults(runtime_handler=handle_install_watchdog)

    uninstall = subparsers.add_parser("uninstall", help="Uninstall bbg-2pc runtime helpers")
    uninstall_subparsers = uninstall.add_subparsers(dest="uninstall_command", required=True)
    remove_task = uninstall_subparsers.add_parser(
        "windows-task",
        aliases=["task"],
        help="Remove the Bloomberg workstation Windows Scheduled Task wrapper",
    )
    add_windows_task_uninstall_options(remove_task)
    remove_task.set_defaults(runtime_handler=handle_uninstall_windows_task)
    remove_watchdog = uninstall_subparsers.add_parser(
        "watchdog",
        aliases=["windows-watchdog"],
        help="Remove the Windows watchdog Scheduled Task",
    )
    add_watchdog_uninstall_options(remove_watchdog)
    remove_watchdog.set_defaults(runtime_handler=handle_uninstall_watchdog)

    deployment = subparsers.add_parser("deployment", help="Inspect bbg-2pc deployment state")
    deployment_subparsers = deployment.add_subparsers(dest="deployment_command", required=True)
    deployment_status = deployment_subparsers.add_parser("status", help="Print a deployment status manifest")
    deployment_status.add_argument("--json", action="store_true", help="Print JSON output. This is the default.")
    deployment_status.add_argument("--write", default="", help="Also write the manifest JSON to this path.")
    deployment_status.add_argument("--profile", default="", help="Config profile to inspect.")
    deployment_status.add_argument("--client-env", default="", help="Explicit client.env path to inspect.")
    deployment_status.add_argument("--live", action="store_true", help="Include live bridge/Bloomberg health.")
    deployment_status.set_defaults(runtime_handler=handle_deployment_status)

    support = subparsers.add_parser("support", help="Create redacted support artifacts")
    support_subparsers = support.add_subparsers(dest="support_command", required=True)
    support_bundle = support_subparsers.add_parser("bundle", help="Write a redacted support bundle JSON")
    support_bundle.add_argument("--write", default="", help="Output path. Defaults to .runtime_local/support/<timestamp>.json.")
    support_bundle.add_argument("--profile", default="", help="Config profile to inspect.")
    support_bundle.add_argument("--client-env", default="", help="Explicit client.env path to inspect.")
    support_bundle.add_argument("--live", action="store_true", help="Include live bridge/Bloomberg health.")
    support_bundle.set_defaults(runtime_handler=handle_support_bundle)
    workflow_review = support_subparsers.add_parser(
        "workflow-review",
        help="Write a redacted Bloomberg workflow-review escalation packet",
    )
    workflow_review.add_argument("--write", default="", help="Output path. Defaults to .runtime_local/support/<timestamp>.json.")
    workflow_review.add_argument("--profile", default="", help="Config profile to inspect.")
    workflow_review.add_argument("--client-env", default="", help="Explicit client.env path to inspect.")
    workflow_review.set_defaults(runtime_handler=handle_support_workflow_review)

    verify = subparsers.add_parser("verify", help="Create verification manifests")
    verify_subparsers = verify.add_subparsers(dest="verify_command", required=True)
    live_matrix = verify_subparsers.add_parser(
        "live-matrix",
        help="Write a redacted Bloomberg live verification matrix",
    )
    live_matrix.add_argument("--write", default="", help="Output path. Defaults to .runtime_local/verify/<timestamp>.json.")
    live_matrix.add_argument("--profile", default="", help="Config profile to inspect.")
    live_matrix.add_argument("--client-env", default="", help="Explicit client.env path to inspect.")
    live_matrix.add_argument("--live", action="store_true", help="Include live bridge/Bloomberg health in deployment context.")
    live_matrix.set_defaults(runtime_handler=handle_verify_live_matrix)

    update = subparsers.add_parser("update", help="Update bbg-2pc from its git checkout")
    update_subparsers = update.add_subparsers(dest="update_command", required=True)
    client = update_subparsers.add_parser("client", help="Fast-forward update and verify this client checkout")
    client.add_argument("--remote", default="origin")
    client.add_argument("--branch", default=DEFAULT_UPDATE_BRANCH)
    client.add_argument("--profile", default="", help="Config profile to pass to smoke checks.")
    client.add_argument("--client-env", default="", help="Explicit client.env path to pass to smoke checks.")
    client.add_argument("--local-port", type=int, default=0, help="Override the live smoke SSH tunnel local port.")
    client.add_argument("--live", action="store_true", help="Run live Bloomberg smoke after the offline smoke.")
    client.add_argument(
        "--register-codex-mcp",
        action="store_true",
        help="Refresh the global Codex MCP registration for bbg-2pc.",
    )
    client.add_argument("--allow-dirty", action="store_true", help="Continue even if the git worktree is dirty.")
    client.add_argument("--skip-install", action="store_true", help="Skip pip install -e after pulling.")
    client.add_argument("--no-smoke", action="store_true", help="Skip bbg smoke checks after updating.")
    client.add_argument(
        "--register-only",
        action="store_true",
        help="Only refresh Codex MCP registration; do not fetch, pull, install, or smoke.",
    )
    client.add_argument("--dry-run", action="store_true", help="Print planned commands without executing them.")
    client.set_defaults(runtime_handler=handle_update_client)

    server = update_subparsers.add_parser("server", help="Fast-forward, rebuild, reinstall, and verify the Bloomberg workstation server")
    server.add_argument("--remote", default="origin")
    server.add_argument("--branch", default=DEFAULT_UPDATE_BRANCH)
    server.add_argument("--allow-dirty", action="store_true", help="Continue even if the git worktree is dirty.")
    server.add_argument("--skip-install", action="store_true", help="Skip pip install -e after pulling.")
    server.add_argument("--no-reinstall-task", action="store_true", help="Skip rebuilding/reinstalling the Windows task.")
    server.add_argument("--no-smoke", action="store_true", help="Skip bbg smoke after updating.")
    server.add_argument("--verify-runtime", action="store_true", help="Run scripts/verify_runtime.ps1 after reinstalling.")
    server.add_argument("--task-name", default="bbg2pc-server")
    server.add_argument("--env-file", default="")
    server.add_argument("--powershell", default="powershell.exe")
    server.add_argument(
        "--allow-remote-bind",
        action="store_true",
        help="Allow the bridge to bind a non-loopback host. Use only behind an authenticated gateway/private network.",
    )
    server.add_argument("--dry-run", action="store_true", help="Print planned commands without executing them.")
    server.set_defaults(runtime_handler=handle_update_server)


def run_runtime_command(args: argparse.Namespace) -> int:
    return int(args.runtime_handler(args))


@dataclass(frozen=True)
class UpdateStep:
    name: str
    command: list[str]
    allow_failure: bool = False


def add_common_task_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--task-name", default="bbg2pc-server")
    parser.add_argument("--powershell", default="powershell.exe")
    parser.add_argument("--print-command", action="store_true")


def add_windows_task_install_options(parser: argparse.ArgumentParser) -> None:
    add_common_task_options(parser)
    parser.add_argument("--env-file", default="")
    parser.add_argument("--api-token", default="")
    parser.add_argument("--listen-host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--request-timeout-seconds", type=int, default=300)
    parser.add_argument("--max-body-bytes", type=int, default=16 * 1024 * 1024)
    parser.add_argument("--delay-seconds", type=int, default=30)
    parser.add_argument(
        "--allow-remote-bind",
        action="store_true",
        help="Allow the bridge to bind a non-loopback host. Use only behind an authenticated gateway/private network.",
    )
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--start-now", action="store_true")


def add_windows_task_uninstall_options(parser: argparse.ArgumentParser) -> None:
    add_common_task_options(parser)
    parser.add_argument("--stop", action="store_true")


def add_watchdog_install_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--task-name", default="bbg2pc-watchdog")
    parser.add_argument("--server-task-name", default="bbg2pc-server")
    parser.add_argument("--env-file", default="")
    parser.add_argument("--base-url", default="http://127.0.0.1:8787")
    parser.add_argument("--interval-seconds", type=int, default=60)
    parser.add_argument("--max-failures", type=int, default=3)
    parser.add_argument("--powershell", default="powershell.exe")
    parser.add_argument("--startup-folder", action="store_true", help="Install a Startup folder watchdog launcher instead of a Scheduled Task.")
    parser.add_argument("--start-now", action="store_true")
    parser.add_argument("--print-command", action="store_true")


def add_watchdog_uninstall_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--task-name", default="bbg2pc-watchdog")
    parser.add_argument("--powershell", default="powershell.exe")
    parser.add_argument("--startup-folder", action="store_true", help="Remove the Startup folder watchdog launcher instead of a Scheduled Task.")
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--print-command", action="store_true")


def handle_token(args: argparse.Namespace) -> int:
    token = secrets.token_urlsafe(int(args.bytes))
    if args.plain:
        print(token)
    else:
        print_json({"token": token, "bytes": int(args.bytes)})
    return 0


def handle_version(args: argparse.Namespace) -> int:
    if args.plain:
        print(__version__)
    else:
        print_json(version_payload())
    return 0


def handle_runtime_capabilities(_args: argparse.Namespace) -> int:
    print_json(runtime_capabilities_payload())
    return 0


def handle_smoke(args: argparse.Namespace) -> int:
    if args.profile:
        os.environ["BBG_PROFILE"] = args.profile
    if args.client_env:
        os.environ["BBG_CLIENT_ENV"] = args.client_env

    from bbg2pc.config import loaded_client_env_paths
    from bbg2pc.mcp_server import SERVER_VERSION, TOOLS

    tool_names = {str(tool.get("name")) for tool in TOOLS}
    payload: dict[str, Any] = {
        "ok": True,
        "version": version_payload(),
        "mcp": {
            "serverVersion": SERVER_VERSION,
            "tools": len(TOOLS),
            "hasHealthTool": "bbg_health" in tool_names,
            "hasRequestTool": "bbg_request" in tool_names,
        },
        "config": {
            "loadedPaths": [str(path) for path in loaded_client_env_paths(args.profile)],
        },
        "scripts": {
            "bootstrapBloombergWorkstation": runtime_file_path("scripts", "bootstrap_bloomberg_workstation.ps1").is_file(),
            "installWindowsTask": runtime_file_path("scripts", "install_bloomberg_api_scheduled_task.ps1").is_file(),
            "uninstallWindowsTask": runtime_file_path("scripts", "uninstall_bloomberg_api_scheduled_task.ps1").is_file(),
            "installWatchdog": runtime_file_path("scripts", "install_bloomberg_api_watchdog.ps1").is_file(),
            "uninstallWatchdog": runtime_file_path("scripts", "uninstall_bloomberg_api_watchdog.ps1").is_file(),
        },
        "runtimeCapabilities": {
            "bql": runtime_capabilities_payload()["bql"],
        },
    }

    if args.live:
        from bbg2pc.cli_client import default_client_args, resolve_tunnel_config
        from bbg2pc.cli_config import run_live_health

        client_args = default_client_args(args.profile)
        tunnel_config = resolve_tunnel_config(client_args)
        payload["live"] = run_live_health(
            client_args,
            tunnel_config,
            local_port=int(args.local_port) if args.local_port else None,
            auto_local_port=bool(args.auto_local_port),
        )
        payload["ok"] = bool(payload["live"].get("ok"))

    print_json(payload)
    return 0 if payload["ok"] else 1


def handle_install_windows_task(args: argparse.Namespace) -> int:
    if not args.print_command:
        ensure_windows_task_env_file(args)
    command = build_install_windows_task_command(args)
    return run_or_print_command(command, args.print_command)


def handle_uninstall_windows_task(args: argparse.Namespace) -> int:
    command = build_uninstall_windows_task_command(args)
    return run_or_print_command(command, args.print_command)


def handle_install_watchdog(args: argparse.Namespace) -> int:
    command = build_install_watchdog_command(args)
    return run_or_print_command(command, args.print_command)


def handle_uninstall_watchdog(args: argparse.Namespace) -> int:
    command = build_uninstall_watchdog_command(args)
    return run_or_print_command(command, args.print_command)


def handle_update_client(args: argparse.Namespace) -> int:
    repo = repo_root()
    script_dir = Path(sys.executable).parent
    steps = build_update_client_steps(args, repo=repo, script_dir=script_dir)
    payload = update_payload(args, repo=repo, script_dir=script_dir, steps=steps)
    return run_update_steps(args, payload, steps, repo)


def handle_update_server(args: argparse.Namespace) -> int:
    repo = repo_root()
    script_dir = Path(sys.executable).parent
    steps = build_update_server_steps(args, repo=repo)
    payload = update_payload(args, repo=repo, script_dir=script_dir, steps=steps)
    return run_update_steps(args, payload, steps, repo)


def handle_deployment_status(args: argparse.Namespace) -> int:
    payload = deployment_status_payload(args)
    if args.write:
        from bbg2pc.config import write_private_text_file

        output_path = Path(args.write).expanduser()
        write_private_text_file(output_path, json.dumps(payload, ensure_ascii=False, indent=2, default=str), overwrite=True)
        payload["writtenTo"] = str(output_path)
    print_json(payload)
    return 0 if payload.get("ok", True) else 1


def handle_support_bundle(args: argparse.Namespace) -> int:
    from bbg2pc.config import write_private_text_file

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output_path = Path(args.write).expanduser() if args.write else repo_root() / ".runtime_local" / "support" / f"bbg2pc-support-{timestamp}.json"
    payload = {
        "ok": True,
        "schema_version": "bbg2pc.support_bundle.v1",
        "generated_at": timestamp,
        "redacted": True,
        "deployment": deployment_status_payload(args),
        "git_status_short": git_output(repo_root(), ["git", "status", "--short", "--branch"]),
        "diagnostic_commands": {
            "local_status": "bbg deployment status --json --live",
            "smoke": "bbg smoke",
            "doctor": "bbg config doctor --live",
            "windows_task": "Get-ScheduledTask -TaskName bbg2pc-server",
        },
        "note": "This bundle intentionally excludes tokens, env-file contents, private keys, raw logs, and Bloomberg payloads.",
    }
    write_private_text_file(output_path, json.dumps(payload, ensure_ascii=False, indent=2, default=str), overwrite=True)
    print_json({"ok": True, "writtenTo": str(output_path), "schema_version": payload["schema_version"]})
    return 0


def handle_support_workflow_review(args: argparse.Namespace) -> int:
    from bbg2pc.config import write_private_text_file

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output_path = (
        Path(args.write).expanduser()
        if args.write
        else repo_root() / ".runtime_local" / "support" / f"bbg2pc-workflow-review-{timestamp}.json"
    )
    payload = workflow_review_support_payload(args)
    write_private_text_file(output_path, json.dumps(payload, ensure_ascii=False, indent=2, default=str), overwrite=True)
    print_json({"ok": True, "writtenTo": str(output_path), "schema_version": payload["schema_version"], "redacted": True})
    return 0


def handle_verify_live_matrix(args: argparse.Namespace) -> int:
    from bbg2pc.config import write_private_text_file

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output_path = (
        Path(args.write).expanduser()
        if args.write
        else repo_root() / ".runtime_local" / "verify" / f"bbg2pc-live-matrix-{timestamp}.json"
    )
    payload = live_matrix_payload(args)
    write_private_text_file(output_path, json.dumps(payload, ensure_ascii=False, indent=2, default=str), overwrite=True)
    print_json(
        {
            "ok": True,
            "writtenTo": str(output_path),
            "schema_version": payload["schema_version"],
            "caseCount": len(payload["cases"]),
            "redacted": True,
        }
    )
    return 0


def deployment_status_payload(args: argparse.Namespace) -> dict[str, Any]:
    if getattr(args, "profile", ""):
        os.environ["BBG_PROFILE"] = str(args.profile)
    if getattr(args, "client_env", ""):
        os.environ["BBG_CLIENT_ENV"] = str(args.client_env)

    from bbg2pc.cli_client import default_client_args, resolve_tunnel_config
    from bbg2pc.cli_config import run_live_health
    from bbg2pc.config import loaded_client_env_paths
    from bbg2pc.mcp_server import SERVER_VERSION, TOOLS

    repo = repo_root()
    script_dir = Path(sys.executable).parent
    git = git_status_payload(repo)
    client_args = default_client_args(getattr(args, "profile", ""))
    tunnel_config = resolve_tunnel_config(client_args)
    tool_names = [str(tool.get("name")) for tool in TOOLS]
    payload: dict[str, Any] = {
        "ok": True,
        "machine": {
            "hostname": platform.node(),
            "platform": platform.platform(),
        },
        "repo": git,
        "version": version_payload(),
        "python": {
            "executable": sys.executable,
        },
        "mcp": {
            "serverName": "bbg-2pc",
            "serverVersion": SERVER_VERSION,
            "command": str(installed_script_path("bbg-mcp", script_dir)),
            "toolCount": len(TOOLS),
            "hasRequestTool": "bbg_request" in tool_names,
        },
        "config": {
            "profile": getattr(args, "profile", "") or "default",
            "loadedPaths": [str(path) for path in loaded_client_env_paths(getattr(args, "profile", ""))],
            "baseUrl": client_args.base_url,
            "apiTokenConfigured": bool(client_args.api_token),
            "mode": "ssh-tunnel" if tunnel_config is not None else "direct",
            "sshTarget": None if tunnel_config is None else tunnel_config.target,
        },
        "runtimeCapabilities": runtime_capabilities_payload(),
        "tunnel": tunnel_status_payload(
            tunnel_config,
            phase="before_live_check" if getattr(args, "live", False) else "status_snapshot",
        ),
        "processes": process_status_payload(),
    }
    if getattr(args, "live", False):
        payload["live"] = run_live_health(client_args, tunnel_config)
        payload["ok"] = bool(payload["live"].get("ok"))
        annotate_tunnel_live_check(payload)
    return payload


def live_matrix_payload(args: argparse.Namespace) -> dict[str, Any]:
    deployment_args = argparse.Namespace(
        profile=getattr(args, "profile", ""),
        client_env=getattr(args, "client_env", ""),
        live=bool(getattr(args, "live", False)),
        write="",
        json=True,
    )
    return {
        "ok": True,
        "schema_version": "bbg2pc.live_matrix.v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "redacted": True,
        "scope": "private_bloomberg_mcp_live_verification",
        "deployment": deployment_status_payload(deployment_args),
        "runtimeCapabilities": runtime_capabilities_payload(),
        "payload_policy": {
            "store_raw_bloomberg_payloads": False,
            "store_tokens": False,
            "store_private_keys": False,
            "note": "This manifest stores commands, expected signals, and redacted metadata only.",
        },
        "workflow_review_helpdesk_contact": BLOOMBERG_HELPDESK_CONTACT,
        "cases": live_matrix_cases(),
    }


def workflow_review_support_payload(args: argparse.Namespace) -> dict[str, Any]:
    deployment_args = argparse.Namespace(
        profile=getattr(args, "profile", ""),
        client_env=getattr(args, "client_env", ""),
        live=False,
        write="",
        json=True,
    )
    return {
        "ok": True,
        "schema_version": "bbg2pc.workflow_review_support.v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "redacted": True,
        "bloomberg_subcategory": "WORKFLOW_REVIEW_NEEDED",
        "bloomberg_helpdesk_contact": BLOOMBERG_HELPDESK_CONTACT,
        "deployment": deployment_status_payload(deployment_args),
        "what_to_send": [
            "Tell Bloomberg Help Desk the Desktop API request returned WORKFLOW_REVIEW_NEEDED.",
            "Attach this redacted packet and any Bloomberg terminal case number.",
            "Do not include API tokens, private keys, raw proprietary payloads, or unrelated logs.",
        ],
        "diagnostic_commands": {
            "redacted_support_bundle": "bbg support bundle --write .runtime_local/support/latest-support.json",
            "deployment_live": "bbg deployment status --json --live",
            "usage_summary": "bbg home usage",
        },
        "raw_payload_policy": "redacted_error_envelope_only",
    }


def live_matrix_cases() -> list[dict[str, Any]]:
    return [
        {
            "id": "deployment_live_health",
            "priority": "P0",
            "purpose": "Verify bridge liveness and Bloomberg Desktop API session readiness.",
            "command": ["bbg", "deployment", "status", "--json", "--live"],
            "expected_signals": ["ok true", "live.ok true", "desktop.desktopApiConnected true"],
            "raw_payload_policy": "redacted_metadata_only",
        },
        {
            "id": "refdata_capabilities",
            "priority": "P0",
            "purpose": "Verify live Desktop API capability discovery for //blp/refdata.",
            "command": ["bbg", "home", "capabilities", "--service", "//blp/refdata", "--update"],
            "expected_signals": ["operation capabilities", "service //blp/refdata", "request definitions present"],
            "raw_payload_policy": "do_not_commit_raw_payload",
        },
        {
            "id": "reference_data_schema",
            "priority": "P0",
            "purpose": "Verify live requestDefinition introspection for ReferenceDataRequest.",
            "command": [
                "bbg",
                "home",
                "schema",
                "--service",
                "//blp/refdata",
                "--request-type",
                "ReferenceDataRequest",
                "--update",
            ],
            "expected_signals": ["requestDefinition.path", "requestDefinition.childPaths", "schema digest"],
            "raw_payload_policy": "do_not_commit_raw_payload",
        },
        {
            "id": "aapl_split_corporate_action_audit",
            "priority": "P1",
            "purpose": "Verify split/dividend adjustment divergence handling around the AAPL 2020 split.",
            "command": [
                "bbg",
                "home",
                "corporate-action-audit",
                "AAPL US Equity",
                "--start",
                "2020-08-24",
                "--end",
                "2020-09-04",
                "--update",
            ],
            "expected_signals": ["security_count >= 1", "divergence_count > 0", "issue_count 0"],
            "raw_payload_policy": "summarize_counts_only",
        },
        {
            "id": "aapl_total_return_history",
            "priority": "P1",
            "purpose": "Verify total-return helper returns non-null Bloomberg total-return series.",
            "command": [
                "bbg",
                "home",
                "total-return-history",
                "AAPL US Equity",
                "--start",
                "2026-01-01",
                "--end",
                "2026-01-31",
                "--return-type",
                "gross",
                "--series",
                "index",
                "--update",
            ],
            "expected_signals": ["non-null total return field values", "bbg2pc_history_semantics.is_total_return true"],
            "raw_payload_policy": "do_not_commit_raw_payload",
        },
        {
            "id": "total_return_field_info",
            "priority": "P1",
            "purpose": "Verify field metadata path for total-return field discovery.",
            "command": ["bbg", "home", "field-info", "TOT_RETURN_INDEX_GROSS_DVDS", "--update"],
            "expected_signals": ["FieldInfoRequest succeeds or returns structured Bloomberg field error"],
            "raw_payload_policy": "do_not_commit_raw_payload",
        },
        {
            "id": "workflow_review_escalation",
            "priority": "P1",
            "purpose": "Verify workflow review errors are not retried and include Help Desk contact.",
            "command": ["manual_or_fixture", "simulate WORKFLOW_REVIEW_NEEDED"],
            "expected_signals": ["origin workflow_review", "bloomberg_helpdesk_contact present", "retry blocked"],
            "raw_payload_policy": "redacted_error_envelope_only",
        },
    ]


def tunnel_status_payload(config: SshTunnelConfig | None, *, phase: str = "status_snapshot") -> dict[str, Any]:
    if config is None:
        return {"configured": False, "phase": phase}
    port_open = is_tcp_port_open(config.local_host, int(config.local_port))
    health_ready = is_http_health_ready(config.base_url)
    payload: dict[str, Any] = {
        "configured": True,
        "phase": phase,
        "target": config.target,
        "baseUrl": config.base_url,
        "local": {"host": config.local_host, "port": int(config.local_port)},
        "remote": {"host": config.remote_host, "port": int(config.remote_port)},
        "portOpen": port_open,
        "healthReady": health_ready,
    }
    if port_open and not health_ready:
        payload["warning"] = "port_open_but_health_not_ready"
        payload["userAction"] = (
            "Check for a stale or non-bbg process on this local port, or run live smoke "
            "with --auto-local-port."
        )
    return payload


def annotate_tunnel_live_check(payload: dict[str, Any]) -> None:
    tunnel = payload.get("tunnel")
    live = payload.get("live")
    if not isinstance(tunnel, dict) or not isinstance(live, dict):
        return
    if not tunnel.get("configured"):
        return
    live_check: dict[str, Any] = {
        "ok": bool(live.get("ok")),
        "note": "Live checks may open a temporary foreground SSH tunnel and close it before this manifest is printed.",
    }
    if live.get("tunnel"):
        live_check["selectedTunnel"] = live.get("tunnel")
    if live_check["ok"] and not tunnel.get("healthReady"):
        live_check["temporaryTunnelLikely"] = True
    tunnel["liveCheck"] = live_check


def process_status_payload() -> dict[str, Any]:
    if os.name == "nt":
        return windows_process_status_payload()
    return posix_process_status_payload()


def posix_process_status_payload() -> dict[str, Any]:
    command = ["ps", "-eo", "pid=,ppid=,comm=,args="]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        return {"supported": False, "method": "ps", "error": str(exc)}
    if completed.returncode != 0:
        return {"supported": False, "method": "ps", "error": (completed.stderr or "").strip()}
    matches = []
    for line in (completed.stdout or "").splitlines():
        process = parse_posix_process_line(line)
        if process:
            matches.append(process)
    return summarize_process_matches(matches, method="ps")


def windows_process_status_payload() -> dict[str, Any]:
    command = [
        "powershell",
        "-NoProfile",
        "-Command",
        (
            "$p=Get-CimInstance Win32_Process | "
            "Where-Object { $_.CommandLine -match 'bbg-mcp|bbg2pc|ssh.*18787' } | "
            "Select-Object ProcessId,ParentProcessId,Name,CommandLine; "
            "$p | ConvertTo-Json -Compress"
        ),
    ]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        return {"supported": False, "method": "powershell-cim", "error": str(exc)}
    if completed.returncode != 0:
        return {"supported": False, "method": "powershell-cim", "error": (completed.stderr or "").strip()}
    text = (completed.stdout or "").strip()
    if not text:
        return summarize_process_matches([], method="powershell-cim")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        return {"supported": False, "method": "powershell-cim", "error": f"invalid JSON: {exc.msg}"}
    rows = parsed if isinstance(parsed, list) else [parsed]
    matches = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        command_line = str(row.get("CommandLine") or row.get("Name") or "")
        kind = classify_process(command_line)
        if not kind:
            continue
        matches.append(
            {
                "pid": int(row.get("ProcessId") or 0),
                "ppid": int(row.get("ParentProcessId") or 0),
                "kind": kind,
                "command": redact_process_command(command_line),
            }
        )
    return summarize_process_matches(matches, method="powershell-cim")


def parse_posix_process_line(line: str) -> dict[str, Any] | None:
    parts = line.strip().split(None, 3)
    if len(parts) < 4:
        return None
    pid, ppid, _comm, command_line = parts
    kind = classify_process(command_line)
    if not kind:
        return None
    try:
        parsed_pid = int(pid)
        parsed_ppid = int(ppid)
    except ValueError:
        parsed_pid = 0
        parsed_ppid = 0
    return {
        "pid": parsed_pid,
        "ppid": parsed_ppid,
        "kind": kind,
        "command": redact_process_command(command_line),
    }


def classify_process(command_line: str) -> str:
    text = command_line.lower()
    if "get-ciminstance win32_process" in text or "where-object" in text:
        return ""
    if "bbg-mcp" in text or "bbg2pc.mcp_server" in text:
        return "mcp"
    if "ssh" in text and "-l" in text and "18787" in text:
        return "ssh_tunnel"
    if "bbg2pc-server" in text or "bloombergbridgeserver" in text:
        return "bridge"
    return ""


def redact_process_command(command_line: str) -> str:
    tokens = command_line.split()
    redacted: list[str] = []
    redact_next = False
    for token in tokens:
        if redact_next:
            redacted.append("<redacted>")
            redact_next = False
            continue
        lower = token.lower()
        if lower in {"--api-token", "-apitoken"}:
            redacted.append(token)
            redact_next = True
            continue
        if "bbg_api_token=" in lower:
            key = token.split("=", 1)[0]
            redacted.append(f"{key}=<redacted>")
            continue
        redacted.append(token)
    return " ".join(redacted)[:500]


def summarize_process_matches(matches: list[dict[str, Any]], *, method: str) -> dict[str, Any]:
    counts = {"mcp": 0, "ssh_tunnel": 0, "bridge": 0}
    for item in matches:
        kind = str(item.get("kind") or "")
        if kind in counts:
            counts[kind] += 1
    warnings: list[str] = []
    if counts["mcp"] > 5:
        warnings.append("many_mcp_processes_old_agent_sessions_may_need_restart")
    if counts["ssh_tunnel"] > 1:
        warnings.append("multiple_ssh_tunnels_detected")
    return {
        "supported": True,
        "method": method,
        "counts": counts,
        "samples": matches[:10],
        "warnings": warnings,
    }


def git_status_payload(repo: Path) -> dict[str, Any]:
    return {
        "root": str(repo),
        "branch": git_output(repo, ["git", "rev-parse", "--abbrev-ref", "HEAD"]),
        "head": git_output(repo, ["git", "rev-parse", "--short", "HEAD"]),
        "dirty": bool(git_output(repo, ["git", "status", "--porcelain"])),
    }


def git_output(repo: Path, command: list[str]) -> str:
    try:
        completed = subprocess.run(command, cwd=str(repo), capture_output=True, text=True, check=False)
    except OSError:
        return ""
    if completed.returncode != 0:
        return ""
    return (completed.stdout or "").strip()


def update_payload(
    args: argparse.Namespace,
    *,
    repo: Path,
    script_dir: Path,
    steps: list[UpdateStep],
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": True,
        "dryRun": bool(args.dry_run),
        "repoRoot": str(repo),
        "remote": str(args.remote),
        "branch": str(args.branch),
        "bbgMcpCommand": str(installed_script_path("bbg-mcp", script_dir)),
        "steps": [],
    }
    if getattr(args, "update_command", ""):
        payload["updateCommand"] = str(args.update_command)
    if not steps:
        payload["warning"] = "no update steps selected"
    return payload


def run_update_steps(args: argparse.Namespace, payload: dict[str, Any], steps: list[UpdateStep], repo: Path) -> int:
    if args.dry_run:
        payload["steps"] = [update_step_payload(step, skipped=True) for step in steps]
        print_json(payload)
        return 0

    for step in steps:
        result = subprocess.run(step.command, cwd=str(repo), capture_output=True, text=True)
        step_payload = update_step_payload(step, returncode=int(result.returncode))
        payload["steps"].append(step_payload)

        if result.returncode != 0:
            if step.allow_failure:
                step_payload["ignoredFailure"] = True
                continue
            payload["ok"] = False
            payload["error"] = f"{step.name} failed"
            add_failure_output(step_payload, result.stdout, result.stderr)
            print_json(payload)
            return int(result.returncode) or 1

        if step.name == "git-status" and result.stdout.strip() and not args.allow_dirty:
            payload["ok"] = False
            payload["error"] = "git worktree is dirty; commit, stash, or rerun with --allow-dirty"
            step_payload["dirtyFiles"] = result.stdout.splitlines()
            print_json(payload)
            return 1

    print_json(payload)
    return 0


def build_update_client_steps(
    args: argparse.Namespace,
    *,
    repo: Path | None = None,
    script_dir: Path | None = None,
) -> list[UpdateStep]:
    root = repo or repo_root()
    bin_dir = script_dir or Path(sys.executable).parent
    codex_command = resolved_executable("codex")
    if getattr(args, "register_only", False):
        if not args.register_codex_mcp:
            return []
        return [
            UpdateStep(
                "codex-mcp-add",
                [codex_command, "mcp", "add", "bbg-2pc", "--", str(installed_script_path("bbg-mcp", bin_dir))],
            )
        ]
    steps = [
        UpdateStep("git-status", ["git", "status", "--porcelain"]),
        UpdateStep("git-fetch", ["git", "fetch", str(args.remote), str(args.branch)]),
        UpdateStep("git-pull", ["git", "pull", "--ff-only", str(args.remote), str(args.branch)]),
    ]
    if not args.skip_install:
        steps.append(UpdateStep("pip-install", [sys.executable, "-m", "pip", "install", "-e", str(root)]))
    if not args.no_smoke:
        steps.append(UpdateStep("smoke", build_smoke_command(args)))
        if args.live:
            steps.append(UpdateStep("smoke-live", build_smoke_command(args, live=True)))
    if args.register_codex_mcp:
        steps.append(
            UpdateStep(
                "codex-mcp-add",
                [codex_command, "mcp", "add", "bbg-2pc", "--", str(installed_script_path("bbg-mcp", bin_dir))],
            )
        )
    return steps


def build_update_server_steps(
    args: argparse.Namespace,
    *,
    repo: Path | None = None,
) -> list[UpdateStep]:
    root = repo or repo_root()
    steps = [
        UpdateStep("git-status", ["git", "status", "--porcelain"]),
        UpdateStep("git-fetch", ["git", "fetch", str(args.remote), str(args.branch)]),
        UpdateStep("git-pull", ["git", "pull", "--ff-only", str(args.remote), str(args.branch)]),
    ]
    if not args.skip_install:
        steps.append(UpdateStep("pip-install", [sys.executable, "-m", "pip", "install", "-e", str(root)]))
    if not args.no_reinstall_task:
        command = [
            sys.executable,
            "-m",
            "bbg2pc.cli",
            "install",
            "windows-task",
            "--task-name",
            str(args.task_name),
            "--powershell",
            str(args.powershell),
            "--build",
            "--start-now",
        ]
        if getattr(args, "env_file", ""):
            command.extend(["--env-file", str(args.env_file)])
        if getattr(args, "allow_remote_bind", False):
            command.append("--allow-remote-bind")
        steps.append(UpdateStep("install-windows-task", command))
    if not args.no_smoke:
        steps.append(UpdateStep("smoke", [sys.executable, "-m", "bbg2pc.cli", "smoke"]))
    if args.verify_runtime:
        steps.append(
            UpdateStep(
                "verify-runtime",
                [
                    str(args.powershell),
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(runtime_file_path("scripts", "verify_runtime.ps1")),
                ],
            )
        )
    return steps


def build_smoke_command(args: argparse.Namespace, *, live: bool = False) -> list[str]:
    command = [sys.executable, "-m", "bbg2pc.cli", "smoke"]
    if getattr(args, "profile", ""):
        command.extend(["--profile", str(args.profile)])
    if getattr(args, "client_env", ""):
        command.extend(["--client-env", str(args.client_env)])
    if live:
        command.append("--live")
        if getattr(args, "local_port", 0):
            command.extend(["--local-port", str(int(args.local_port))])
        else:
            command.append("--auto-local-port")
    return command


def installed_script_path(name: str, script_dir: Path) -> Path:
    suffix = ".exe" if os.name == "nt" else ""
    return script_dir / f"{name}{suffix}"


def resolved_executable(name: str) -> str:
    return shutil.which(name) or name


def update_step_payload(step: UpdateStep, *, returncode: int | None = None, skipped: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {"name": step.name, "command": step.command}
    if returncode is not None:
        payload["returncode"] = returncode
    if skipped:
        payload["skipped"] = True
    if step.allow_failure:
        payload["allowFailure"] = True
    return payload


def add_failure_output(payload: dict[str, Any], stdout: str, stderr: str) -> None:
    if stdout:
        payload["stdout"] = stdout[-4000:]
    if stderr:
        payload["stderr"] = stderr[-4000:]


def build_install_windows_task_command(args: argparse.Namespace) -> list[str]:
    script = runtime_file_path("scripts", "install_bloomberg_api_scheduled_task.ps1")
    command = [
        args.powershell,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
        "-TaskName",
        args.task_name,
        "-ListenHost",
        args.listen_host,
        "-Port",
        str(int(args.port)),
        "-RequestTimeoutSeconds",
        str(int(args.request_timeout_seconds)),
        "-MaxBodyBytes",
        str(int(args.max_body_bytes)),
        "-DelaySeconds",
        str(int(args.delay_seconds)),
    ]
    if args.env_file:
        command.extend(["-EnvFile", args.env_file])
    if args.build:
        command.append("-Build")
    if args.start_now:
        command.append("-StartNow")
    if getattr(args, "allow_remote_bind", False):
        command.append("-AllowRemoteBind")
    return command


def ensure_windows_task_env_file(args: argparse.Namespace) -> Path:
    path = windows_task_env_file(args)
    if path.exists():
        from bbg2pc.config import ensure_private_file

        ensure_private_file(path)
        args.api_token = ""
        return path

    from bbg2pc.cli_config import generate_api_token
    from bbg2pc.config import write_private_env_file

    values = {
        "BBG_API_LISTEN_HOST": args.listen_host,
        "BBG_API_PORT": str(int(args.port)),
        "BBG_API_TOKEN": str(args.api_token or generate_api_token()),
        "BBG_API_REQUEST_TIMEOUT_SECONDS": str(int(args.request_timeout_seconds)),
        "BBG_API_MAX_BODY_BYTES": str(int(args.max_body_bytes)),
    }
    if getattr(args, "allow_remote_bind", False):
        values["BBG_API_ALLOW_REMOTE_BIND"] = "1"
    write_private_env_file(
        path,
        values,
        overwrite=False,
        title="bbg-2pc Bloomberg workstation server config",
    )
    args.api_token = ""
    return path


def windows_task_env_file(args: argparse.Namespace) -> Path:
    if args.env_file:
        return Path(args.env_file).expanduser()
    return repo_root() / "build" / "runtime" / "server.env"


def build_uninstall_windows_task_command(args: argparse.Namespace) -> list[str]:
    script = runtime_file_path("scripts", "uninstall_bloomberg_api_scheduled_task.ps1")
    command = [
        args.powershell,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
        "-TaskName",
        args.task_name,
    ]
    if args.stop:
        command.append("-Stop")
    return command


def build_install_watchdog_command(args: argparse.Namespace) -> list[str]:
    script = runtime_file_path("scripts", "install_bloomberg_api_watchdog.ps1")
    command = [
        args.powershell,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
        "-TaskName",
        args.task_name,
        "-ServerTaskName",
        args.server_task_name,
        "-BaseUrl",
        args.base_url,
        "-IntervalSeconds",
        str(int(args.interval_seconds)),
        "-MaxFailures",
        str(int(args.max_failures)),
    ]
    if args.env_file:
        command.extend(["-EnvFile", args.env_file])
    if args.startup_folder:
        command.append("-StartupFolder")
    if args.start_now:
        command.append("-StartNow")
    return command


def build_uninstall_watchdog_command(args: argparse.Namespace) -> list[str]:
    script = runtime_file_path("scripts", "uninstall_bloomberg_api_watchdog.ps1")
    command = [
        args.powershell,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
        "-TaskName",
        args.task_name,
    ]
    if args.startup_folder:
        command.append("-StartupFolder")
    if args.stop:
        command.append("-Stop")
    return command


def run_or_print_command(command: list[str], print_command: bool) -> int:
    if print_command:
        print_json({"command": command})
        return 0
    if os.name != "nt":
        print_json({"ok": False, "error": "Windows Scheduled Task commands must run on Windows.", "command": command})
        return 1
    completed = subprocess.run(command)
    return int(completed.returncode)


def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def runtime_file_path(*parts: str) -> Path:
    checkout_path = repo_root().joinpath(*parts)
    if checkout_path.exists():
        return checkout_path
    return Path(sys.prefix).joinpath("bbg2pc", *parts)


def version_payload() -> dict[str, Any]:
    return {
        "name": "bbg-2pc",
        "version": __version__,
        "python": platform.python_version(),
        "executable": sys.executable,
        "platform": platform.platform(),
    }


def print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
