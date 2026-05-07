from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts import dry_run_public_export


def init_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=str(path), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(path), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(path), check=True)


def commit_all(path: Path, message: str) -> None:
    subprocess.run(["git", "add", "."], cwd=str(path), check=True)
    subprocess.run(["git", "commit", "-m", message], cwd=str(path), check=True, capture_output=True)


def test_dry_run_public_export_copies_only_tracked_files(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    init_repo(repo)
    (repo / "README.md").write_text("tracked", encoding="utf-8")
    (repo / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
    commit_all(repo, "init")

    (repo / "ignored.txt").write_text("ignore me", encoding="utf-8")
    (repo / "scratch.log").write_text("do not export", encoding="utf-8")

    dest = tmp_path / "export"
    payload = dry_run_public_export.dry_run_public_export(repo=repo, dest=dest, force=True)

    assert payload["ok"] is True
    assert (dest / "README.md").read_text(encoding="utf-8") == "tracked"
    assert (dest / ".gitignore").read_text(encoding="utf-8") == "ignored.txt\n"
    assert not (dest / "ignored.txt").exists()
    assert not (dest / "scratch.log").exists()
    assert (dest / ".git").exists()


def test_dry_run_public_export_rewrites_repo_urls(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    init_repo(repo)
    (repo / "pyproject.toml").write_text(
        '\n'.join(
            [
                '[project.urls]',
                'Homepage = "https://github.com/sishuoliu/bbg-2pc-public"',
                'Repository = "https://github.com/sishuoliu/bbg-2pc-public"',
                'Issues = "https://github.com/sishuoliu/bbg-2pc-public/issues"',
            ]
        ),
        encoding="utf-8",
    )
    (repo / "README.md").write_text(
        "git clone https://github.com/sishuoliu/bbg-2pc-public.git",
        encoding="utf-8",
    )
    commit_all(repo, "init")

    dest = tmp_path / "export"
    payload = dry_run_public_export.dry_run_public_export(
        repo=repo,
        dest=dest,
        public_repo_url="https://github.com/example/public-bbg-mcp",
        force=True,
    )

    pyproject_text = (dest / "pyproject.toml").read_text(encoding="utf-8")
    readme_text = (dest / "README.md").read_text(encoding="utf-8")
    assert "https://github.com/example/public-bbg-mcp" in pyproject_text
    assert "https://github.com/example/public-bbg-mcp/issues" in pyproject_text
    assert "https://github.com/example/public-bbg-mcp.git" in readme_text
    assert sorted(payload["rewritten_files"]) == ["README.md", "pyproject.toml"]


def test_dry_run_public_export_requires_clean_tracked_worktree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    init_repo(repo)
    readme = repo / "README.md"
    readme.write_text("tracked", encoding="utf-8")
    commit_all(repo, "init")
    readme.write_text("modified", encoding="utf-8")

    with pytest.raises(SystemExit, match="uncommitted changes"):
        dry_run_public_export.dry_run_public_export(repo=repo, dest=tmp_path / "export", force=True)
