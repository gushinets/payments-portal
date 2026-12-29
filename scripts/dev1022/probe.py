"""Run via stdin in the isolated Portal API container only."""

import base64
import hashlib
import json
import os
import secrets
import time
from typing import Any

import httpx
import psycopg


def run() -> None:
    if (
        os.environ.get("POSTGRES_HOST") != "portal-db"
        or os.environ.get("APP_ENV") != "development"
    ):
        raise RuntimeError("Unexpected environment")
    registry = {
        row["consumer_id"]: row for row in json.loads(os.environ["BACKEND_CONSUMERS"])
    }
    fit = registry["fitcheck"]
    login = fit["backend_to_portal_current_secret"]
    control = registry["platform-kernel"]["backend_to_portal_current_secret"]
    verifier = secrets.token_urlsafe(32)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    email = secrets.token_hex(12) + "@example.com"

    def post(
        path: str, data: dict[str, Any], key: str = "", expected: int = 200
    ) -> dict[str, Any]:
        headers = {"Authorization": "Bearer " + key} if key else {}
        response = httpx.post(
            "http://127.0.0.1:8000" + path, json=data, headers=headers, trust_env=False
        )
        if response.status_code != expected:
            raise RuntimeError(
                f"{path} expected {expected}, received {response.status_code}"
            )
        return response.json()

    parent = post(
        "/api/auth/register",
        {
            "tenant_id": "anytoolai",
            "region": "ru",
            "email": email,
            "password": secrets.token_hex(16) + "Aa1!",
            "personal_consent": True,
            "offer_consent": True,
        },
    )["token"]
    with psycopg.connect(
        host="portal-db",
        dbname="portal",
        user="portal",
        password=os.environ["POSTGRES_PASSWORD"],
    ) as db:
        owner = db.execute(
            "UPDATE users SET email_verified_at=now() WHERE email_normalized=%s RETURNING id",
            (email,),
        ).fetchone()[0]

    def issue(consumer: str) -> str:
        return post(
            "/api/backend-session-codes",
            {
                "consumer_id": consumer,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
            parent,
        )["code"]

    def exchange(
        code: str, key: str, status: int, proof: str = verifier
    ) -> dict[str, Any]:
        result = post(
            "/internal/v1/backend-sessions/exchange",
            {"code": code, "code_verifier": proof},
            key,
            status,
        )
        if status == 401 and result != {
            "detail": {"code": "backend_session_code_invalid"}
        }:
            raise RuntimeError("Unexpected refusal")
        return result

    expired = issue("fitcheck")
    exchange(issue("platform-kernel"), control, 200)
    code = issue("fitcheck")
    refused = post(
        "/internal/v1/backend-sessions/exchange",
        {"code": code, "code_verifier": verifier},
        fit["portal_to_backend_current_secret"],
        401,
    )
    if refused != {"detail": {"code": "service_unauthorized"}}:
        raise RuntimeError("Incorrect reverse key refusal")
    exchange(code, control, 401)
    exchange(code, login, 401, secrets.token_urlsafe(32))
    grant = exchange(code, login, 200)
    introspect = "/internal/v1/backend-sessions/introspect"
    payload = {"access_token": grant["access_token"]}
    identity = post(introspect, payload, login)
    for result in (grant, identity):
        if [
            result[k]
            for k in ("schema_version", "consumer_id", "tenant_id", "region", "user_id")
        ] != [2, "fitcheck", "anytoolai", "ru", str(owner)]:
            raise RuntimeError("Incorrect identity")
    post(introspect, payload, control, 401)
    exchange(code, login, 401)
    print(
        "Passed control, consumer isolation, verifier, V2 identity and replay",
        flush=True,
    )
    time.sleep(61)
    exchange(expired, login, 401)
    print("Passed natural code expiry")


if __name__ == "__main__":
    try:
        run()
    except RuntimeError as failure:
        raise SystemExit(str(failure)) from None
    except Exception as failure:
        raise SystemExit(type(failure).__name__) from None
