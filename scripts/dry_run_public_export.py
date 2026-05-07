from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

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


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create a clean-history public-release dry-run export from the current tracked tree."
    )
    parser.add_argument("dest", type=Path, help="Destination directory for the dry-run export.")
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Source repository root.")
    parser.add_argument(
        "--public-repo-url",
        default="",
        help="Optional public repository URL. When provided, known private/public repo URLs in docs and metadata are rewritten.",
    )
    parser.add_argument(
        "--current-repo-url",
        default="https://github.com/sishuoliu/bbg-2pc-public",
        help="Current repository URL to replace when --public-repo-url is provided.",
    )
    parser.add_argument("--force", action="store_true", help="Replace an existing destination directory.")
    parser.add_argument(
        "--release-safety",
        action="store_true",
        help="Run scripts/verify_release_safety.py against the exported tree.",
    )
    parser.add_argument("--json", action="store_true", help="Print a machine-readable report.")
    args = parser.parse_args()

    payload = dry_run_public_export(
        repo=args.repo.resolve(),
        dest=args.dest.resolve(),
        public_repo_url=args.public_repo_url.strip(),
        current_repo_url=args.current_repo_url.strip(),
        force=args.force,
        run_release_safety=args.release_safety,
    )
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print_human_report(payload)
    return 0


def dry_run_public_export(
    *,
    repo: Path,
    dest: Path,
    public_repo_url: str = "",
    current_repo_url: str = "https://github.com/sishuoliu/bbg-2pc-public",
    force: bool = False,
    run_release_safety: bool = False,
) -> dict[str, object]:
    ensure_clean_tracked_worktree(repo)
    tracked_files = tracked_file_paths(repo)
    prepare_destination(dest, force=force)
    copied = copy_tracked_tree(repo, dest, tracked_files)
    rewritten_files: list[str] = []
    if public_repo_url:
        rewritten_files = rewrite_repo_urls(
            dest,
            current_repo_url=current_repo_url,
            public_repo_url=public_repo_url,
        )
    initialize_git_repo(dest)

    release_safety: dict[str, object] | None = None
    if run_release_safety:
        release_safety = run_release_safety_check(repo=repo, export_repo=dest)

    return {
        "ok": True,
        "schema_version": "bbg2pc.public_export_dry_run.v1",
        "source_repo": str(repo),
        "export_repo": str(dest),
        "tracked_file_count": len(copied),
        "public_repo_url": public_repo_url or None,
        "rewritten_files": rewritten_files,
        "release_safety": release_safety,
    }


def print_human_report(payload: dict[str, object]) -> None:
    print(f"Exported tracked tree to {payload['export_repo']}")
    print(f"Tracked files copied: {payload['tracked_file_count']}")
    if payload.get("public_repo_url"):
        print(f"Rewrote repo URLs to: {payload['public_repo_url']}")
    rewritten_files = payload.get("rewritten_files") or []
    if rewritten_files:
        print(f"Files rewritten: {', '.join(str(item) for item in rewritten_files)}")
    release_safety = payload.get("release_safety")
    if isinstance(release_safety, dict):
        print(f"Release safety ok: {release_safety.get('ok')}")


def ensure_clean_tracked_worktree(repo: Path) -> None:
    completed = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=no"],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise SystemExit("git status failed; run this from a git checkout")
    if completed.stdout.strip():
        raise SystemExit("source repository has uncommitted changes; commit or stash them before public export dry-run")


def tracked_file_paths(repo: Path) -> list[Path]:
    completed = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=str(repo),
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        raise SystemExit("git ls-files failed; run this from a git checkout")
    names = [name.decode("utf-8") for name in completed.stdout.split(b"\0") if name]
    return [repo / name for name in names]


def prepare_destination(dest: Path, *, force: bool) -> None:
    if dest.exists():
        if not force:
            raise SystemExit(f"destination already exists: {dest}")
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)


def copy_tracked_tree(repo: Path, dest: Path, tracked_files: list[Path]) -> list[str]:
    copied: list[str] = []
    for source_path in tracked_files:
        relative_path = source_path.relative_to(repo)
        target_path = dest / relative_path
        target_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_path, target_path)
        copied.append(relative_path.as_posix())
    return copied


def rewrite_repo_urls(dest: Path, *, current_repo_url: str, public_repo_url: str) -> list[str]:
    rewritten: list[str] = []
    current_repo_git = current_repo_url.rstrip("/") + ".git"
    public_repo_git = public_repo_url.rstrip("/") + ".git"
    current_issues = current_repo_url.rstrip("/") + "/issues"
    public_issues = public_repo_url.rstrip("/") + "/issues"

    for path in dest.rglob("*"):
        if not should_rewrite_file(path):
            continue
        text = path.read_text(encoding="utf-8")
        updated = (
            text.replace(current_repo_git, public_repo_git)
            .replace(current_issues, public_issues)
            .replace(current_repo_url, public_repo_url)
        )
        if updated == text:
            continue
        path.write_text(updated, encoding="utf-8")
        rewritten.append(path.relative_to(dest).as_posix())
    return rewritten


def should_rewrite_file(path: Path) -> bool:
    return path.is_file() and path.suffix in TEXT_SUFFIXES


def initialize_git_repo(dest: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=str(dest), check=True, capture_output=True)


def run_release_safety_check(*, repo: Path, export_repo: Path) -> dict[str, object]:
    script = repo / "scripts" / "verify_release_safety.py"
    completed = subprocess.run(
        [sys.executable, str(script), "--repo", str(export_repo), "--json"],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(completed.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
