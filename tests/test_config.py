from __future__ import annotations

import argparse
import base64
import json
import stat
import subprocess
import uuid
from pathlib import Path

import pytest

from bbg2pc import config as config_mod
from bbg2pc import cli_config
from bbg2pc.cli_config import rebind_live_tunnel_config
from bbg2pc.tunnel import SshTunnelConfig


ROOT = Path(__file__).resolve().parents[1]


def make_config_home(name: str) -> Path:
    path = ROOT / ".runtime_local" / f"{name}-{uuid.uuid4().hex}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def isolate_config_env(monkeypatch: pytest.MonkeyPatch, config_home: Path) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_home))
    for key in (
        "BBG_CLIENT_ENV",
        "BBG2PC_CLIENT_ENV",
        "BBG_PROFILE",
        "BBG2PC_PROFILE",
        "BBG_API_TOKEN",
        "BBG_API_BASE_URL",
        "BBG_SSH_TARGET",
        "BBG_SSH_HOST",
    ):
        monkeypatch.delenv(key, raising=False)


def test_normalize_profile_name_rejects_path_segments():
    for value in (".", "..", "bad/name", r"bad\name"):
        with pytest.raises(ValueError):
            config_mod.normalize_profile_name(value)


def test_explicit_client_env_is_authoritative(monkeypatch: pytest.MonkeyPatch):
    config_home = make_config_home("explicit-env")
    workdir = config_home / "work"
    workdir.mkdir()
    isolate_config_env(monkeypatch, config_home)
    monkeypatch.chdir(workdir)

    config_dir = config_home / "bbg-2pc"
    repo_dir = workdir / ".bbg2pc"
    config_dir.mkdir(parents=True)
    repo_dir.mkdir()
    (config_dir / "client.env").write_text("BBG_SSH_TARGET=user-default\n", encoding="utf-8")
    (repo_dir / "client.env").write_text("BBG_SSH_TARGET=repo-local\n", encoding="utf-8")
    explicit = config_home / "explicit.env"
    explicit.write_text("BBG_SSH_TARGET=explicit\nBBG_API_TOKEN=secret\n", encoding="utf-8")
    monkeypatch.setenv("BBG_CLIENT_ENV", str(explicit))

    assert config_mod.default_client_env_paths() == [explicit]
    assert config_mod.load_client_env_defaults() == {
        "BBG_SSH_TARGET": "explicit",
        "BBG_API_TOKEN": "secret",
    }


