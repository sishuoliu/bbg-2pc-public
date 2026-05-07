from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from bbg2pc import cli_runtime
from bbg2pc.version import __version__


def option_value(command: list[str], option: str) -> str:
    return command[command.index(option) + 1]


def install_args(**overrides: object) -> argparse.Namespace:
    values = {
        "powershell": "pwsh",
        "task_name": "bbg-test",
        "env_file": "C:/bbg/server.env",
        "api_token": "secret",
        "listen_host": "127.0.0.1",
        "port": 18787,
        "request_timeout_seconds": 123,
        "max_body_bytes": 456,
        "delay_seconds": 7,
        "build": True,
        "start_now": True,
        "allow_remote_bind": False,
        "print_command": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def uninstall_args(**overrides: object) -> argparse.Namespace:
    values = {
        "powershell": "pwsh",
        "task_name": "bbg-test",
        "stop": True,
        "print_command": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def watchdog_install_args(**overrides: object) -> argparse.Namespace:
    values = {
        "powershell": "pwsh",
        "task_name": "bbg-watchdog-test",
        "server_task_name": "bbg-server-test",
        "env_file": "C:/bbg/server.env",
        "base_url": "http://127.0.0.1:8787",
        "interval_seconds": 11,
        "max_failures": 2,
        "startup_folder": False,
        "start_now": True,
        "print_command": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def watchdog_uninstall_args(**overrides: object) -> argparse.Namespace:
    values = {
        "powershell": "pwsh",
        "task_name": "bbg-watchdog-test",
        "startup_folder": False,
        "stop": True,
        "print_command": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def update_args(**overrides: object) -> argparse.Namespace:
    values = {
        "remote": "origin",
        "branch": cli_runtime.DEFAULT_UPDATE_BRANCH,
        "profile": "",
        "client_env": "",
        "local_port": 0,
        "live": False,
        "register_codex_mcp": False,
        "allow_dirty": False,
        "skip_install": False,
        "no_smoke": False,
        "register_only": False,
        "dry_run": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def update_server_args(**overrides: object) -> argparse.Namespace:
    values = {
        "remote": "origin",
        "branch": cli_runtime.DEFAULT_UPDATE_BRANCH,
        "allow_dirty": False,
        "skip_install": False,
        "no_reinstall_task": False,
        "no_smoke": False,
        "verify_runtime": False,
        "task_name": "bbg2pc-server",
        "env_file": "",
        "powershell": "pwsh",
        "allow_remote_bind": False,
        "dry_run": False,
        "update_command": "server",
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def live_matrix_args(**overrides: object) -> argparse.Namespace:
    values = {
        "write": "",
        "profile": "",
        "client_env": "",
        "live": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def test_build_install_windows_task_command_includes_custom_options():
    command = cli_runtime.build_install_windows_task_command(install_args())

    assert command[:4] == ["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass"]
    assert Path(option_value(command, "-File")).name == "install_bloomberg_api_scheduled_task.ps1"
    assert option_value(command, "-TaskName") == "bbg-test"
    assert option_value(command, "-EnvFile") == "C:/bbg/server.env"
    assert "-ApiToken" not in command
    assert option_value(command, "-ListenHost") == "127.0.0.1"
    assert option_value(command, "-Port") == "18787"
    assert option_value(command, "-RequestTimeoutSeconds") == "123"
    assert option_value(command, "-MaxBodyBytes") == "456"
    assert option_value(command, "-DelaySeconds") == "7"
    assert "-AllowRemoteBind" not in command
    assert "-Build" in command
    assert "-StartNow" in command


def test_build_install_windows_task_command_requires_explicit_remote_bind_opt_in():
    command = cli_runtime.build_install_windows_task_command(
        install_args(listen_host="0.0.0.0", allow_remote_bind=True)
    )

    assert option_value(command, "-ListenHost") == "0.0.0.0"
    assert "-AllowRemoteBind" in command


def test_build_uninstall_windows_task_command_includes_stop():
    command = cli_runtime.build_uninstall_windows_task_command(uninstall_args())

    assert command[:4] == ["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass"]
    assert Path(option_value(command, "-File")).name == "uninstall_bloomberg_api_scheduled_task.ps1"
    assert option_value(command, "-TaskName") == "bbg-test"
    assert "-Stop" in command


def test_build_install_watchdog_command_includes_health_options():
    command = cli_runtime.build_install_watchdog_command(watchdog_install_args())

    assert command[:4] == ["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass"]
    assert Path(option_value(command, "-File")).name == "install_bloomberg_api_watchdog.ps1"
    assert option_value(command, "-TaskName") == "bbg-watchdog-test"
    assert option_value(command, "-ServerTaskName") == "bbg-server-test"
    assert option_value(command, "-EnvFile") == "C:/bbg/server.env"
    assert option_value(command, "-BaseUrl") == "http://127.0.0.1:8787"
    assert option_value(command, "-IntervalSeconds") == "11"
    assert option_value(command, "-MaxFailures") == "2"
    assert "-StartNow" in command


def test_build_install_watchdog_command_can_use_startup_folder():
    command = cli_runtime.build_install_watchdog_command(watchdog_install_args(startup_folder=True))

    assert "-StartupFolder" in command


def test_build_uninstall_watchdog_command_includes_stop():
    command = cli_runtime.build_uninstall_watchdog_command(watchdog_uninstall_args())

    assert command[:4] == ["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass"]
    assert Path(option_value(command, "-File")).name == "uninstall_bloomberg_api_watchdog.ps1"
    assert option_value(command, "-TaskName") == "bbg-watchdog-test"
    assert "-Stop" in command


def test_build_uninstall_watchdog_command_can_use_startup_folder():
    command = cli_runtime.build_uninstall_watchdog_command(watchdog_uninstall_args(startup_folder=True))

    assert "-StartupFolder" in command


def test_run_or_print_command_rejects_non_windows(monkeypatch, capsys):
    monkeypatch.setattr(cli_runtime.os, "name", "posix", raising=False)

    rc = cli_runtime.run_or_print_command(["pwsh", "-File", "task.ps1"], print_command=False)

    payload = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert payload["ok"] is False
    assert "Windows Scheduled Task" in payload["error"]
    assert payload["command"] == ["pwsh", "-File", "task.ps1"]


def test_version_payload_matches_package_version():
    payload = cli_runtime.version_payload()

    assert payload["name"] == "bbg-2pc"
    assert payload["version"] == __version__
    assert payload["python"]


def test_build_update_client_steps_defaults_to_safe_local_update():
    repo = Path("C:/repo") if cli_runtime.os.name == "nt" else Path("/repo")
    script_dir = repo / ".venv" / "bin"
    steps = cli_runtime.build_update_client_steps(update_args(), repo=repo, script_dir=script_dir)

    assert [step.name for step in steps] == ["git-status", "git-fetch", "git-pull", "pip-install", "smoke"]
    assert steps[1].command == ["git", "fetch", "origin", cli_runtime.DEFAULT_UPDATE_BRANCH]
    assert steps[2].command == ["git", "pull", "--ff-only", "origin", cli_runtime.DEFAULT_UPDATE_BRANCH]
    assert steps[3].command == [sys.executable, "-m", "pip", "install", "-e", str(repo)]
    assert steps[4].command == [sys.executable, "-m", "bbg2pc.cli", "smoke"]


def test_build_update_client_steps_can_include_live_and_codex_registration():
    repo = Path("C:/repo") if cli_runtime.os.name == "nt" else Path("/repo")
    script_dir = repo / ".venv" / "bin"
    steps = cli_runtime.build_update_client_steps(
        update_args(live=True, register_codex_mcp=True),
        repo=repo,
        script_dir=script_dir,
    )

    assert [step.name for step in steps] == [
        "git-status",
        "git-fetch",
        "git-pull",
        "pip-install",
        "smoke",
        "smoke-live",
        "codex-mcp-add",
    ]
    assert steps[5].command == [sys.executable, "-m", "bbg2pc.cli", "smoke", "--live", "--auto-local-port"]
    assert steps[-1].command == [
        cli_runtime.resolved_executable("codex"),
        "mcp",
        "add",
        "bbg-2pc",
        "--",
        str(script_dir / ("bbg-mcp.exe" if cli_runtime.os.name == "nt" else "bbg-mcp")),
    ]


def test_build_update_client_steps_passes_live_profile_client_env_and_port():
    repo = Path("C:/repo") if cli_runtime.os.name == "nt" else Path("/repo")
    steps = cli_runtime.build_update_client_steps(
        update_args(live=True, profile="research", client_env="/tmp/client.env", local_port=19001),
        repo=repo,
        script_dir=repo / ".venv" / "bin",
    )

    assert steps[4].command == [
        sys.executable,
        "-m",
        "bbg2pc.cli",
        "smoke",
        "--profile",
        "research",
        "--client-env",
        "/tmp/client.env",
    ]
    assert steps[5].command == [
        sys.executable,
        "-m",
        "bbg2pc.cli",
        "smoke",
        "--profile",
        "research",
        "--client-env",
        "/tmp/client.env",
        "--live",
        "--local-port",
        "19001",
    ]


def test_build_update_client_steps_register_only_skips_git_and_smoke():
    repo = Path("C:/repo") if cli_runtime.os.name == "nt" else Path("/repo")
    script_dir = repo / ".venv" / "bin"
    steps = cli_runtime.build_update_client_steps(
        update_args(register_only=True, register_codex_mcp=True),
        repo=repo,
        script_dir=script_dir,
    )

    assert [step.name for step in steps] == ["codex-mcp-add"]
    assert steps[0].command == [
        cli_runtime.resolved_executable("codex"),
        "mcp",
        "add",
        "bbg-2pc",
        "--",
        str(script_dir / ("bbg-mcp.exe" if cli_runtime.os.name == "nt" else "bbg-mcp")),
    ]


def test_build_update_server_steps_rebuilds_task_and_can_verify_runtime():
    repo = Path("C:/repo") if cli_runtime.os.name == "nt" else Path("/repo")
    steps = cli_runtime.build_update_server_steps(
        update_server_args(verify_runtime=True, env_file="C:/bbg/server.env"),
        repo=repo,
    )

    assert [step.name for step in steps] == [
        "git-status",
        "git-fetch",
        "git-pull",
        "pip-install",
        "install-windows-task",
        "smoke",
        "verify-runtime",
    ]
    assert steps[4].command[:5] == [sys.executable, "-m", "bbg2pc.cli", "install", "windows-task"]
    assert "--build" in steps[4].command
    assert "--start-now" in steps[4].command
    assert option_value(steps[4].command, "--env-file") == "C:/bbg/server.env"
    assert Path(steps[-1].command[-1]).name == "verify_runtime.ps1"


def test_build_update_server_steps_preserves_remote_bind_opt_in():
    steps = cli_runtime.build_update_server_steps(update_server_args(allow_remote_bind=True))

    install = next(step for step in steps if step.name == "install-windows-task")
    assert "--allow-remote-bind" in install.command


def test_handle_update_client_stops_on_dirty_worktree(monkeypatch, capsys):
    calls: list[list[str]] = []

    def fake_run(command, **_kwargs):  # type: ignore[no-untyped-def]
        calls.append(list(command))
        return argparse.Namespace(returncode=0, stdout=" M README.md\n", stderr="")

    monkeypatch.setattr(cli_runtime.subprocess, "run", fake_run)

    rc = cli_runtime.handle_update_client(update_args())

    payload = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert payload["ok"] is False
    assert "dirty" in payload["error"]
    assert calls == [["git", "status", "--porcelain"]]


def test_handle_update_client_runs_steps_in_order(monkeypatch, capsys):
    calls: list[list[str]] = []

    def fake_run(command, **_kwargs):  # type: ignore[no-untyped-def]
        calls.append(list(command))
        return argparse.Namespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(cli_runtime.subprocess, "run", fake_run)

    rc = cli_runtime.handle_update_client(update_args(live=True, register_codex_mcp=True))

    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["ok"] is True
    assert [step["name"] for step in payload["steps"]] == [
        "git-status",
        "git-fetch",
        "git-pull",
        "pip-install",
        "smoke",
        "smoke-live",
        "codex-mcp-add",
    ]
    assert calls[-1][0:5] == [cli_runtime.resolved_executable("codex"), "mcp", "add", "bbg-2pc", "--"]


def test_handle_update_client_dry_run_does_not_execute(monkeypatch, capsys):
    calls: list[list[str]] = []

    def fake_run(command, **_kwargs):  # type: ignore[no-untyped-def]
        calls.append(list(command))
        return argparse.Namespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(cli_runtime.subprocess, "run", fake_run)

    rc = cli_runtime.handle_update_client(update_args(dry_run=True))

    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["ok"] is True
    assert payload["dryRun"] is True
    assert calls == []


def test_ensure_windows_task_env_file_generates_token_without_command_line_secret(tmp_path: Path, monkeypatch):
    env_file = tmp_path / "server.env"
    monkeypatch.setattr(cli_runtime, "repo_root", lambda: tmp_path)
    monkeypatch.setattr("bbg2pc.cli_config.generate_api_token", lambda: "generated-token")
    args = install_args(env_file=str(env_file), api_token="")

    path = cli_runtime.ensure_windows_task_env_file(args)
    command = cli_runtime.build_install_windows_task_command(args)

    assert path == env_file
    assert "BBG_API_TOKEN=generated-token" in env_file.read_text(encoding="utf-8")
    assert "-ApiToken" not in command


def test_ensure_windows_task_env_file_writes_provided_token_to_env_not_command(tmp_path: Path):
    env_file = tmp_path / "server.env"
    args = install_args(env_file=str(env_file), api_token="provided-token")

    path = cli_runtime.ensure_windows_task_env_file(args)
    command = cli_runtime.build_install_windows_task_command(args)

    assert path == env_file
    assert "BBG_API_TOKEN=provided-token" in env_file.read_text(encoding="utf-8")
    assert "-ApiToken" not in command


def test_ensure_windows_task_env_file_repairs_existing_windows_acl(tmp_path: Path, monkeypatch):
    env_file = tmp_path / "server.env"
    env_file.write_text("BBG_API_TOKEN=existing-token\n", encoding="utf-8")
    calls: list[list[str]] = []

    def fake_run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        if command[:4] == ["whoami", "/user", "/fo", "csv"]:
            return subprocess.CompletedProcess(command, 0, stdout='"DOMAIN\\user","S-1-5-21-1000"\n', stderr="")
        if command and command[0] == "icacls":
            return subprocess.CompletedProcess(command, 0, stdout="processed", stderr="")
        raise AssertionError(f"unexpected command: {command}")

    monkeypatch.setattr("bbg2pc.config.os.name", "nt", raising=False)
    monkeypatch.setattr("bbg2pc.config.subprocess.run", fake_run)
    args = install_args(env_file=str(env_file), api_token="")

    path = cli_runtime.ensure_windows_task_env_file(args)

    assert path == env_file
    assert any(command[0] == "icacls" and str(env_file) in command for command in calls)


def test_ensure_windows_task_env_file_does_not_overwrite_existing_env(tmp_path: Path):
    env_file = tmp_path / "server.env"
    env_file.write_text("BBG_API_TOKEN=existing-token\n", encoding="utf-8")
    args = install_args(env_file=str(env_file), api_token="")

    path = cli_runtime.ensure_windows_task_env_file(args)

    assert path == env_file
    assert env_file.read_text(encoding="utf-8") == "BBG_API_TOKEN=existing-token\n"


def test_deployment_status_payload_includes_repo_mcp_and_config(monkeypatch):
    monkeypatch.setattr(
        cli_runtime,
        "git_status_payload",
        lambda _repo: {"root": "/repo", "branch": "main", "head": "abc123", "dirty": False},
    )
    monkeypatch.setattr(cli_runtime, "process_status_payload", lambda: {"supported": True, "counts": {"mcp": 0}})

    payload = cli_runtime.deployment_status_payload(
        argparse.Namespace(profile="", client_env="", live=False, write="", json=True)
    )

    assert payload["ok"] is True
    assert payload["repo"]["branch"] == "main"
    assert payload["mcp"]["serverName"] == "bbg-2pc"
    assert payload["mcp"]["toolCount"] >= 1
    assert payload["config"]["profile"] == "default"
    assert payload["runtimeCapabilities"]["bql"]["decision"] in {"NO_GO", "NO_GO_ENTITLEMENT_UNVERIFIED"}
    assert "tunnel" in payload
    assert payload["processes"]["counts"]["mcp"] == 0


def test_tunnel_status_payload_reports_configured_tunnel(monkeypatch):
    config = cli_runtime.SshTunnelConfig(target="workstation", local_port=19001, remote_port=8787)
    monkeypatch.setattr(cli_runtime, "is_tcp_port_open", lambda host, port: port == 19001)
    monkeypatch.setattr(cli_runtime, "is_http_health_ready", lambda base_url: False)

    payload = cli_runtime.tunnel_status_payload(config)

    assert payload["configured"] is True
    assert payload["phase"] == "status_snapshot"
    assert payload["baseUrl"] == "http://127.0.0.1:19001"
    assert payload["portOpen"] is True
    assert payload["healthReady"] is False
    assert payload["warning"] == "port_open_but_health_not_ready"


def test_annotate_tunnel_live_check_marks_temporary_tunnel():
    payload = {
        "tunnel": {"configured": True, "healthReady": False},
        "live": {"ok": True},
    }

    cli_runtime.annotate_tunnel_live_check(payload)

    assert payload["tunnel"]["liveCheck"]["ok"] is True
    assert payload["tunnel"]["liveCheck"]["temporaryTunnelLikely"] is True
    assert "temporary foreground SSH tunnel" in payload["tunnel"]["liveCheck"]["note"]


def test_process_status_payload_counts_mcp_and_tunnels(monkeypatch):
    stdout = "\n".join(
        [
            "101 1 python /repo/.venv/bin/python /repo/.venv/bin/bbg-mcp",
            "102 1 ssh ssh -N -L 127.0.0.1:18787:127.0.0.1:8787 workstation",
            "103 1 bbg2pc-server C:/repo/build/Release/bbg2pc-server.exe",
            "104 1 powershell powershell -NoProfile -Command Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'bbg-mcp|bbg2pc|ssh.*18787' }",
        ]
    )

    def fake_run(command, **_kwargs):  # type: ignore[no-untyped-def]
        return argparse.Namespace(returncode=0, stdout=stdout, stderr="")

    monkeypatch.setattr(cli_runtime.os, "name", "posix", raising=False)
    monkeypatch.setattr(cli_runtime.subprocess, "run", fake_run)

    payload = cli_runtime.process_status_payload()

    assert payload["supported"] is True
    assert payload["counts"]["mcp"] == 1
    assert payload["counts"]["ssh_tunnel"] == 1
    assert payload["counts"]["bridge"] == 1
    assert {sample["kind"] for sample in payload["samples"]} == {"mcp", "ssh_tunnel", "bridge"}


def test_live_matrix_payload_is_redacted_and_has_required_cases(monkeypatch):
    monkeypatch.setattr(
        cli_runtime,
        "deployment_status_payload",
        lambda args: {"ok": True, "repo": {"head": "abc123"}, "liveRequested": bool(args.live)},
    )

    payload = cli_runtime.live_matrix_payload(live_matrix_args(live=True))

    assert payload["schema_version"] == "bbg2pc.live_matrix.v1"
    assert payload["redacted"] is True
    assert payload["deployment"]["liveRequested"] is True
    assert "BBG_API_TOKEN" not in json.dumps(payload)
    case_ids = {case["id"] for case in payload["cases"]}
    assert "aapl_split_corporate_action_audit" in case_ids
    assert "aapl_total_return_history" in case_ids
    assert "workflow_review_escalation" in case_ids
