from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import tarfile
import tempfile
import venv
import zipfile
from collections.abc import Iterable
from email.parser import Parser
from pathlib import Path, PurePosixPath


FORBIDDEN_DIR_COMPONENTS = {
    ".bbg2pc",
    ".git",
    ".mypy_cache",
    ".pytest-bootstrap",
    ".pytest-packages",
    ".pytest-tmp",
    ".pytest_cache",
    ".ruff_cache",
    ".runtime_local",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "venv",
}
FORBIDDEN_FILE_NAMES = {
    ".env",
    "AGENT_BBG_ACCESS.md",
    "DELIVERY_NOTES.md",
    "PRIVATE_AGENT_HANDOFF.md",
    "client.env",
    "server.env",
}
FORBIDDEN_FILE_SUFFIXES = {
    ".db",
    ".key",
    ".log",
    ".p12",
    ".pem",
    ".pfx",
    ".ppk",
    ".pyc",
    ".pyo",
    ".sqlite",
    ".sqlite3",
}
SMOKE_COMMANDS = (
    ("bbg", "--help"),
    ("bbg2pc", "--help"),
    ("bbg", "smoke"),
    ("bbg-mcp", "--help"),
    ("bbg2pc-mcp", "--help"),
    ("bbg-mcp-http", "--help"),
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify bbg-2pc wheel/sdist artifacts and smoke-test the wheel.")
    parser.add_argument("dist_dir", type=Path, help="Directory containing exactly one wheel and one sdist.")
    parser.add_argument("--skip-venv-smoke", action="store_true", help="Only inspect artifact contents.")
    parser.add_argument("--venv-dir", type=Path, help="Reuse or create this venv instead of a temporary one.")
    args = parser.parse_args()

    dist_dir = args.dist_dir.resolve()
    wheel, sdist = find_artifacts(dist_dir)
    verify_archive(wheel)
    verify_archive(sdist)
    verify_wheel_metadata(wheel)
    print(f"Verified archive contents: {wheel.name}, {sdist.name}", flush=True)

    if not args.skip_venv_smoke:
        run_wheel_smoke(wheel, args.venv_dir)

    return 0


def find_artifacts(dist_dir: Path) -> tuple[Path, Path]:
    if not dist_dir.is_dir():
        raise SystemExit(f"Artifact directory does not exist: {dist_dir}")

    wheels = sorted(dist_dir.glob("*.whl"))
    sdists = sorted(dist_dir.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise SystemExit(
            f"Expected exactly one wheel and one .tar.gz sdist in {dist_dir}; "
            f"found {len(wheels)} wheel(s) and {len(sdists)} sdist(s)."
        )
    return wheels[0], sdists[0]


def verify_archive(artifact: Path) -> None:
    offenders: list[str] = []
    for member in archive_members(artifact):
        reason = forbidden_member_reason(member)
        if reason:
            offenders.append(f"{member} ({reason})")

    if offenders:
        lines = "\n  - ".join(offenders)
        raise SystemExit(f"{artifact.name} contains forbidden private/runtime files:\n  - {lines}")


def archive_members(artifact: Path) -> Iterable[str]:
    if artifact.suffix == ".whl":
        with zipfile.ZipFile(artifact) as package:
            yield from package.namelist()
        return

    if artifact.name.endswith(".tar.gz"):
        with tarfile.open(artifact, "r:gz") as package:
            for member in package.getmembers():
                yield member.name
        return

    raise SystemExit(f"Unsupported artifact type: {artifact}")


def verify_wheel_metadata(wheel: Path) -> None:
    with zipfile.ZipFile(wheel) as package:
        metadata_names = [name for name in package.namelist() if name.endswith(".dist-info/METADATA")]
        if len(metadata_names) != 1:
            raise SystemExit(f"Expected exactly one wheel METADATA file in {wheel.name}; found {len(metadata_names)}.")
        metadata = Parser().parsestr(package.read(metadata_names[0]).decode("utf-8"))

    extras = {value.strip().lower() for value in metadata.get_all("Provides-Extra", [])}
    requirements = [value.lower() for value in metadata.get_all("Requires-Dist", [])]
    if "http" not in extras:
        raise SystemExit(f"{wheel.name} does not declare the optional 'http' extra.")
    if not any(requirement.startswith("mcp") and "extra" in requirement and "http" in requirement for requirement in requirements):
        raise SystemExit(f"{wheel.name} does not declare the MCP dependency for the optional 'http' extra.")


def forbidden_member_reason(member: str) -> str:
    parts = normalized_parts(member)
    if not parts:
        return ""

    for left, right in zip(parts, parts[1:]):
        if left == "docs" and right == "plans":
            return "private planning docs"

    for part in parts:
        if part in FORBIDDEN_DIR_COMPONENTS:
            return f"forbidden directory {part}"

    filename = parts[-1]
    if filename in FORBIDDEN_FILE_NAMES:
        return f"forbidden file {filename}"
    suffix = PurePosixPath(filename).suffix
    if suffix in FORBIDDEN_FILE_SUFFIXES:
        return f"forbidden suffix {suffix}"
    return ""


def normalized_parts(member: str) -> tuple[str, ...]:
    normalized = str(member).replace("\\", "/").strip("/")
    return tuple(part for part in PurePosixPath(normalized).parts if part not in {"", "."})


def run_wheel_smoke(wheel: Path, venv_dir: Path | None) -> None:
    if venv_dir is not None:
        smoke_venv = venv_dir.resolve()
        smoke_venv.parent.mkdir(parents=True, exist_ok=True)
        venv.EnvBuilder(with_pip=True, clear=True).create(smoke_venv)
        with tempfile.TemporaryDirectory(prefix="bbg2pc-package-smoke-work-") as temp_work:
            run_smoke_in_venv(wheel, smoke_venv, Path(temp_work))
        return

    with tempfile.TemporaryDirectory(prefix="bbg2pc-package-smoke-") as temp_root:
        root = Path(temp_root)
        smoke_venv = root / "venv"
        work_dir = root / "work"
        work_dir.mkdir()
        venv.EnvBuilder(with_pip=True).create(smoke_venv)
        run_smoke_in_venv(wheel, smoke_venv, work_dir)


def run_smoke_in_venv(wheel: Path, smoke_venv: Path, work_dir: Path) -> None:
    python = venv_python(smoke_venv)
    bin_dir = python.parent
    env = isolated_smoke_env(bin_dir, work_dir)

    run_checked(
        [str(python), "-m", "pip", "install", "--disable-pip-version-check", "--no-input", str(wheel)],
        work_dir,
        env,
    )
    for command in SMOKE_COMMANDS:
        executable = shutil.which(command[0], path=str(bin_dir))
        if executable is None:
            raise SystemExit(f"Console script was not installed: {command[0]}")
        run_checked([executable, *command[1:]], work_dir, env)
    print(f"Installed wheel and ran {len(SMOKE_COMMANDS)} console-script smoke commands.", flush=True)


def venv_python(smoke_venv: Path) -> Path:
    if os.name == "nt":
        return smoke_venv / "Scripts" / "python.exe"
    return smoke_venv / "bin" / "python"


def isolated_smoke_env(bin_dir: Path, work_dir: Path) -> dict[str, str]:
    env = dict(os.environ)
    for key in list(env):
        if key.startswith("BBG_") or key.startswith("BBG2PC_"):
            env.pop(key)
    env["BBG_CLIENT_ENV"] = str(work_dir / "missing-client.env")
    env["PYTHONNOUSERSITE"] = "1"
    env["XDG_CONFIG_HOME"] = str(work_dir / "xdg-config")
    env["APPDATA"] = str(work_dir / "appdata")
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    return env


def run_checked(command: list[str], cwd: Path, env: dict[str, str]) -> None:
    print("+ " + " ".join(command), flush=True)
    subprocess.run(command, cwd=cwd, env=env, check=True)


if __name__ == "__main__":
    raise SystemExit(main())
