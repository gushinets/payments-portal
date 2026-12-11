# DEV-967 — Verify Portal and Kernel contract changes on two revisions

## Final Expected Outcome

A PR author can use either repository's `Peer impact` section to determine when to run the joint test, which Portal and Kernel SHAs to check, and what to show the reviewer. The reviewer can identify the tested pair, the behavior checked, the result, and whether another run is due.

Delivery consists of updates to both integration guides and PR templates, this shared plan in Portal, and one successful joint HTTP demonstration on a clean candidate pair. The existing Portal-owned harness and the two applications supply the runtime under test. GitHub Actions automation belongs to [DEV-969](https://linear.app/paveldik/issue/DEV-969), and deployed billing acceptance belongs to [DEV-767](https://linear.app/paveldik/issue/DEV-767). [DEV-967 acceptance criteria](https://linear.app/paveldik/issue/DEV-967/proveryat-izmeneniya-kontrakta-portal-kernel-sovmestnym-progonom-dvuh#comment-ce94a020-e5e2-43d6-958e-7e8aea4ae882)

## Status and Starting Point

- State: active
- Owner: Portal and Kernel implementation owners
- Last updated: 2026-12-11
- Review date: 2026-12-11
- Step 1: complete locally. Both documentation validators and their targeted tests passed. Portal's validator ran directly through the prepared Python environment because the installed npm version did not match the repository pin.
- Next action: begin Step 2 after separately authorized candidate commits and verification of local Docker access.
- Blocker: joint runtime acceptance needs access to a local Docker daemon and the pinned PostgreSQL image. The documentation step is independent of this prerequisite.

Portal starts on `ANY-967` at `ad44f0dbbf75e0b153e98d6b410ff400857670c3`. Kernel starts on `ANY-967` at `0f271c9f5810f6227e4750ff5e46a0ed6598e46d`. Both SHAs matched their respective local `origin/main` refs during planning. This file in Portal is the canonical plan for both branches. The Kernel PR links to it at the Portal candidate SHA.

Both documentation validators passed during planning. Portal's integration-authority tests and Kernel's documentation-validator tests passed. Pytest collected the selected joint HTTP test. Kernel's `doctor` passed with a Docker warning, and the local Docker socket denied access in the planning session. The joint HTTP test has yet to run on the candidate pair.

## Step 1 — Document the Verification Rule in Both Repositories

**Goal.** Authors reach the rule from either PR template and make the same decision for the same kind of change. This step can finish before Docker access is available.

1. Review the current branch and worktree state in both repositories. Read the root agent instructions, Portal's documentation instructions, both integration guides and the two PR templates. Run `./.quick-check-venv/bin/python scripts/agent/runner.py doctor` from Kernel before the first documentation edit. Record a Docker warning for Step 2 and proceed with the independent docs work. [Portal agent instructions](../../../AGENTS.md), [Portal docs instructions](../../AGENTS.md), [Kernel agent instructions](https://github.com/gushinets/anytoolai-platform/blob/0f271c9f5810f6227e4750ff5e46a0ed6598e46d/AGENTS.md#before-coding)
2. Add the rule under **Change and verification workflow** in Portal's `docs/integrations/platform-kernel.md` and Kernel's `docs/integrations/payment-portal.md`. Link to the existing Portal harness instructions for commands. Use a relative link within Portal and an HTTPS link from Kernel. [Portal guide](../../integrations/platform-kernel.md#change-and-verification-workflow), [Kernel guide](https://github.com/gushinets/anytoolai-platform/blob/0f271c9f5810f6227e4750ff5e46a0ed6598e46d/docs/integrations/payment-portal.md#change-and-verification-workflow), [Joint harness instructions](../../../tools/joint_paid_runtime/README.md)
3. Update `Peer impact` in `.github/pull_request_template.md` in both repositories. Keep the fields for the affected contract and linked peer work. Add the joint-run trigger, a link to the local guide, and prompts for the SHA pair, scenario, result, and evidence. A brief reason in `Peer impact` is sufficient for an internal change that leaves the peer unaffected.

Use the following rules in both guides.

- **Trigger.** Run jointly when a change affects behavior the peer relies on. Examples include delegated login, the product or metric contract, paid access and invalidation, metering, replay, and the delivery or display of usage.
- **Pair.** For two linked PRs, take both current PR head SHAs. For a one-sided PR, take its head and the pinned SHA of the peer's target branch. If a different peer version has been agreed for the intended pairing, record its SHA and the reason. Run from clean checkouts and report the two actual revisions from `sources.json`.
- **Rerun.** Repeat when a commit or rebase changes the tested contract, scenario behavior, or test conditions. Until then, record the new pair and scenario as `Pending`. Give documentation-only and other unrelated changes a short explanation in `Peer impact`, and preserve the original tested SHAs on the existing evidence.
- **Scenario.** Cover the main paid path from login and confirmed access to successful execution and expected usage in Portal. Check the expected outcome at the changed boundary in the same run or with an existing targeted check. Use HTTP for server-side changes, including the cabinet API for usage. Use the existing `--browser` mode for cross-app browser changes such as PKCE launch, recovery, or cabinet rendering. If the browser scenario cannot exercise a changed server-side outcome, add the relevant existing HTTP case.
- **Evidence.** Record the actual pair, scenario or command, outcome, and test substitutes. Use one shareable result linked from both PRs. A pending entry identifies the pair and scenario still awaiting verification.

**Checks.** Run from the corresponding repository root. Run `git diff --check` in both repositories and compare the two guides and templates for equivalent rules.

```bash
# Portal
./.venv/bin/python scripts/repo.py docs check
./.venv/bin/python -m pytest -q apps/api/tests/test_repository_docs.py -k integration_authority

# Kernel
./.quick-check-venv/bin/python scripts/agent/runner.py validate-docs
./.quick-check-venv/bin/python -m pytest -q tests/test_validate_docs.py
```

**AI execution prompt**

> Execute Step 1 of DEV-967 only. Use the sibling `payments-portal` and `anytoolai-platform` repositories on their existing `ANY-967` branches. Read Portal's `docs/exec-plans/active/ANY-967-implementation-plan.md`, both root `AGENTS.md` files, Portal's `docs/AGENTS.md`, the two integration guides and the two PR templates. Run Kernel's doctor before editing. Update both guides and templates using the trigger, SHA selection, rerun, scenario and evidence rules in the plan. Run the listed documentation checks and inspect both diffs. Diagnose failures, fix regressions introduced by this step and rerun the affected checks. Report changed files, actual check results and any issue that blocks handoff. Leave the joint runtime run for Step 2. The task grants no staging, commits, pushes, checkout changes, merges, rebases, dependency installation, edits to other worktrees or external writes.

**Proposed commits**

- Portal — `ANY-967 - Document joint Portal and Kernel verification`
- Kernel — `ANY-967 - Document peer contract verification for Kernel changes`

## Step 2 — Run Acceptance on the Clean Candidate Pair

**Entry conditions.** Step 1 documentation checks have passed. Both candidate commits exist after separately authorized Git actions, and their checkouts are clean. If the PRs already exist, verify that the checked-out SHAs are their current heads. Before PR publication, test the exact local commits selected as those heads and confirm the match at handoff. A run on the original `main` pair is a baseline and can be used to diagnose the environment.

1. Record `git rev-parse HEAD` and check `git status --porcelain=v1 --untracked-files=all` in both repositories. Verify that the prepared Portal and Kernel Python environments can run the harness and that the authorized local Docker daemon has the exact PostgreSQL image pinned by both Compose configurations. The harness starts fresh test databases with `--pull never` and cleans its own test resources. If access, the image, or dependencies are unavailable, record the prerequisite and keep joint acceptance pending.
2. From the Portal root, run the existing paid lifecycle test. A fresh private temporary directory binds the pytest result to the run's `sources.json`.

   ```bash
   any967_kernel_root="$(cd ../anytoolai-platform && pwd -P)" || exit 1
   any967_run_root="$(mktemp -d /tmp/any967-joint.XXXXXX)" || exit 1
   TMPDIR="$any967_run_root" ANY766_KERNEL_ROOT="$any967_kernel_root" \
     ./.venv/bin/python -m pytest -q \
     tools/joint_paid_runtime/tests/test_paid_runtime.py::test_real_joint_paid_execution_replay_lifecycle_and_retained_storage \
     >"$any967_run_root/pytest.log" 2>&1
   ```

3. Require the selected test to pass. It exercises delegated identity and purchased access, Kernel results, expected usage from `/api/paid-usage`, refusal of a new start after revocation, and replay of the accepted request. Compare both revisions in this invocation's `sources.json` with the intended candidate pair. Recheck both heads and worktree status. If the test fails, distinguish environment setup failure from a scenario assertion, examine only the local test evidence, and rerun after resolving an in-scope cause. Escalate an unrelated runtime defect before changing application code. [HTTP scenario](../../../tools/joint_paid_runtime/tests/test_paid_runtime.py#L183), [Source capture](../../../tools/joint_paid_runtime/runtime.py#L238)
4. Prepare one sanitized result for Portal's **Verification evidence**. Include the date, both full tested SHAs, command or scenario, outcome, and the external substitutes used by the harness: loopback LBX recordings, an SMTP sink, deterministic AI fixtures, and the synthetic second backend. Keep raw logs, environment files, and fixture credentials in the private run directory. When PR publication is authorized, both `Peer impact` sections can link to that result. Keep the evidence on the tested pair if the candidates later receive documentation-only edits, and record why it still applies.

**AI execution prompt**

> Execute Step 2 of DEV-967 only. Read Portal's `docs/exec-plans/active/ANY-967-implementation-plan.md`, both root `AGENTS.md` files, and the Portal joint harness instructions. Begin after Step 1 checks pass and both intended candidate commits are available in clean checkouts. Use separately authorized Git actions only. Run the pinned HTTP lifecycle test in this step with prepared dependencies and the local Docker daemon. Require an actual passing test and matching source SHAs. Diagnose startup and assertion failures separately, and report PASS, FAIL, BLOCKED or NOT_RUN with the consequence for acceptance. Prepare one sanitized result for both PRs. The task grants no installation, changes to shared databases, other worktrees or application code, PR publication or deployment.

## Final Verification and Review

- Walk both guides and templates through a two-PR change, a one-sided change with a pinned peer, a relevant rebase, and a documentation-only update. Confirm that both repositories explain the same rules and direct authors to the existing HTTP and browser entry points.
- Check that the planned documentation diff is limited to the two guides, the two PR templates, and this Portal plan. Compare any later candidate changes against the tested SHAs before referencing earlier evidence. For this documentation change, record the browser run as `NOT_RUN`.
- Require a passing Step 2 result with two matching tested SHAs and one linkable evidence record before considering DEV-967 complete. Until then, report the specific blocking prerequisite or failing scenario. When PR publication is authorized, use the `ANY-967 - …` title format and `https://linear.app/paveldik/issue/ANY-967` in the `Linear issue` section required by both PR metadata validators.
