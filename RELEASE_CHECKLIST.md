# Release Checklist

Use this before pushing a release branch, merging to `main`, creating a GitHub
release, or changing repository visibility.

## Private GitHub Release

Private release means the repository remains access-controlled and can contain
private operational handoff files. It still must not contain secrets.

Required checks:

- Confirm the authoritative worktree is on the intended branch.
- Confirm `git status --short --branch` is clean before tagging or merging.
- Pull latest `origin/main` and avoid force-pushing unless explicitly required.
- Run offline tests with `python scripts/run_pytest.py`.
- Run package/install smoke with `bbg smoke`.
- Build wheel/sdist in an ignored outdir and run artifact install smoke with
  `python scripts/verify_package_artifact.py`.
- Run current-tree release safety scan with `python scripts/verify_release_safety.py`.
- Run live smoke with `bbg smoke --live` on a configured deployment.
- Confirm GitHub CI is green for the PR head.
- Confirm README setup steps match the current CLI.
- Confirm financial data semantics docs are linked and match the MCP response
  metadata contract.
- Confirm private handoff files are current if private agents depend on them.
- Confirm `CHANGELOG.md` and package version are correct for the release.
- Inspect `git diff --check`.
- Search staged/current files for tokens, private keys, env files, hostnames,
  generated logs, and build output.
- Confirm `.gitignore` covers runtime config, logs, caches, and local env files.

Useful commands:

```bash
git status --short --branch
git diff --check
python scripts/run_pytest.py
bbg smoke
python -m build --outdir .runtime_local/package-smoke-dist
python scripts/verify_package_artifact.py .runtime_local/package-smoke-dist
python scripts/verify_release_safety.py --dist-dir .runtime_local/package-smoke-dist
bbg smoke --live
git grep -n "BBG_API_TOKEN\\|PRIVATE KEY\\|BEGIN OPENSSH\\|server.env\\|client.env"
```

Manual review:

- No real `BBG_API_TOKEN`.
- No private SSH key or key material.
- No real `.env`, `client.env`, or `server.env`.
- No private logs containing request payloads.
- No unwanted generated `build/`, `dist/`, egg-info, cache, or runtime files.
- No stale test counts or old branch names in documentation.

## Public GitHub Release

Public release has a higher bar. Do not make a private repository public until
these checks pass.

Additional required checks:

- Remove private handoff files or move them to a private repository.
- Remove real user names, home directories, machine names, SSH aliases, private
  overlay-network hostnames, IP addresses, and organization-specific paths.
- Replace deployment examples with placeholders such as
  `<bloomberg-workstation-alias>` and `<same-token-as-server>`.
- Audit git history for secrets and private deployment details, not only the
  current tree.
- Rotate any token or SSH key that ever appeared in commits, logs, PRs, or
  issue comments.
- Confirm the README is usable by a new user without private context.
- Confirm license metadata is correct.
- Confirm Bloomberg Desktop API licensing and entitlement assumptions are stated.
- Confirm issue/security reporting guidance is present or intentionally omitted.
- Confirm `SECURITY.md` is current and does not expose private contact details.
- Confirm package metadata points to the public repository.
- Confirm README clone commands point to the public repository.
- Confirm release artifacts do not contain private config.
- Confirm public-network guidance routes through a TLS/auth gateway and does not
  present direct bridge exposure as a default deployment mode.
- Confirm generic `bbg_request` is documented as an expert escape hatch, not a
  replacement for semantic tools with adjustment/timezone guardrails.

Suggested public audit commands:

```bash
python scripts/dry_run_public_export.py .runtime_local/public-export-dry-run --force --release-safety
python scripts/verify_release_safety.py --release
git log --all --oneline --decorate
```

For deeper history scanning, use a dedicated secret scanner such as `gitleaks`
or an organization-approved equivalent before changing repository visibility.
If any real secret ever appeared in history, rotate it before public release.

## bbg-2pc Specific Runtime Checks

Bloomberg workstation:

- Bloomberg Terminal is open and logged in.
- `bbg2pc-server.exe` is running.
- `http://127.0.0.1:8787/healthz` returns `ok: true`.
- `/api/v1/health` reports Desktop API ready.
- `Test-NetConnection 127.0.0.1 -Port 8194` succeeds if live smoke is expected
  to pass.
- Windows Scheduled Task `bbg2pc-server` is installed if persistence is desired.
- Server remains bound to `127.0.0.1`.

Remote client:

- SSH to the Bloomberg workstation works non-interactively.
- `bbg home ssh-command` shows the expected local forwarding.
- `bbg config show` loads the intended config and redacts secrets.
- `bbg config doctor --live` succeeds.
- `bbg home bdp "AAPL US Equity" "PX_LAST"` or another entitled request works.
- CLI data commands that document `--output-format records` return a usable
  `records` array without dropping the raw structured payload.
- CLI reference helpers that document `--override FIELD=VALUE` pass overrides
  through to the bridge request.

MCP:

- `bbg-mcp` starts without traceback.
- `tools/list` returns the expected Bloomberg tools.
- `bbg_health` succeeds.
- One small data tool call succeeds.
- First-class data tools expose `data_semantics` without removing legacy helper
  metadata.
- `output_format: records` returns usable rows for both simplified `results`
  payloads and common raw Bloomberg `messages.securityData.fieldData` payloads.
- If optional Streamable HTTP MCP transport is included in the release, confirm
  stdio remains the default, the HTTP endpoint binds to `127.0.0.1` by default,
  non-localhost bind requires an explicit override, and docs warn against
  direct public exposure.

## If A Check Fails

- Fix documentation drift before merging.
- Fix tests or CI before merging.
- If live Bloomberg checks fail due entitlement or workflow review, preserve the
  full Bloomberg `responseError` and document the external state.
- If a secret was committed, do not only delete it in a later commit. Rotate the
  secret and audit history before public release.