def test_profile_env_overrides_default_config(monkeypatch: pytest.MonkeyPatch):
    config_home = make_config_home("profile-env")
    workdir = config_home / "work"
    workdir.mkdir()
    isolate_config_env(monkeypatch, config_home)
    monkeypatch.chdir(workdir)

    config_dir = config_home / "bbg-2pc"
    profile_dir = config_dir / "profiles"
    profile_dir.mkdir(parents=True)
    (config_dir / "client.env").write_text("BBG_SSH_TARGET=default-workstation\n", encoding="utf-8")
    (profile_dir / "research.env").write_text(
        "BBG_SSH_TARGET=profile-workstation\nBBG_NO_TUNNEL=1\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("BBG_PROFILE", "research")

    values = config_mod.load_client_env_defaults()

    assert values["BBG_SSH_TARGET"] == "profile-workstation"
    assert values["BBG_NO_TUNNEL"] == "1"
    assert config_mod.loaded_client_env_paths() == [
        config_dir / "client.env",
        profile_dir / "research.env",
    ]


def test_render_env_file_keeps_non_client_keys():
    text = config_mod.render_env_file(
        {
            "BBG_API_TOKEN": "secret",
            "BBG_API_PORT": "8787",
            "BBG_API_HOST": "127.0.0.1",
            "EMPTY_VALUE": "",
        },
        title="server",
    )

    assert "BBG_API_TOKEN=secret" in text
    assert "BBG_API_PORT=8787" in text
    assert "BBG_API_HOST=127.0.0.1" in text
    assert "EMPTY_VALUE" not in text


def test_write_private_env_file_uses_private_posix_modes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    chmod_calls: list[tuple[Path, int]] = []

    def fake_chmod(self: Path, mode: int) -> None:
        chmod_calls.append((self, mode))

    monkeypatch.setattr(config_mod.os, "name", "posix", raising=False)
    monkeypatch.setattr(Path, "chmod", fake_chmod)

    env_file = tmp_path / "new-config" / "client.env"
    config_mod.write_private_env_file(
        env_file,
        {"BBG_API_TOKEN": "secret"},
        overwrite=False,
        title="client",
    )

    assert env_file.read_text(encoding="utf-8").endswith("BBG_API_TOKEN=secret\n")
    assert (env_file.parent, stat.S_IRWXU) in chmod_calls
    assert (env_file, stat.S_IRUSR | stat.S_IWUSR) in chmod_calls


def test_write_private_env_file_repairs_windows_acl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    run_calls: list[list[str]] = []

    def fake_run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        run_calls.append(command)
        if command[:4] == ["whoami", "/user", "/fo", "csv"]:
            return subprocess.CompletedProcess(command, 0, stdout='"DOMAIN\\user","S-1-5-21-1000"\n', stderr="")
        if command and command[0] == "icacls":
            return subprocess.CompletedProcess(command, 0, stdout="processed", stderr="")
        raise AssertionError(f"unexpected command: {command}")

    monkeypatch.setattr(config_mod.os, "name", "nt", raising=False)
    monkeypatch.setattr(config_mod.subprocess, "run", fake_run)

    env_file = tmp_path / "server.env"
    config_mod.write_private_env_file(
        env_file,
        {"BBG_API_TOKEN": "secret"},
        overwrite=False,
        title="server",
    )

    icacls_calls = [command for command in run_calls if command and command[0] == "icacls"]
    assert icacls_calls
    assert str(env_file) in icacls_calls[-1]
    assert "/inheritance:r" in icacls_calls[-1]
    assert "*S-1-5-21-1000:(F)" in icacls_calls[-1]
    assert "*S-1-5-18:(F)" in icacls_calls[-1]
    assert "*S-1-5-32-544:(F)" in icacls_calls[-1]


def test_server_env_acl_warning_reports_repair_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    server_env = tmp_path / "server.env"
    server_env.write_text("BBG_API_TOKEN=secret\n", encoding="utf-8")

    def fake_run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=f"{server_env} BUILTIN\\Users:(I)(RX)\n",
            stderr="",
        )

    monkeypatch.setattr(cli_config.os, "name", "nt", raising=False)
    monkeypatch.setattr(cli_config.subprocess, "run", fake_run)
    monkeypatch.setattr(
        cli_config,
        "windows_private_acl_repair_command",
        lambda path: ["icacls", str(path), "/inheritance:r", "/grant:r", "*S-1-5-21-1000:(F)"],
    )

    warning = cli_config.server_env_acl_warning(server_env)

    assert warning is not None
    assert warning["code"] == "SERVER_ENV_BROAD_ACL"
    assert warning["severity"] == "error"
    assert warning["repairCommand"] == [
        "icacls",
        str(server_env),
        "/inheritance:r",
        "/grant:r",
        "*S-1-5-21-1000:(F)",
    ]


