import hashlib

import pytest

from app.domains.identity.services import password_reset


def test_reset_lookup_uses_full_random_token(monkeypatch: pytest.MonkeyPatch) -> None:
    fixture = "Ab-_0123" * 8
    sizes: list[int] = []

    def synthetic_token(nbytes: int) -> str:
        sizes.append(nbytes)
        return fixture

    monkeypatch.setattr(password_reset.secrets, "token_urlsafe", synthetic_token)

    token, lookup_hash, _ = password_reset.make_password_reset_token()

    assert sizes == [48]
    assert token == fixture
    assert lookup_hash == hashlib.sha256(fixture.encode("utf-8")).hexdigest()
