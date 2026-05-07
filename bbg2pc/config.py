from __future__ import annotations

import csv
import os
import stat
import subprocess
from pathlib import Path
from typing import Mapping


PRIVATE_FILE_MODE = stat.S_IRUSR | stat.S_IWUSR
PRIVATE_DIR_MODE = stat.S_IRWXU

CLIENT_ENV_KEYS: tuple[str, ...] = (
    "BBG_API_BASE_URL",
    "BBG_API_TOKEN",
    "BBG_API_TIMEOUT",
    "BBG_NO_TUNNEL",
    "BBG_SSH_TARGET",
    "BBG_SSH_HOST",
    "BBG_SSH_USER",
    "BBG_SSH_PORT",
    "BBG_SSH_IDENTITY_FILE",
    "BBG_SSH_EXECUTABLE",
    "BBG_SSH_OPTION",
    "BBG_SSH_OPTIONS",
    "BBG_SSH_READY_TIMEOUT",
    "BBG_TUNNEL_LOCAL_HOST",
    "BBG_TUNNEL_LOCAL_PORT",
    "BBG_TUNNEL_REMOTE_HOST",
    "BBG_TUNNEL_REMOTE_PORT",
)

SECRET_KEYS = ("TOKEN", "SECRET", "PASSWORD", "PRIVATE_KEY", "IDENTITY_FILE")


def normalize_profile_name(profile: str | None = None) -> str:
    text = str(profile or "").strip()
    if text.lower() == "default":
        return ""
    if not text:
        return ""
    if text in {".", ".."} or "/" in text or "\\" in text:
        raise ValueError("Profile names must not contain path separators.")
    return text


def profile_from_env() -> str:
    return normalize_profile_name(os.getenv("BBG_PROFILE") or os.getenv("BBG2PC_PROFILE") or "")


def user_config_dirs() -> list[Path]:
    paths: list[Path] = []
    xdg_config_home = os.getenv("XDG_CONFIG_HOME")
    if xdg_config_home:
        paths.append(Path(xdg_config_home).expanduser() / "bbg-2pc")
        return unique_paths(paths)

    paths.append(Path.home() / ".config" / "bbg-2pc")
    appdata = os.getenv("APPDATA")
    if appdata:
        paths.append(Path(appdata).expanduser() / "bbg-2pc")
    return unique_paths(paths)


def default_user_config_dir() -> Path:
    xdg_config_home = os.getenv("XDG_CONFIG_HOME")
    if xdg_config_home:
        return Path(xdg_config_home).expanduser() / "bbg-2pc"

    appdata = os.getenv("APPDATA")
    if os.name == "nt" and appdata:
        return Path(appdata).expanduser() / "bbg-2pc"

    return Path.home() / ".config" / "bbg-2pc"


def client_env_path_for_profile(profile: str | None = None, explicit_path: str | None = None) -> Path:
    if explicit_path:
        return Path(explicit_path).expanduser()
    profile_name = normalize_profile_name(profile)
    config_dir = default_user_config_dir()
    if profile_name:
        return config_dir / "profiles" / f"{profile_name}.env"
    return config_dir / "client.env"


def default_client_env_paths(profile: str | None = None) -> list[Path]:
    profile_name = normalize_profile_name(profile if profile is not None else profile_from_env())
    explicit_paths = [
        Path(value).expanduser()
        for name in ("BBG_CLIENT_ENV", "BBG2PC_CLIENT_ENV")
        if (value := os.getenv(name))
    ]
    if explicit_paths:
        return unique_paths(explicit_paths)

    paths: list[Path] = []

    config_dirs = user_config_dirs()
    paths.extend(path / "client.env" for path in config_dirs)
    paths.append(Path.cwd() / ".bbg2pc" / "client.env")

    if profile_name:
        paths.extend(path / "profiles" / f"{profile_name}.env" for path in config_dirs)
        paths.append(Path.cwd() / ".bbg2pc" / "profiles" / f"{profile_name}.env")

    return unique_paths(paths)


def unique_paths(paths: list[Path]) -> list[Path]:
    unique: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        key = str(path)
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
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


