from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


PLACEHOLDER_MARKERS = (
    "<",
    "replace-",
    "same-token",
    "shared-secret",
    "secret-token",
    "generated-token",
    "provided-token",
    "existing-token",
)
TEXT_SUFFIXES = {
    ".cs",
    ".env",
    ".json",
    ".md",
    ".ps1",
    ".py",
    ".sh",
    ".toml",
    ".txt",
    ".yml",
    ".yaml",
}
PRIVATE_KEY_RE = re.compile(r"BEGIN (?:RSA |OPENSSH |EC |DSA |PRIVATE )?PRIVATE KEY")
PUBLIC_HOST_TERMS = ("tail" + "net", "tail" + "scale")
TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])['\"]?BBG_API_TOKEN['\"]?\s*[:=]\s*['\"]?([^'\"\s#,}|]+)")
WINDOWS_HOME_RE = re.compile(r"\b[A-Z]:\\Users\\(?!example\b|Public\b)[^\\\s<>]+", re.IGNORECASE)
POSIX_HOME_RE = re.compile(r"(?<![A-Za-z0-9_])/(?:home|Users)/(?!example\b|runner\b|Public\b)[^/\s<>]+")


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    code: str
    message: str

    def as_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "line": self.line,
            "code": self.code,
            "message": self.message,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify current tree, optional history scanner, and package artifacts.")
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Repository root. Defaults to the current directory.")
    parser.add_argument("--dist-dir", type=Path, help="Optional wheel/sdist directory to verify with verify_package_artifact.")
    parser.add_argument(
        "--release",
        action="store_true",
        help="Require an installed history secret scanner such as gitleaks or trufflehog.",
    )
    parser.add_argument("--json", action="store_true", help="Print a machine-readable JSON report.")
    args = parser.parse_args()

    repo = args.repo.resolve()
    findings = scan_repo(repo)
    history_scanners = available_history_scanners()
    errors: list[str] = []

    if args.release and not history_scanners:
        errors.append(
            "release mode requires an installed history scanner: install gitleaks, trufflehog, "
            "or an organization-approved equivalent before public release"
        )

    if args.dist_dir:
        verify_dist_dir(args.dist_dir.resolve())

    payload = {
        "ok": not findings and not errors,
        "schema_version": "bbg2pc.release_safety.v1",
        "repo": str(repo),
        "findings": [finding.as_dict() for finding in findings],
        "historyScanners": history_scanners,
        "errors": errors,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print_human_report(payload)
    return 0 if payload["ok"] else 1


def print_human_report(payload: dict[str, object]) -> None:
    if payload["ok"]:
        scanners = payload.get("historyScanners") or []
        scanner_text = ", ".join(str(scanner) for scanner in scanners) if scanners else "not installed"
        print(f"Release safety checks passed. History scanners: {scanner_text}.")
        return

    for finding in payload.get("findings", []):
        item = dict(finding)  # type: ignore[arg-type]
        print(f"{item['path']}:{item['line']}: {item['code']}: {item['message']}")
    for error in payload.get("errors", []):
        print(f"ERROR: {error}")


def scan_repo(repo: Path) -> list[Finding]:
    findings: list[Finding] = []
    for path in tracked_and_untracked_files(repo):
        if not should_scan_file(path):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        rel_path = path.relative_to(repo).as_posix()
        findings.extend(scan_text(text, rel_path))
    return findings


def tracked_and_untracked_files(repo: Path) -> list[Path]:
    completed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=str(repo),
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        raise SystemExit("git ls-files failed; run this from a git checkout")
    names = [name.decode("utf-8") for name in completed.stdout.split(b"\0") if name]
    return [repo / name for name in names]


def should_scan_file(path: Path) -> bool:
    if not path.is_file():
        return False
    if path.suffix in TEXT_SUFFIXES:
        return True
    return path.name in {".gitignore", "LICENSE"}


def scan_text(text: str, rel_path: str) -> list[Finding]:
    findings: list[Finding] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        token_match = TOKEN_RE.search(line)
        if token_match and looks_like_real_token(token_match.group(1)):
            findings.append(
                Finding(
                    rel_path,
                    line_no,
                    "POSSIBLE_REAL_BBG_TOKEN",
                    "BBG_API_TOKEN appears to contain a non-placeholder value",
                )
            )
        if PRIVATE_KEY_RE.search(line):
            findings.append(Finding(rel_path, line_no, "PRIVATE_KEY_MATERIAL", "private key marker found"))
        if WINDOWS_HOME_RE.search(line) or POSIX_HOME_RE.search(line):
            findings.append(Finding(rel_path, line_no, "PRIVATE_HOME_PATH", "user-specific home path found"))
        if any(term in line.lower() for term in PUBLIC_HOST_TERMS):
            findings.append(Finding(rel_path, line_no, "PRIVATE_OVERLAY_HOST", "private overlay-network term found"))
    return findings


def looks_like_real_token(value: str) -> bool:
    normalized = value.strip().strip("'\"")
    lower = normalized.lower()
    if not normalized:
        return False
    if any(marker in lower for marker in PLACEHOLDER_MARKERS):
        return False
    if normalized.startswith("$") or normalized.startswith("%"):
        return False
    return len(normalized) >= 20


def available_history_scanners() -> list[str]:
    return [name for name in ("gitleaks", "trufflehog") if shutil.which(name)]


def verify_dist_dir(dist_dir: Path) -> None:
    script = Path(__file__).with_name("verify_package_artifact.py")
    command = [sys.executable, str(script), str(dist_dir), "--skip-venv-smoke"]
    subprocess.run(command, check=True)


if __name__ == "__main__":
    raise SystemExit(main())
