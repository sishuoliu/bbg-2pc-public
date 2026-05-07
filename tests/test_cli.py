from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]


def make_config_home(name: str) -> Path:
    path = ROOT / ".runtime_local" / f"{name}-{uuid.uuid4().hex}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def isolated_cli_env(config_home: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["XDG_CONFIG_HOME"] = str(config_home)
    env["PYTHONPATH"] = str(ROOT)
    for key in (
        "BBG_CLIENT_ENV",
        "BBG2PC_CLIENT_ENV",
        "BBG_API_TOKEN",
        "BBG_API_BASE_URL",
        "BBG_NO_TUNNEL",
        "BBG_PROFILE",
        "BBG2PC_PROFILE",
        "BBG_SSH_TARGET",
        "BBG_SSH_HOST",
    ):
        env.pop(key, None)
    return env


def test_cli_help():
    result = subprocess.run(
        [sys.executable, "-m", "bbg2pc.cli", "--help"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "serve" in result.stdout
    assert "doctor" in result.stdout
    assert "home" in result.stdout
    assert "mcp" in result.stdout
    assert "init" in result.stdout
    assert "config" in result.stdout
    assert "version" in result.stdout
    assert "smoke" in result.stdout
    assert "token" in result.stdout
    assert "runtime-capabilities" in result.stdout
    assert "install" in result.stdout
    assert "update" in result.stdout
    assert "support" in result.stdout


def test_home_cli_prints_ssh_command_before_subcommand():
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "bbg2pc.cli",
            "home",
            "--ssh-target",
            "workstation",
            "ssh-command",
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    assert result.stdout.strip() == (
        "ssh -N -L 127.0.0.1:18787:127.0.0.1:8787 "
        "-o ExitOnForwardFailure=yes -o ServerAliveInterval=30 "
        "-o BatchMode=yes -o ConnectTimeout=10 workstation"
    )


def test_home_cli_prints_ssh_command_after_subcommand():
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "bbg2pc.cli",
            "home",
            "ssh-command",
            "--ssh-target",
            "workstation",
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    assert result.stdout.strip().endswith("ConnectTimeout=10 workstation")


def test_home_cli_reads_default_client_env_file():
    config = ROOT / ".runtime_local" / "test-client.env"
    try:
        config.parent.mkdir(exist_ok=True)
        try:
            config.write_text(
                "\n".join(
                    [
                        "BBG_SSH_TARGET=workstation",
                        "BBG_TUNNEL_LOCAL_PORT=18888",
                        "BBG_SSH_OPTION=-J jump-host",
                    ]
                ),
                encoding="utf-8",
            )
        except PermissionError:
            config = ROOT / "test-client.env"
            config.write_text(
                "\n".join(
                    [
                        "BBG_SSH_TARGET=workstation",
                        "BBG_TUNNEL_LOCAL_PORT=18888",
                        "BBG_SSH_OPTION=-J jump-host",
                    ]
                ),
                encoding="utf-8",
            )
        env = os.environ.copy()
        for key in (
            "BBG_SSH_TARGET",
            "BBG_SSH_HOST",
            "BBG_TUNNEL_LOCAL_PORT",
            "BBG_SSH_LOCAL_PORT",
            "BBG_SSH_OPTION",
            "BBG_SSH_OPTIONS",
        ):
            env.pop(key, None)
        env["BBG_CLIENT_ENV"] = str(config)

        result = subprocess.run(
            [sys.executable, "-m", "bbg2pc.cli", "home", "ssh-command"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            env=env,
        )

        assert result.returncode == 0
        assert "127.0.0.1:18888:127.0.0.1:8787" in result.stdout
        assert "-J jump-host workstation" in result.stdout
    finally:
        config.unlink(missing_ok=True)


def test_home_cli_profile_env_overrides_default_config():
    config_home = make_config_home("xdg-profile")
    config_dir = config_home / "bbg-2pc"
    profile_dir = config_dir / "profiles"
    profile_dir.mkdir(parents=True)
    (config_dir / "client.env").write_text("BBG_SSH_TARGET=default-workstation\n", encoding="utf-8")
    (profile_dir / "research.env").write_text("BBG_SSH_TARGET=profile-workstation\n", encoding="utf-8")
    env = isolated_cli_env(config_home)
    env["BBG_PROFILE"] = "research"

    result = subprocess.run(
        [sys.executable, "-m", "bbg2pc.cli", "home", "ssh-command"],
        cwd=str(config_home),
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode == 0
    assert result.stdout.strip().endswith("profile-workstation")


def test_init_ssh_client_writes_profile_config_and_show_redacts_token():
    config_home = make_config_home("xdg-init")
    env = isolated_cli_env(config_home)

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "bbg2pc.cli",
            "init",
            "ssh-client",
            "--profile",
            "research",
            "--api-token",
            "secret-token",
            "--ssh-target",
            "workstation",
        ],
        cwd=str(config_home),
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode == 0, result.stderr
    config = config_home / "bbg-2pc" / "profiles" / "research.env"
    assert config.is_file()
    text = config.read_text(encoding="utf-8")
    assert "BBG_API_TOKEN=secret-token" in text
    assert "BBG_SSH_TARGET=workstation" in text

    show = subprocess.run(
        [sys.executable, "-m", "bbg2pc.cli", "config", "show", "--profile", "research"],
        cwd=str(config_home),
        capture_output=True,
        text=True,
        env=env,
    )

    assert show.returncode == 0
    payload = json.loads(show.stdout)
    assert payload["profile"] == "research"
    assert payload["values"]["BBG_API_TOKEN"] == "<redacted>"
    assert payload["values"]["BBG_SSH_TARGET"] == "workstation"


def test_init_server_env_generates_token_and_local_client_can_read_it():
    config_home = make_config_home("server-env")
    server_env = config_home / "server.env"
    client_env = config_home / "client.env"
    env = isolated_cli_env(config_home)

    server = subprocess.run(
        [
            sys.executable,
            "-m",
            "bbg2pc.cli",
            "init",
            "server-env",
            "--path",
            str(server_env),
            "--print-token",
        ],
        cwd=str(config_home),
        capture_output=True,
        text=True,
        env=env,
    )
    assert server.returncode == 0, server.stderr
    server_payload = json.loads(server.stdout)
    token = server_payload["apiToken"]
    assert token and token != "<redacted>"
    assert "BBG_API_TOKEN=" + token in server_env.read_text(encoding="utf-8")

    client = subprocess.run(
        [
            sys.executable,
            "-m",
            "bbg2pc.cli",
            "init",
            "local-client",
            "--path",
            str(client_env),
            "--from-server-env",
            str(server_env),
        ],
        cwd=str(config_home),
        capture_output=True,
        text=True,
        env=env,
    )
    assert client.returncode == 0, client.stderr
    assert "BBG_API_TOKEN=" + token in client_env.read_text(encoding="utf-8")


def test_config_doctor_reports_missing_placeholder_token():
    config_home = make_config_home("xdg-doctor")
    env = isolated_cli_env(config_home)

    init = subprocess.run(
        [sys.executable, "-m", "bbg2pc.cli", "init", "local-client"],
        cwd=str(config_home),
        capture_output=True,
        text=True,
        env=env,
    )
    assert init.returncode == 0, init.stderr

    doctor = subprocess.run(
        [sys.executable, "-m", "bbg2pc.cli", "config", "doctor"],
        cwd=str(config_home),
        capture_output=True,
        text=True,
        env=env,
    )

    assert doctor.returncode == 1
    payload = json.loads(doctor.stdout)
    assert payload["ok"] is False
    assert payload["missing"] == ["BBG_API_TOKEN"]
    assert payload["mode"] == "direct"


def test_init_mcp_config_prints_profile_env():
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "bbg2pc.cli",
            "init",
            "mcp-config",
            "--profile",
            "research",
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["mcpServers"]["bbg-2pc"]["command"] == "bbg-mcp"
    assert payload["mcpServers"]["bbg-2pc"]["env"] == {"BBG_PROFILE": "research"}


def test_mcp_accepts_profile_argument_for_initialize():
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "bbg2pc.cli",
            "mcp",
            "--profile",
            "research",
        ],
        input='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25"}}\n',
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["result"]["serverInfo"]["version"] == "0.5.4"


def test_version_command_reports_package_version():
    result = subprocess.run(
        [sys.executable, "-m", "bbg2pc.cli", "version"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["name"] == "bbg-2pc"
    assert payload["version"] == "0.5.4"


def test_smoke_command_is_ci_safe_without_live_config():
    config_home = make_config_home("smoke")
    env = isolated_cli_env(config_home)

    result = subprocess.run(
        [sys.executable, "-m", "bbg2pc.cli", "smoke"],
        cwd=str(config_home),
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["version"]["version"] == "0.5.4"
    assert payload["mcp"]["hasHealthTool"] is True
    assert payload["mcp"]["hasRequestTool"] is True
    assert payload["scripts"]["bootstrapBloombergWorkstation"] is True


def test_token_command_generates_plain_token():
    result = subprocess.run(
        [sys.executable, "-m", "bbg2pc.cli", "token", "--bytes", "12", "--plain"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    assert len(result.stdout.strip()) >= 16


def test_runtime_capabilities_command_reports_bql_gate():
    result = subprocess.run(
        [sys.executable, "-m", "bbg2pc.cli", "runtime-capabilities"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["schema_version"] == "bbg2pc.runtime_capabilities.v1"
    assert payload["mcp_tools"]["bbg_bql"] == "disabled"
    assert payload["bql"]["decision"] in {"NO_GO", "NO_GO_ENTITLEMENT_UNVERIFIED"}


def test_home_cli_reference_helpers_accept_overrides():
    for command, default_field in (
        ("index-members", "INDX_MEMBERS"),
        ("etf-holdings", "ETF_UNDL_HOLDINGS"),
        ("chain", "CHAIN_TICKERS"),
    ):
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "bbg2pc.cli",
                "home",
                "--no-tunnel",
                "--base-url",
                "http://127.0.0.1:9",
                "--api-token",
                "secret",
                command,
                "SPX Index",
                "--field",
                default_field,
                "--override",
                "END_DATE_OVERRIDE=20260428",
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )

        assert result.returncode != 2, result.stderr

    bond = subprocess.run(
        [
            sys.executable,
            "-m",
            "bbg2pc.cli",
            "home",
            "--no-tunnel",
            "--base-url",
            "http://127.0.0.1:9",
            "--api-token",
            "secret",
            "bond-analytics",
            "US91282CKV27 Govt",
            "--override",
            "SETTLE_DT=20260428",
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )

    assert bond.returncode != 2, bond.stderr


def test_home_cli_reference_helpers_pass_overrides_to_client(capsys):
    from bbg2pc import cli_client

    class FakeClient:
        def __init__(self):
            self.calls = []

        def index_members(self, securities, **kwargs):
            self.calls.append(("index_members", securities, kwargs))
            return {"operation": "index_members", "results": []}

        def etf_holdings(self, securities, **kwargs):
            self.calls.append(("etf_holdings", securities, kwargs))
            return {"operation": "etf_holdings", "results": []}

        def chain(self, securities, **kwargs):
            self.calls.append(("chain", securities, kwargs))
            return {"operation": "chain", "results": []}

        def bond_analytics(self, securities, **kwargs):
            self.calls.append(("bond_analytics", securities, kwargs))
            return {"operation": "bond_analytics", "results": []}

    client = FakeClient()
    common = {
        "security": "SPX Index",
        "field": "INDX_MEMBERS",
        "override": ["END_DATE_OVERRIDE=20260428"],
        "timeout_seconds": 12,
        "update": True,
        "output_format": "raw",
    }

    cli_client.handle_index_members(client, SimpleNamespace(**common))
    cli_client.handle_etf_holdings(client, SimpleNamespace(**{**common, "field": "ETF_UNDL_HOLDINGS"}))
    cli_client.handle_chain(client, SimpleNamespace(**{**common, "field": "CHAIN_TICKERS"}))
    cli_client.handle_bond_analytics(
        client,
        SimpleNamespace(
            security="US91282CKV27 Govt",
            fields="YLD_YTM_MID",
            override=["SETTLE_DT=20260428"],
            timeout_seconds=12,
            update=True,
            output_format="raw",
        ),
    )
    capsys.readouterr()

    assert client.calls[0][2]["overrides"] == {"END_DATE_OVERRIDE": "20260428"}
    assert client.calls[1][2]["overrides"] == {"END_DATE_OVERRIDE": "20260428"}
    assert client.calls[2][2]["overrides"] == {"END_DATE_OVERRIDE": "20260428"}
    assert client.calls[3][2]["overrides"] == {"SETTLE_DT": "20260428"}
    assert client.calls[3][2]["fields"] == ["YLD_YTM_MID"]


def test_home_cli_bdp_can_print_records_output(monkeypatch, capsys, tmp_path):
    from bbg2pc import cli_client

    class FakeClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def bdp(self, securities, fields, **_kwargs):
            return {"results": [{"security": securities[0], "field_data": {fields[0]: 123.4}}]}

    monkeypatch.setattr(cli_client, "BloombergHttpClient", FakeClient)
    monkeypatch.setenv("BBG2PC_STATE_DIR", str(tmp_path / "state"))
    args = cli_client.default_client_args()
    args.base_url = "http://127.0.0.1:9"
    args.api_token = "secret"
    args.no_tunnel = True
    args.client_handler = cli_client.handle_bdp
    args.security = "AAPL US Equity"
    args.fields = "PX_LAST"
    args.override = []
    args.timeout_seconds = None
    args.update = False
    args.output_format = "records"

    cli_client.run_client_command(args)
    captured = capsys.readouterr()
    payload = json.loads(captured.out)

    assert payload["output_format"] == "records"
    assert payload["records"] == [{"security": "AAPL US Equity", "PX_LAST": 123.4}]


def test_home_cli_total_return_adds_data_semantics(monkeypatch, capsys, tmp_path):
    from bbg2pc import cli_client

    class FakeClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def bdh(self, securities, fields, start_date, end_date, **_kwargs):
            field = fields[0]
            return {
                "operation": "bdh",
                "results": [
                    {
                        "security": securities[0],
                        "rows": [
                            {"date": start_date, field: 100.0},
                            {"date": end_date, field: 101.0},
                        ],
                    }
                ],
            }

    monkeypatch.setattr(cli_client, "BloombergHttpClient", FakeClient)
    monkeypatch.setenv("BBG2PC_STATE_DIR", str(tmp_path / "state"))
    args = cli_client.default_client_args()
    args.base_url = "http://127.0.0.1:9"
    args.api_token = "secret"
    args.no_tunnel = True
    args.client_handler = cli_client.handle_total_return_history
    args.security = "SPX Index"
    args.field = "TOT_RETURN_INDEX_GROSS_DVDS"
    args.return_type = "gross"
    args.series = "index"
    args.start = "2026-01-01"
    args.end = "2026-01-02"
    args.periodicity = "DAILY"
    args.override = []
    args.timeout_seconds = None
    args.update = False
    args.output_format = "raw"

    cli_client.run_client_command(args)
    payload = json.loads(capsys.readouterr().out)
    semantics = payload["data_semantics"]

    assert semantics["semantic_type"] == "total_return_history"
    assert semantics["is_total_return"] is True
    assert semantics["date_range"] == {"start_date": "2026-01-01", "end_date": "2026-01-02"}
    assert semantics["field_validation"]["response_check"]["usable"] is True


def test_support_bundle_writes_redacted_manifest(tmp_path):
    output = tmp_path / "support.json"
    result = subprocess.run(
        [sys.executable, "-m", "bbg2pc.cli", "support", "bundle", "--write", str(output)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    assert output.is_file()
    bundle = json.loads(output.read_text(encoding="utf-8"))
    assert bundle["redacted"] is True
    assert "deployment" in bundle
    assert "BBG_API_TOKEN" not in json.dumps(bundle)


def test_support_workflow_review_writes_helpdesk_packet(tmp_path):
    output = tmp_path / "workflow-review.json"
    result = subprocess.run(
        [sys.executable, "-m", "bbg2pc.cli", "support", "workflow-review", "--write", str(output)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    packet = json.loads(output.read_text(encoding="utf-8"))
    assert packet["schema_version"] == "bbg2pc.workflow_review_support.v1"
    assert packet["redacted"] is True
    assert packet["bloomberg_helpdesk_contact"]["full_name"] == "<your-full-name>"
    assert "BBG_API_TOKEN" not in json.dumps(packet)


def test_verify_live_matrix_writes_redacted_case_registry(tmp_path):
    output = tmp_path / "live-matrix.json"
    result = subprocess.run(
        [sys.executable, "-m", "bbg2pc.cli", "verify", "live-matrix", "--write", str(output)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["writtenTo"] == str(output)
    matrix = json.loads(output.read_text(encoding="utf-8"))
    assert matrix["schema_version"] == "bbg2pc.live_matrix.v1"
    assert matrix["redacted"] is True
    assert any(case["id"] == "aapl_split_corporate_action_audit" for case in matrix["cases"])
    assert "BBG_API_TOKEN" not in json.dumps(matrix)


def test_windows_task_print_command_does_not_execute():
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "bbg2pc.cli",
            "install",
            "windows-task",
            "--start-now",
            "--print-command",
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert "install_bloomberg_api_scheduled_task.ps1" in " ".join(payload["command"])
    assert "-StartNow" in payload["command"]


def test_update_client_dry_run_prints_plan_without_executing():
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "bbg2pc.cli",
            "update",
            "client",
            "--live",
            "--register-codex-mcp",
            "--dry-run",
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["dryRun"] is True
    assert [step["name"] for step in payload["steps"]] == [
        "git-status",
        "git-fetch",
        "git-pull",
        "pip-install",
        "smoke",
        "smoke-live",
        "codex-mcp-add",
    ]
    expected_mcp = str(Path(sys.executable).parent / ("bbg-mcp.exe" if os.name == "nt" else "bbg-mcp"))
    assert payload["bbgMcpCommand"] == expected_mcp
    assert payload["steps"][-1]["command"][-1] == expected_mcp
    assert "--auto-local-port" in payload["steps"][5]["command"]


def test_cli_doctor_runs():
    result = subprocess.run(
        [sys.executable, "-m", "bbg2pc.cli", "doctor"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "subprocess_python" in result.stdout
    assert "bloomberg" in result.stdout
