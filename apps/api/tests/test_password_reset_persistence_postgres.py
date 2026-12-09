from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from queue import Queue
from threading import Event
from time import monotonic

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.domains.identity.errors import InvalidAuthSessionError, InvalidCredentialsError
from app.domains.identity.passwords import hash_password
from app.domains.identity.services import auth, password_reset
from app.infrastructure.persistence.password_reset import increment_password_reset_rate_limit
from app.models import MagicLinkPurpose, MagicLinkToken, User, UserStatus

pytestmark = pytest.mark.postgres
OLD = "Original-password-123!"
NEW = "Replacement-password-456!"


def test_password_reset_rate_limit_upsert_returns_persisted_attempt_count(db_session: Session) -> None:
    key = "account:anytoolai:ru:persistence@example.com"
    first_attempt_at = datetime(2026, 9, 13, 9, 0, tzinfo=UTC)
    first_window_expires_at = first_attempt_at + timedelta(minutes=15)

    assert (
        increment_password_reset_rate_limit(
            db_session,
            key=key,
            now=first_attempt_at,
            expires_at=first_window_expires_at,
        )
        == 1
    )
    assert (
        increment_password_reset_rate_limit(
            db_session,
            key=key,
            now=first_attempt_at + timedelta(minutes=1),
            expires_at=first_window_expires_at + timedelta(minutes=1),
        )
        == 2
    )

    next_window_at = first_window_expires_at + timedelta(seconds=1)
    assert (
        increment_password_reset_rate_limit(
            db_session,
            key=key,
            now=next_window_at,
            expires_at=next_window_at + timedelta(minutes=15),
        )
        == 1
    )


def _login(db: Session, password: str) -> auth.AuthenticationResult:
    return auth.login_user(
        db,
        tenant_id="anytoolai",
        region="ru",
        email="race@example.com",
        password=password,
        client_ip=None,
        user_agent=None,
    )


def _seed(db: Session) -> tuple[User, str]:
    user = User(
        tenant_id="anytoolai",
        region="ru",
        email="race@example.com",
        email_normalized="race@example.com",
        password_hash=hash_password(OLD),
        status=UserStatus.ACTIVE,
    )
    db.add(user)
    db.flush()
    token, token_hash, expires_at = password_reset.make_password_reset_token()
    db.add(
        MagicLinkToken(
            tenant_id=user.tenant_id,
            region=user.region,
            user_id=user.id,
            email_normalized=user.email_normalized,
            token_hash=token_hash,
            purpose=MagicLinkPurpose.PASSWORD_RESET,
            expires_at=expires_at,
        )
    )
    db.commit()
    return user, token


def _reset(db: Session, token: str) -> None:
    db.execute(text("SET LOCAL statement_timeout = '15s'"))
    password_reset.confirm_password_reset(
        db,
        token=token,
        password=NEW,
        tenant_id="anytoolai",
        region="ru",
    )


def _pause_verified_login(
    monkeypatch: pytest.MonkeyPatch,
    verified: Event,
    resume: Event,
) -> None:
    verify = auth.verify_password

    def pause(password: str, stored_hash: str) -> bool:
        valid = verify(password, stored_hash)
        if valid and password == OLD:
            verified.set()
            assert resume.wait(20)
        return valid

    monkeypatch.setattr(auth, "verify_password", pause)


def _overlapping_login(factory: sessionmaker[Session]) -> auth.AuthenticationResult | None:
    with factory() as db:
        try:
            return _login(db, OLD)
        except InvalidCredentialsError:
            assert not db.in_transaction()
            return None


def _validate(db: Session, token: str, region: str = "ru") -> None:
    auth.validate_session(db, token=token, tenant_id="anytoolai", region=region)