def test_config_doctor_fails_on_acl_security_error(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    args = argparse.Namespace(profile="", live=False)
    client_args = argparse.Namespace(base_url="http://127.0.0.1:8787", api_token="secret", timeout=30)

    monkeypatch.setattr(cli_config, "effective_client_env", lambda _profile: {"BBG_API_TOKEN": "secret"})
    monkeypatch.setattr(cli_config, "default_client_args", lambda _profile: client_args)
    monkeypatch.setattr(cli_config, "resolve_tunnel_config", lambda _client_args: None)
    monkeypatch.setattr(cli_config, "loaded_client_env_paths", lambda _profile: [])
    monkeypatch.setattr(
        cli_config,
        "config_security_warnings",
        lambda: [
            {
                "code": "SERVER_ENV_BROAD_ACL",
                "severity": "error",
                "repairCommand": ["icacls", "server.env", "/inheritance:r"],
            }
        ],
    )

    assert cli_config.handle_config_doctor(args) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["warnings"][0]["repairCommand"] == ["icacls", "server.env", "/inheritance:r"]


def test_rebind_live_tunnel_config_uses_explicit_local_port():
    config = SshTunnelConfig(target="workstation", local_port=18787)

    rebound = rebind_live_tunnel_config(config, local_port=19001)

    assert rebound.local_port == 19001
    assert rebound.target == "workstation"


def test_rebind_live_tunnel_config_auto_uses_free_port_for_non_bridge_listener(monkeypatch: pytest.MonkeyPatch):
    config = SshTunnelConfig(target="workstation", local_port=18787)
    monkeypatch.setattr("bbg2pc.cli_config.is_http_health_ready", lambda _base_url: False)
    monkeypatch.setattr("bbg2pc.cli_config.is_tcp_port_open", lambda _host, _port: True)
    monkeypatch.setattr("bbg2pc.cli_config.find_free_tcp_port", lambda _host: 19002)

    rebound = rebind_live_tunnel_config(config, auto_local_port=True)

    assert rebound.local_port == 19002


def test_parse_env_text_matches_env_file_rules():
    values = cli_config.parse_env_text(
        """
        # comment
        export BBG_API_TOKEN='secret-token'
        BBG_API_PORT=8787
        malformed
        """
    )

    assert values["BBG_API_TOKEN"] == "secret-token"
    assert values["BBG_API_PORT"] == "8787"
    assert "malformed" not in values


def test_build_remote_server_env_read_command_uses_ssh_options():
    args = type(
        "Args",
        (),
        {
            "ssh_target": "workstation",
            "ssh_host": "",
            "ssh_user": "",
            "ssh_port": "2222",
            "identity_file": "C:/Users/example/.ssh/id_ed25519",
            "ssh_option": ["-J jump-host"],
        },
    )()

    command = cli_config.build_remote_server_env_read_command(args, r"C:\bbg path\server.env")

    assert command[:5] == ["ssh", "-p", "2222", "-i", "C:/Users/example/.ssh/id_ed25519"]
    assert "-J" in command
    assert "jump-host" in command
    assert "-o" in command
    assert "BatchMode=yes" in command
    assert "ConnectTimeout=10" in command
    assert command[-2] == "workstation"
    assert command[-1].startswith("powershell -NoProfile -EncodedCommand ")
    encoded_command = command[-1].rsplit(" ", 1)[-1]
    decoded_command = base64.b64decode(encoded_command).decode("utf-16le")
    assert "Get-Content -Raw -LiteralPath" in decoded_command
    assert r"C:\bbg path\server.env" in decoded_command


def test_build_remote_server_env_read_command_supports_ssh_host_without_alias():
    args = type(
        "Args",
        (),
        {
            "ssh_target": "",
            "ssh_host": "workstation.example",
            "ssh_user": "user",
            "ssh_port": "22",
            "identity_file": "",
            "ssh_option": [],
        },
    )()

    command = cli_config.build_remote_server_env_read_command(args, r"C:\server.env")

    assert command[-2] == "user@workstation.example"


def test_resolve_token_arg_reads_remote_env_without_printing(monkeypatch: pytest.MonkeyPatch):
    args = type(
        "Args",
        (),
        {
            "ssh_target": "workstation",
            "ssh_host": "",
            "ssh_user": "",
            "ssh_port": "22",
            "identity_file": "",
            "ssh_option": [],
        },
    )()
    monkeypatch.setattr(cli_config, "read_remote_server_env", lambda _args, _path: "BBG_API_TOKEN=secret-token\n")

    token = cli_config.resolve_token_arg("", from_remote_server_env=r"C:\server.env", ssh_args=args)

    assert token == "secret-token"


def test_init_ssh_client_from_remote_env_writes_token_but_redacts_stdout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    output = tmp_path / "client.env"
    args = type(
        "Args",
        (),
        {
            "profile": "",
            "path": str(output),
            "overwrite": False,
            "api_token": "",
            "from_server_env": "",
            "from_remote_server_env": r"C:\server.env",
            "base_url": "http://127.0.0.1:18787",
            "ssh_target": "workstation",
            "ssh_host": "",
            "ssh_user": "",
            "ssh_port": "22",
            "identity_file": "",
            "local_host": "127.0.0.1",
            "local_port": "18787",
            "remote_host": "127.0.0.1",
            "remote_port": "8787",
            "ssh_option": [],
        },
    )()
    monkeypatch.setattr(cli_config, "read_remote_server_env", lambda _args, _path: "BBG_API_TOKEN=secret-token\n")

    assert cli_config.handle_init_ssh_client(args) == 0

    assert "BBG_API_TOKEN=secret-token" in output.read_text(encoding="utf-8")
    stdout = capsys.readouterr().out
    assert "secret-token" not in stdout
    assert "remote-server-env" in stdout
