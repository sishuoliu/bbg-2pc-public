# bbg-2pc Agent Instructions

## Mission

Maintain `bbg-2pc` as a Bloomberg Desktop API bridge for local and remote
agent workflows.

Core priorities:

- Keep Bloomberg access private, token-safe, and localhost/SSH-tunnel based.
- Prefer the `bbg-2pc` MCP tools over web or stale model knowledge for market data.
- Preserve explicit financial-data semantics: adjusted price history is not total
  return, and raw `PX_LAST` must not be silently used for long-horizon returns.
- Keep public documentation free of private hostnames, usernames, tokens, and
  machine paths.

## Operating Rules

- Check `git status --short --branch` before edits.
- Do not revert unrelated dirty worktree changes.
- Use `rg` for search and `apply_patch` for manual file edits.
- Keep edits scoped to the requested behavior.
- Add focused tests for behavior changes.
- Run targeted tests first, then full tests when the blast radius is broad.
- Run `git diff --check` before committing.
- Use installed `addyosmani/agent-skills` workflows when they fit the task,
  especially `api-and-interface-design`, `debugging-and-error-recovery`,
  `test-driven-development`, `code-review-and-quality`,
  `security-and-hardening`, and `documentation-and-adrs`.

## Bloomberg Rules

- Never read, print, edit, or commit `BBG_API_TOKEN`.
- Call `bbg_health` before live Bloomberg requests from agents.
- Use `bbg_runtime_capabilities` before making BQL claims or describing bridge
  coverage boundaries. `bbg_bql` must stay disabled until the plan's runtime and
  entitlement gates pass.
- Prefer batch Bloomberg requests and existing helper tools.
- Use `bbg_price_history` for adjusted price history.
- Use `bbg_corporate_action_audit` when split/dividend/reverse-split effects or
  adjusted-history jumps need to be explained.
- Use `bbg_total_return_history` for performance or total-return series.
- For `bbg_bdh`, pass explicit `adjustment` when requesting price history:
  `raw`, `split`, `split_and_dividend`, or `terminal_default`.
- If Bloomberg returns `WORKFLOW_REVIEW_NEEDED`, stop retrying and tell the user
  to contact Bloomberg Help Desk with the structured contact info returned by the
  tool.
- Prefer semantic tools before generic `bbg_request`. If a workflow needs a raw
  Bloomberg request, use `bbg_capabilities`, discovery/schema,
  `bbg_request_template`, and `bbg_request_validate` first, then send with
  `bbg_request`; keep raw response details available through structured content
  or result handles.
- Use `bbg_cache_preflight` before broad or uncertain requests, and
  `bbg_usage_summary` to inspect local estimated units/cache behavior.
- Do not treat a synthesized cache hit as equivalent to an exact raw Bloomberg
  payload unless response metadata explicitly says it is raw-complete.

## Deployment Rules

After commits that change runtime, MCP tools, docs, or skills:

- Push the intended branch to GitHub.
- Run `pip install -e .` and `bbg smoke` on the target deployment.
- Run `bbg config doctor --live` when runtime connectivity may be affected.
- Use `bbg deployment status --json` for machine/branch/config/MCP/tunnel/process
  state.
- Use `skills/bloomberg-data-access/SKILL.md` as the canonical source for that
  deployed skill.

## Agent Delegation

Use subagents only when the user explicitly authorizes parallel work. For
substantial multi-slice development, prefer assigning independent tasks to
subagents with models matched to the task difficulty while the coordinator owns
planning, integration, review, and deployment.

Good delegation targets:

- read-only codebase exploration;
- Bloomberg field/financial correctness review;
- focused implementation slices with disjoint file ownership;
- deployment verification on target machines;
- final read-only review.

Do not parallelize:

- edits to the same file without explicit disjoint ownership;
- token/config changes;
- live Bloomberg requests that duplicate the same large batch;
- trivial, tightly coupled, or immediately blocking work where delegation adds
  coordination overhead;
- final integration decisions.

Every worker prompt must include:

- "Read AGENTS.md first."
- "You are not alone in the codebase; do not revert unrelated dirty worktree changes."
- explicit file/module ownership;
- allowed commands and tests;
- required final output format.
