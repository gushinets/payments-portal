# ANY-946 Password Reset Sessions Implementation Plan

> **Execution** — Use `superpowers:executing-plans` after the owner reviews this plan. The commands below are proposed checks.

**Goal** — After a successful password reset, Portal rejects every session authenticated with the old password, including sessions from overlapping sign-ins.

**Architecture** — Login and reset share the existing PostgreSQL lock on the scoped user row. Login verifies a request-local copy of the password hash before taking the lock and issues a session only if that copy still matches the refreshed row.

**Stack** — FastAPI, synchronous SQLAlchemy, PostgreSQL and pytest.

**Spec** — [Linear ANY-946](https://linear.app/paveldik/issue/ANY-946), observed Planned on 2026-12-01, and the owner-approved correction in assignment `ASG-20261201-946-implementation`.

## Race and transaction boundaries

Static inspection used the fork's locally recorded `upstream/main` at `7826d696a9a0aa6c69b0a395053201e7d08efd29`. Confirm the relevant code on freshly fetched team main before editing. The [Portal transaction map](../../../../ARCHITECTURE.md#current-transaction-map) identifies the use cases as transaction owners. The request dependency creates and closes the SQLAlchemy session.

- `login_user()` reads an active user by normalized email and deployment scope. It verifies the hash, stages `last_login_at` and an `AuthSession`, and owns their commit. A reset can commit after login verifies the hash and before login writes the session.
- `confirm_password_reset()` reads and checks the reset token's scope, locks the active user, then atomically claims the token, changes the password, invalidates the other reset tokens and revokes existing sessions. Its revocation update covers the exact tenant, region and user. A session inserted after that update can survive the reset on the inspected baseline.
- `lock_active_user_by_id_and_scope()` filters by user ID, tenant, region and active status. It uses `populate_existing()` to refresh SQLAlchemy's cached object and `with_for_update()` to lock the row through the transaction. PostgreSQL's Read Committed isolation gives each statement a fresh view and rechecks the row after a conflicting update commits. [PostgreSQL transaction isolation](https://www.postgresql.org/docs/18/transaction-iso.html#XACT-READ-COMMITTED)

## Correction and constraints

In `login_user(db: Session, *, tenant_id: str, region: str, email: str, password: str, client_ip: str | None, user_agent: str | None) -> AuthenticationResult`, keep the existing scoped lookup. Store the immutable `user.password_hash` string in a local variable named `verified_hash` before verifying it. The variable retains the verified value when SQLAlchemy refreshes the user. A missing user, missing hash or failed verification follows the existing invalid-credentials path. After verification, lock the same user by ID and scope and use the refreshed row for all subsequent work. An absent row or unequal hash raises `InvalidCredentialsError` and rolls back promptly.

From lock acquisition through commit, roll back and re-raise on any exception. Stage login metadata and the session after the locked check. Commit them together and return the existing authentication result after commit. This preserves PostgreSQL's user-before-session write order and leaves the expensive verification outside the row-lock interval.

| First operation | Outcome |
| --- | --- |
| Reset commits before login acquires the lock | Login sees the changed hash and refuses stale credentials with HTTP 401 and the existing `invalid_credentials` code. No session is issued. |
| Login acquires the lock first | Reset waits. Login commits its session, then reset acquires the row and its revocation update sees that committed session. Portal rejects it after reset completes. |

Preserve the server-owned tenant and region, active-user filter, response shape, session lifetime and validation, and reset's user-before-token locking and single-use semantics. A successful new login remains a new session. A consumed reset token remains unusable. The existing row lock coordinates across API processes and keeps the decision with the same transaction that writes the session. A separate lock service or session-version design would add infrastructure or stored state to an invariant PostgreSQL can enforce here. This change needs no migration.

Peer impact is none because the change is inside the Portal password-login transaction. Kernel's observed `PortalSessionClient.introspect()` consumes the existing introspection protocol and requires no contract or code change. [Portal integration map](../../../integrations/platform-kernel.md) · [Kernel consumer at the locally recorded peer main](https://github.com/gushinets/anytoolai-platform/blob/aeda2ec37859265a2aecca04c0c1221d79c07d08/apps/platform-api/src/anytoolai_platform_api/portal_session.py)

## Files and responsibilities

| Action | File | Responsibility |
| --- | --- | --- |
| Modify | [auth.py](../../../../apps/api/app/domains/identity/services/auth.py) | Lock and recheck the authenticated hash before staging login writes, and roll back on failure. |
| Modify and test | [test_password_reset_persistence_postgres.py](../../../../apps/api/tests/test_password_reset_persistence_postgres.py) | Add the regression cases using the existing `postgres_session_factory` and `db_session` fixtures, committed setup and independent SQLAlchemy sessions. Keep test-specific setup local. |
| Reuse | [identity queries](../../../../apps/api/app/infrastructure/queries/identity.py) | Scoped active-user lookup and refreshed row lock. |
| Preserve | [password reset service](../../../../apps/api/app/domains/identity/services/password_reset.py) and [reset persistence](../../../../apps/api/app/infrastructure/persistence/password_reset.py) | Reset transaction, token claim and invalidation, and scoped session revocation. |
| Index | [docs/README.md](../../../README.md) | Add one link to this implementation plan in the delivery worktree. |

## Execution

1. [ ] Inspect status and listed worktrees in the existing fork. Fetch `upstream` and `origin` and record their actual main SHAs. Recheck the login, reset and query code against the fetched upstream SHA.
2. [ ] Use `superpowers:using-git-worktrees` to create the dedicated worktree from that upstream SHA on `codex/any-946-password-reset-sessions` or a unique suffix. Prefer native tooling. For manual creation check the destination is unused and ignored if inside a checkout. Configure the branch to push to `origin`. Leave ANY-963's branch, files, environments and services intact.
3. [ ] Carry this plan into the new worktree and index it. Bring over the ignored personal instructions and diary with their provenance. Inspect the worktree toolchain and D: cache/temp paths before setup. On the inspected baseline use Python 3.12, uv 0.12.7, Node 24.22.1 and npm 11.19.1. Use `npm run repo:doctor`, `npm run sync:api` for locked API setup, and `npm run deps:install` if npm dependencies are needed for broader checks. Use only this worktree's root `.venv` and test database namespace. [Setup](../../../../README.md#start-here) · [PostgreSQL testing](../../../engineering/TESTING.md)
4. [ ] Write `test_reset_before_login_issuance_rejects_stale_password` and record the targeted failure against the unmodified service. Continue with the remaining scenarios below before changing production code.
5. [ ] Implement the correction in `login_user()` using the existing query helper. Keep the public signature and the existing error mapping.
6. [ ] Rerun the focused checks, then run the broadest supported canonical check. Review the diff, capture the base and final revision, and record actual results with any unrelated failures or skips. Prepare a local review-ready diff and suggested English PR text with the Linear link. Publishing and Linear changes require the owner's separate instruction.

### PostgreSQL scenarios

Use the real `validate_session(db, *, token, tenant_id, region)` in fresh sessions after the operations finish. `authenticate_session()`, called by the HTTP dependency, uses the same validator. Worker sessions must own independent connections. Use events and PostgreSQL lock observations to establish ordering. Bound gates, future joins and SQL waits with timeouts. Release gates in `finally` before joining workers and close each session in its worker. Use distinct synthetic old and new passwords and keep token values out of test diagnostics.

| Scenario | Coordination and assertions |
| --- | --- |
| `test_reset_before_login_issuance_rejects_stale_password` | Wrap the real `auth.verify_password` for the overlapping login and pause after it returns true for the old hash. Commit reset through a separate session, then release login. If login returns a token, run the real validator on it in a fresh session. The baseline should accept it and fail the test. The fix must raise `InvalidCredentialsError`, end the login transaction before session teardown, and issue no token. Check that the preexisting token is rejected, a subsequent old-password login fails and a new-password login yields a valid token in the right scope. Validate the new token under a mismatched scope and expect `InvalidAuthSessionError`. |
| `test_login_commits_before_reset_revokes_issued_session` | Pause login before commit/flush with a session-local SQLAlchemy `before_commit` callback. Start reset on another connection and use a third connection to verify that the login backend appears in `pg_blocking_pids(reset_pid)`. Release login, collect both outcomes and verify that the session login returned is rejected after reset commits. Use a monotonic deadline for observing the block. [PostgreSQL lock observation](https://www.postgresql.org/docs/18/functions-info.html) |
| `test_login_rejects_user_inactivated_after_verification` | Pause at the same verification point, commit `UserStatus.INACTIVE` through another session, then resume login. Assert the existing invalid-credentials error, no result and no active login transaction. |
| `test_login_commit_failure_rolls_back_issuance` | Seed a valid session and return its existing unique token hash from the failing invocation's token generator. Expect the original PostgreSQL-backed `IntegrityError` and no active transaction while the failed session is still open. Reacquire the scoped user row independently with `FOR UPDATE NOWAIT`. Check unchanged login metadata, continued acceptance of the original token and successful retry with fresh token generation. |

### Proposed commands and expected results

Run from the dedicated worktree root. Start the worktree test server with `python scripts/repo.py test-db up` and clean up that server with `python scripts/repo.py test-db stop` after verification.

| Check | Command | Expected result |
| --- | --- | --- |
| Before and after the fix | `npm run test:api:postgres -- --workers 1 --pytest-args apps/api/tests/test_password_reset_persistence_postgres.py::test_reset_before_login_issuance_rejects_stale_password -q` | Before, the validator accepts the late old-password token and the regression fails at that assertion. After, it passes with explicit stale-login refusal. |
| PostgreSQL identity and reset | `npm run test:api:postgres -- --workers 1 --pytest-args apps/api/tests/test_password_reset_persistence_postgres.py apps/api/tests/test_identity_legal_persistence_postgres.py apps/api/tests/test_kernel_session_delegation_postgres.py::test_concurrent_distinct_password_reset_tokens_have_one_winner apps/api/tests/test_kernel_session_delegation_postgres.py::test_password_reset_rechecks_token_expiry_after_user_lock_wait -q` | Both orderings, refusal, rollback, scoped state and existing concurrent-reset and token-expiry checks pass. |
| HTTP contract | `npm run test:api:fast -- --pytest-args apps/api/tests/test_api_identity_session.py apps/api/tests/test_api_password_reset.py -q` | Login, session, scope, reset, and reset-token reuse checks pass. |
| Repository verification | `npm run check:fast` or `npm run check` with the dedicated PostgreSQL server | Run the full check when supported and reuse its fast results. If a local prerequisite blocks it, record the missing coverage and run the supported checks. The historical Windows `os.geteuid` failure is separate baseline context. Record its disposition only if observed on this run. |

Read the runner's evidence from the D: worktree's `.harness/api-tests/`. Review the diff for scope, generated files and sensitive data. Keep the before/after evidence and diary references in the final handoff.