def test_reset_before_login_issuance_rejects_stale_password(
    db_session: Session,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, reset_token = _seed(db_session)
    existing = _login(db_session, OLD)
    verified, resume = Event(), Event()
    _pause_verified_login(monkeypatch, verified, resume)
    factory = postgres_session_factory
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(_overlapping_login, factory)
        try:
            assert verified.wait(10)
            with factory() as reset_db:
                _reset(reset_db, reset_token)
        finally:
            resume.set()
        late = future.result(timeout=20)

    with factory() as db:
        with pytest.raises(InvalidAuthSessionError):
            _validate(db, existing.token)
        if late is not None:
            with pytest.raises(InvalidAuthSessionError):
                _validate(db, late.token)
            pytest.fail("Overlapping login returned a session")
        with pytest.raises(InvalidCredentialsError):
            _login(db, OLD)
        current = _login(db, NEW)

    with factory() as db:
        _validate(db, current.token)
        with pytest.raises(InvalidAuthSessionError):
            _validate(db, current.token, region="eu")


def test_login_commits_before_reset_revokes_issued_session(
    db_session: Session,
    postgres_session_factory: sessionmaker[Session],
) -> None:
    _, reset_token = _seed(db_session)
    factory = postgres_session_factory
    before_commit, resume = Event(), Event()
    reset_pid: Queue[int] = Queue()
    login_pid: Queue[int] = Queue()

    def pause_commit(_: Session) -> None:
        before_commit.set()
        assert resume.wait(20)

    def login() -> auth.AuthenticationResult:
        with factory() as db:
            db.execute(text("SET LOCAL statement_timeout = '15s'"))
            pid = db.execute(text("SELECT pg_backend_pid()")).scalar_one()
            login_pid.put(pid)
            event.listen(db, "before_commit", pause_commit, once=True)
            return _login(db, OLD)

    def reset() -> None:
        with factory() as db:
            reset_pid.put(db.execute(text("SELECT pg_backend_pid()")).scalar_one())
            _reset(db, reset_token)

    with ThreadPoolExecutor(max_workers=2) as pool:
        login_future = pool.submit(login)
        try:
            assert before_commit.wait(10)
            issuer_pid = login_pid.get(timeout=5)
            reset_future = pool.submit(reset)
            waiter_pid = reset_pid.get(timeout=5)
            deadline = monotonic() + 8
            with factory() as observer:
                observer.execute(text("SET LOCAL statement_timeout = '2s'"))
                while not observer.execute(
                    text("SELECT :issuer = ANY(pg_blocking_pids(:waiter))"),
                    {"issuer": issuer_pid, "waiter": waiter_pid},
                ).scalar_one():
                    assert monotonic() < deadline, "Reset did not block on login"
                    assert not reset_future.done()
                    resume.wait(0.02)
        finally:
            resume.set()
        issued = login_future.result(timeout=20)
        reset_future.result(timeout=20)

    with factory() as db, pytest.raises(InvalidAuthSessionError):
        _validate(db, issued.token)


def test_login_rejects_user_inactivated_after_verification(
    db_session: Session,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _ = _seed(db_session)
    user_id = user.id
    verified, resume = Event(), Event()
    _pause_verified_login(monkeypatch, verified, resume)
    factory = postgres_session_factory
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(_overlapping_login, factory)
        try:
            assert verified.wait(10)
            with factory() as db:
                db.execute(text("SET LOCAL statement_timeout = '10s'"))
                current = db.get(User, user_id)
                assert current is not None
                current.status = UserStatus.INACTIVE
                db.commit()
        finally:
            resume.set()
        assert future.result(timeout=20) is None


def test_login_commit_failure_rolls_back_issuance(
    db_session: Session,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, _ = _seed(db_session)
    existing = _login(db_session, OLD)
    user_id, last_login = user.id, user.last_login_at
    _, session = auth.validate_session(
        db_session,
        token=existing.token,
        tenant_id="anytoolai",
        region="ru",
    )
    duplicate = (existing.token, session.token_hash, session.expires_at)
    db_session.rollback()
    factory = postgres_session_factory
    with factory() as failed:
        with monkeypatch.context() as patch:
            patch.setattr(auth, "make_session_token", lambda: duplicate)
            with pytest.raises(IntegrityError):
                _login(failed, OLD)
        assert not failed.in_transaction()
        with factory() as observer:
            locked = (
                observer.query(User)
                .filter_by(
                    id=user_id,
                    tenant_id="anytoolai",
                    region="ru",
                )
                .with_for_update(nowait=True)
                .one()
            )
            assert locked.last_login_at == last_login
            _validate(observer, existing.token)
        retry = _login(failed, OLD)

    with factory() as observer:
        _validate(observer, retry.token)
