"""Capture committed state after source-point retention and before canonical apply."""

from collections.abc import Callable
from functools import wraps
from typing import Any

import pytest

from app.composition import reconciliation
from app.domains.billing.reconciliation_contracts import ReconciliationResult


def capture_before_apply[T](monkeypatch: pytest.MonkeyPatch, snapshot: Callable[[], T]) -> list[T]:
    apply = reconciliation.apply_reconciliation
    checkpoints: list[T] = []

    @wraps(apply)
    def capture(*args: Any, **kwargs: Any) -> ReconciliationResult:
        checkpoints.append(snapshot())
        return apply(*args, **kwargs)

    monkeypatch.setattr(reconciliation, "apply_reconciliation", capture)
    return checkpoints
