from __future__ import annotations

from bbg2pc.tunnel import SshTunnelConfig, build_ssh_tunnel_command, normalize_ssh_options


def test_tunnel_config_base_url_defaults_to_local_bridge_port():
    config = SshTunnelConfig(target="workstation")

    assert config.base_url == "http://127.0.0.1:18787"


def test_build_ssh_tunnel_command_uses_expected_forward():
    config = SshTunnelConfig(
        target="user@workstation",
        local_host="127.0.0.1",
        local_port=18787,
        remote_host="127.0.0.1",
        remote_port=8787,
        ssh_options=("-p", "2222", "-i", "C:/Users/example/.ssh/id_ed25519"),
    )

    assert build_ssh_tunnel_command(config) == [
        "ssh",
        "-N",
        "-L",
        "127.0.0.1:18787:127.0.0.1:8787",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ServerAliveInterval=30",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        "-p",
        "2222",
        "-i",
        "C:/Users/example/.ssh/id_ed25519",
        "user@workstation",
    ]


def test_build_ssh_tunnel_command_does_not_override_explicit_ssh_options():
    config = SshTunnelConfig(
        target="user@workstation",
        ssh_options=(
            "-o",
            "ConnectTimeout=30",
            "-oBatchMode=no",
            "-p",
            "2222",
        ),
    )

    command = build_ssh_tunnel_command(config)

    assert "-p" in command
    assert "2222" in command
    assert "ConnectTimeout=10" not in command
    assert "BatchMode=yes" not in command
    assert "ConnectTimeout=30" in command
    assert "-oBatchMode=no" in command
    assert "ExitOnForwardFailure=yes" in command
    assert "ServerAliveInterval=30" in command


def test_normalize_ssh_options_accepts_split_or_shell_style_values():
    assert normalize_ssh_options(["-p 2222", "-i", "C:/id_workstation"]) == (
        "-p",
        "2222",
        "-i",
        "C:/id_workstation",
    )
