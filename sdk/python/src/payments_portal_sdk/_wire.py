import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

CODE = re.compile(r"[A-Za-z0-9_-]{43}")
VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")
TOKEN = re.compile(r"(?=.{43,512}\Z)[A-Za-z0-9._~+/-]+=*")
UUID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
UTC_INSTANT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)")
OWNER_FIELDS = {"schema_version", "consumer_id", "tenant_id", "region", "user_id", "consumer_policy_revision"}


@dataclass(frozen=True)
class AuthorizationAttempt:
    state: str
    code_verifier: str = field(repr=False)
    code_challenge: str
    authorize_url: str


@dataclass(frozen=True)
class PortalCredential:
    value: str = field(repr=False)


@dataclass(frozen=True)
class VerifiedOwner:
    consumer_id: str
    tenant_id: str
    region: str
    user_id: UUID
    consumer_policy_revision: int
    valid_until: datetime


@dataclass(frozen=True)
class DelegatedGrant:
    credential: PortalCredential
    owner: VerifiedOwner


class PortalError(Exception):
    pass


class PortalUnavailable(PortalError):
    pass


class PortalCodeInvalid(PortalError):
    pass


class PortalSessionExpired(PortalError):
    pass


class PortalSessionRevoked(PortalError):
    pass


def matches(pattern: re.Pattern[str], value: object) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _reject_constant(_value: str) -> None:
    raise ValueError("invalid JSON constant")


def parse_object(raw: bytearray) -> dict[str, object]:
    payload = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
    if not isinstance(payload, dict):
        raise ValueError("expected JSON object")
    return payload


def parse_owner(payload: dict[str, object], scope: dict[str, str], *, exchange: bool) -> VerifiedOwner:
    deadline = "expires_at" if exchange else "valid_until"
    fields = OWNER_FIELDS | {deadline}
    if exchange:
        fields |= {"access_token", "token_type"}
    if payload.keys() != fields:
        raise ValueError("unexpected identity fields")
    version = payload["schema_version"]
    revision = payload["consumer_policy_revision"]
    user = payload["user_id"]
    instant = payload[deadline]
    if (
        type(version) is not int
        or version != 2
        or type(revision) is not int
        or not 1 <= revision <= 2**53 - 1
        or any(payload[key] != value for key, value in scope.items())
        or not isinstance(user, str)
        or not matches(UUID_PATTERN, user)
        or not isinstance(instant, str)
        or not matches(UTC_INSTANT, instant)
    ):
        raise ValueError("invalid identity")
    return VerifiedOwner(
        scope["consumer_id"],
        scope["tenant_id"],
        scope["region"],
        UUID(user),
        revision,
        datetime.fromisoformat(instant),
    )
