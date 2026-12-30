from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.core.time import utc_now
from app.domains.identity.errors import (
    EmailAlreadyRegisteredError,
    InvalidAuthSessionError,
    InvalidCredentialsError,
    MissingOfferConsentError,
    MissingPersonalConsentError,
    PasswordPolicyError,
)
from app.domains.identity.names import normalize_name
from app.domains.identity.passwords import hash_password, password_meets_policy, verify_password
from app.domains.identity.services.email_verification import (
    EmailVerificationDelivery,
    create_email_verification,
)
from app.domains.legal.service import (
    create_registration_legal_evidence,
    get_registration_required_documents,
)
from app.generated.locales import RouteLocale
from app.infrastructure.persistence.identity import is_scoped_email_unique_conflict
from app.infrastructure.queries.identity import (
    get_active_user_by_normalized_email,
    get_active_user_for_auth_session,
    get_auth_session_by_token_hash,
    get_user_by_normalized_email,
    lock_active_user_by_id_and_scope,
)
from app.models import AuthSession, User, UserStatus


SESSION_TTL_DAYS = 30


@dataclass(frozen=True)
class AuthenticationResult:
    token: str
    user_id: uuid.UUID
    tenant_id: str
    region: str
    email: str
    email_verified: bool
    first_name: str | None = None
    surname: str | None = None
    patronymic: str | None = None


@dataclass(frozen=True)
class RegistrationResult:
    authentication: AuthenticationResult
    verification_delivery: EmailVerificationDelivery


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def normalize_tenant_id(value: str) -> str:
    return value.strip().lower()


def normalize_region(value: str) -> str:
    return value.strip().lower()


def normalize_email(value: str) -> str:
    return value.strip().lower()


def make_session_token() -> tuple[str, str, datetime]:
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    expires_at = utc_now() + timedelta(days=SESSION_TTL_DAYS)
    return token, token_hash, expires_at


def _authentication_result(*, user: User, token: str) -> AuthenticationResult:
    return AuthenticationResult(
        token=token,
        user_id=user.id,
        tenant_id=user.tenant_id,
        region=user.region,
        email=user.email,
        email_verified=user.email_verified_at is not None,
        first_name=user.first_name,
        surname=user.surname,
        patronymic=user.patronymic,
    )


def validate_session(
    db: Session,
    *,
    token: str,
    tenant_id: str,
    region: str,
) -> tuple[User, AuthSession]:
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    auth_session = get_auth_session_by_token_hash(db, token_hash)
    if (
        auth_session is None
        or auth_session.tenant_id != tenant_id
        or auth_session.region != region
        or auth_session.revoked_at is not None
        or as_utc(auth_session.expires_at) <= utc_now()
    ):
        raise InvalidAuthSessionError()

    user = get_active_user_for_auth_session(db, auth_session)
    if user is None:
        raise InvalidAuthSessionError()

    return user, auth_session


def authenticate_session(
    db: Session,
    *,
    token: str,
    tenant_id: str,
    region: str,
) -> tuple[User, AuthSession]:
    user, auth_session = validate_session(db, token=token, tenant_id=tenant_id, region=region)
    auth_session.last_seen_at = utc_now()
    db.add(auth_session)
    db.commit()
    db.refresh(auth_session)
    return user, auth_session


def register_user(
    db: Session,
    *,
    tenant_id: str,
    region: str,
    email: str,
    password: str,
    personal_consent: bool,
    offer_consent: bool,
    client_ip: str | None,
    user_agent: str | None,
    route_locale: RouteLocale,
    checkout_product_id: str | None = None,
    first_name: str | None = None,
    surname: str | None = None,
    patronymic: str | None = None,
) -> RegistrationResult:
    if not personal_consent:
        raise MissingPersonalConsentError()
    if not offer_consent:
        raise MissingOfferConsentError()
    if not password_meets_policy(password):
        raise PasswordPolicyError()

    normalized_tenant_id = normalize_tenant_id(tenant_id)
    normalized_region = normalize_region(region)
    normalized_email = normalize_email(email)
    existing = get_user_by_normalized_email(
        db,
        tenant_id=normalized_tenant_id,
        region=normalized_region,
        email_normalized=normalized_email,
    )
    if existing is not None:
        raise EmailAlreadyRegisteredError()

    try:
        accepted_at = utc_now()
        registration_documents = get_registration_required_documents(
            db,
            tenant_id=normalized_tenant_id,
            region=normalized_region,
            now=accepted_at,
        )
        user = User(
            tenant_id=normalized_tenant_id,
            region=normalized_region,
            email=email,
            email_normalized=normalized_email,
            first_name=normalize_name(first_name),
            surname=normalize_name(surname),
            patronymic=normalize_name(patronymic),
            password_hash=hash_password(password),
            email_verified_at=None,
            status=UserStatus.ACTIVE,
            last_login_at=accepted_at,
        )
        db.add(user)
        db.flush()

        create_registration_legal_evidence(
            db,
            user=user,
            documents=registration_documents,
            accepted_at=accepted_at,
            ip=client_ip,
            user_agent=user_agent,
        )

        token, token_hash, expires_at = make_session_token()
        auth_session = AuthSession(
            tenant_id=user.tenant_id,
            region=user.region,
            user_id=user.id,
            token_hash=token_hash,
            expires_at=expires_at,
            ip=client_ip,
            user_agent=user_agent,
        )
        db.add(auth_session)
        verification_delivery = create_email_verification(
            db,
            user=user,
            route_locale=route_locale,
            checkout_product_id=checkout_product_id,
            client_ip=client_ip,
            user_agent=user_agent,
        )
        result = RegistrationResult(
            authentication=_authentication_result(user=user, token=token),
            verification_delivery=verification_delivery,
        )
        db.commit()
        return result
    except Exception as exc:
        db.rollback()
        if not is_scoped_email_unique_conflict(exc):
            raise
        winner = get_user_by_normalized_email(
            db,
            tenant_id=normalized_tenant_id,
            region=normalized_region,
            email_normalized=normalized_email,
        )
        if winner is None:
            raise
        raise EmailAlreadyRegisteredError() from exc


def login_user(
    db: Session,
    *,
    tenant_id: str,
    region: str,
    email: str,
    password: str,
    client_ip: str | None,
    user_agent: str | None,
) -> AuthenticationResult:
    user = get_active_user_by_normalized_email(
        db,
        tenant_id=normalize_tenant_id(tenant_id),
        region=normalize_region(region),
        email_normalized=normalize_email(email),
    )
    if user is None:
        raise InvalidCredentialsError()
    verified_hash = user.password_hash
    if verified_hash is None or not verify_password(password, verified_hash):
        raise InvalidCredentialsError()

    try:
        # Reset takes the same lock before changing the hash and revoking sessions.
        user = lock_active_user_by_id_and_scope(
            db,
            user_id=user.id,
            tenant_id=user.tenant_id,
            region=user.region,
        )
        if user is None or user.password_hash != verified_hash:
            raise InvalidCredentialsError()

        user.last_login_at = utc_now()
        db.add(user)
        token, token_hash, expires_at = make_session_token()
        auth_session = AuthSession(
            tenant_id=user.tenant_id,
            region=user.region,
            user_id=user.id,
            token_hash=token_hash,
            expires_at=expires_at,
            ip=client_ip,
            user_agent=user_agent,
        )
        db.add(auth_session)
        result = _authentication_result(user=user, token=token)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return result


def logout_session(db: Session, *, auth_session: AuthSession) -> None:
    db.delete(auth_session)
    db.commit()