def load_client_env_defaults(profile: str | None = None) -> dict[str, str]:
    values: dict[str, str] = {}
    for path in default_client_env_paths(profile):
        if path.is_file():
            values.update(parse_env_file(path))
    return values


def loaded_client_env_paths(profile: str | None = None) -> list[Path]:
    return [path for path in default_client_env_paths(profile) if path.is_file()]


def effective_client_env(profile: str | None = None) -> dict[str, str]:
    values = load_client_env_defaults(profile)
    for key in CLIENT_ENV_KEYS:
        value = os.getenv(key)
        if value:
            values[key] = value
    return values


def redact_env(values: Mapping[str, str]) -> dict[str, str]:
    redacted: dict[str, str] = {}
    for key, value in values.items():
        if is_secret_key(key) and value:
            redacted[key] = "<redacted>"
        else:
            redacted[key] = value
    return redacted


def is_secret_key(key: str) -> bool:
    upper = key.upper()
    return any(marker in upper for marker in SECRET_KEYS)


def render_env_file(values: Mapping[str, str], *, title: str) -> str:
    lines = [
        f"# {title}",
        "# Generated by bbg-2pc. Keep this file private and do not commit it.",
    ]
    written: set[str] = set()
    for key in CLIENT_ENV_KEYS:
        value = values.get(key)
        if value is not None and str(value) != "":
            lines.append(f"{key}={value}")
            written.add(key)
    for key, value in values.items():
        if key in written or str(value) == "":
            continue
        lines.append(f"{key}={value}")
    lines.append("")
    return "\n".join(lines)


def ensure_private_file(path: Path) -> None:
    ensure_private_path(path, directory=False)


def ensure_private_directory(path: Path) -> None:
    ensure_private_path(path, directory=True)


def ensure_private_path(path: Path, *, directory: bool) -> None:
    if os.name == "nt":
        repair_windows_private_acl(path)
        return

    try:
        path.chmod(PRIVATE_DIR_MODE if directory else PRIVATE_FILE_MODE)
    except OSError:
        pass


def repair_windows_private_acl(path: Path) -> None:
    command = windows_private_acl_repair_command(path)
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    if completed.returncode == 0:
        return

    detail = (completed.stderr or completed.stdout or "").strip() or "icacls failed"
    raise RuntimeError(f"Could not restrict Windows ACL for {path}: {detail}")


def windows_private_acl_repair_command(path: Path) -> list[str]:
    user_sid = windows_current_user_sid()
    return [
        "icacls",
        str(path),
        "/inheritance:r",
        "/grant:r",
        f"*{user_sid}:(F)",
        "*S-1-5-18:(F)",
        "*S-1-5-32-544:(F)",
    ]


def windows_current_user_sid() -> str:
    completed = subprocess.run(
        ["whoami", "/user", "/fo", "csv", "/nh"],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip() or "whoami failed"
        raise RuntimeError(f"Could not determine current Windows user SID: {detail}")

    rows = list(csv.reader(line for line in completed.stdout.splitlines() if line.strip()))
    if not rows or not rows[0]:
        raise RuntimeError("Could not determine current Windows user SID: no whoami output")

    sid = rows[0][-1].strip()
    if not sid.startswith("S-"):
        raise RuntimeError("Could not determine current Windows user SID: unexpected whoami output")
    return sid


def write_private_env_file(path: Path, values: Mapping[str, str], *, overwrite: bool, title: str) -> None:
    write_private_text_file(
        path,
        render_env_file(values, title=title),
        overwrite=overwrite,
        existing_message=f"{path} already exists. Pass --overwrite to replace it.",
    )


def write_private_text_file(path: Path, text: str, *, overwrite: bool = True, existing_message: str | None = None) -> None:
    if path.exists() and not overwrite:
        raise FileExistsError(existing_message or f"{path} already exists.")
    parent_existed = path.parent.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not parent_existed:
        ensure_private_directory(path.parent)
    path.write_text(text, encoding="utf-8")
    ensure_private_file(path)
