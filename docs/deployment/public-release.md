# Public Release Procedure

Use this when moving `bbg-2pc` from a private working repository to a public
repository. Do not change a private repository to public until these checks are
complete.

## Recommended Path

Publish from a fresh public repository with clean history:

1. Pick the final public repository name and URL.
2. Export or copy the current clean working tree into a new repository.
3. Update package URLs in `pyproject.toml` to the public repository.
4. Update README clone commands to the public repository.
5. Run offline tests, build, and smoke checks.
6. Run a dedicated secret scanner on the new repository before first push.
7. Push to GitHub as private first, confirm CI, then make it public.

This avoids carrying private commit history into a public project.

Dry-run the export before creating the real public repository:

```bash
python scripts/dry_run_public_export.py \
  .runtime_local/public-export-dry-run \
  --force \
  --release-safety
```

When the final public repository URL is known, rewrite package/docs metadata
during the dry-run:

```bash
python scripts/dry_run_public_export.py \
  .runtime_local/public-export-dry-run \
  --force \
  --release-safety \
  --public-repo-url https://github.com/<org-or-user>/<public-repo>
```

## If Reusing History

Only reuse existing git history after a full audit:

```bash
python scripts/verify_release_safety.py --release
git log --all --oneline --decorate
```

Then run a dedicated history scanner such as `gitleaks` or an equivalent
organization-approved tool. If any real token, private key, host name, user
name, machine path, proprietary payload, or deployment note ever appeared in
history, rotate the affected secret and publish from a scrubbed history or a
fresh repository.

## Required Public Metadata

Before public release, confirm:

- `pyproject.toml` `Homepage`, `Repository`, and `Issues` point to the public
  repository.
- README clone commands point to the public repository.
- `CHANGELOG.md` contains the released version.
- `SECURITY.md` contains a usable reporting path without private contact
  details.
- GitHub Security Advisories or private vulnerability reporting are enabled
  for the public repository before users are directed to the advisory URL.
- CI passes on GitHub.
- Package artifacts do not include `build/`, `dist/`, local env files, logs,
  private handoff notes, or generated runtime data.

## What Must Stay Private

Do not publish:

- `BBG_API_TOKEN` or any derived token.
- `client.env`, `server.env`, or copied config files.
- Real SSH aliases, hostnames, usernames, IP addresses, private overlay-network
  names, or machine-specific paths.
- Bloomberg response payloads, unless your Bloomberg agreements explicitly
  allow that disclosure.
- Private deployment runbooks that name real machines or users.
