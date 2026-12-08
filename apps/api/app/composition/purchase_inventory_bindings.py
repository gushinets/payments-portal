"""Keep canonical subscription conclusions current throughout one inventory scan."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from app.core.errors import AppError
from app.core.settings import Settings
from app.domains.billing.discovery import DiscoveredCandidate, bound_inventory_proven, canonical_candidate
from app.domains.billing.paid_policy import MeteringPolicy
from app.domains.billing.reconciliation import apply_reconciliation
from app.domains.billing.reconciliation_contracts import (
    CommercialProof,
    IdentityProof,
    ReconciliationResult,
    ReconciliationSubject,
    SubscriptionProof,
)
from app.domains.billing.work_contracts import WorkClaim
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases.contracts import Purchase
from app.integrations.lbx.financial import Subscription
from app.integrations.lbx.financial_points import subscription_identity

type BoundPointReconciler = Callable[[Subscription, datetime, datetime], Awaitable[ReconciliationResult | None]]


@dataclass
class InventoryBindings:
    bindings: dict[str, Purchase]
    versions: dict[UUID, Purchase]
    candidates: dict[str, dict[str, DiscoveredCandidate]] = field(default_factory=dict)
    sources: dict[str, ReconciliationResult] = field(default_factory=dict)
    conflicting: set[str] = field(default_factory=set)
    unproven: set[str] = field(default_factory=set)

    def record(
        self,
        provider_id: str,
        purchase: Purchase,
        proof: SubscriptionProof | None,
        result: ReconciliationResult | None = None,
    ) -> None:
        if result is not None:
            self.versions[purchase.id] = result.purchase
            self.sources[provider_id] = result
        product = purchase.accepted.selection.product_id
        self.candidates.setdefault(product, {})[provider_id] = canonical_candidate(provider_id, purchase, proof, result)
        if (
            proof is not None
            and proof.identity == IdentityProof.CONFLICT
            and "subscription_identity_conflict" in proof.reasons
        ):
            self.conflicting.add(provider_id)
        if bound_inventory_proven(proof):
            self.unproven.discard(provider_id)
        else:
            self.unproven.add(provider_id)

    async def reconcile_deferred(
        self,
        point: Subscription,
        started: datetime,
        finished: datetime,
        *,
        factory: SessionFactory,
        configuration: Settings,
        reuse_id: UUID | None,
        reconcile_reused_point: BoundPointReconciler | None,
        delegate: Callable[..., Awaitable[Any]],
        work_claim: WorkClaim | None,
    ) -> None:
        provider_id = str(point.subscription_id)
        purchase = self.versions[self.bindings[provider_id].id]
        try:
            if purchase.id == reuse_id and reconcile_reused_point is not None:
                result = await reconcile_reused_point(point, started, finished)
            elif (previous := self.sources.get(provider_id)) is not None:
                result = await reconcile_bound_point_conflict(
                    factory,
                    configuration,
                    previous.subject,
                    point,
                    started,
                    finished,
                    delegate=delegate,
                    work_claim=work_claim,
                    after=previous,
                )
            else:
                return  # The ordinary inventory read already left this binding unproven.
        except AppError:
            # A concurrent writer may have superseded the canonical fence. The
            # historical pair can still be checked under its own ownership.
            self.sources.pop(provider_id, None)
            self.record(provider_id, purchase, None)
        else:
            if result is not None:
                self.record(provider_id, result.purchase, result.proof, result)


async def reconcile_bound_point_conflict(
    factory: SessionFactory,
    configuration: Settings,
    subject: ReconciliationSubject,
    point: Subscription,
    started: datetime,
    finished: datetime,
    *,
    delegate: Callable[..., Awaitable[Any]],
    work_claim: WorkClaim | None,
    after: ReconciliationResult | None = None,
) -> ReconciliationResult | None:
    """Use only the definitive relationship mismatch from the exact point GET."""
    if str(point.subscription_id) != subject.provider_subscription_id:
        return None
    identity, reasons = subscription_identity(subject, None, None, point)
    if identity != IdentityProof.CONFLICT:
        return None
    proof = SubscriptionProof(
        started,
        finished,
        identity,
        CommercialProof.INCOMPLETE,
        None,
        None,
        {},
        False,
        False,
        reasons,
        ("subscription",),
    )
    return await delegate(
        apply_reconciliation,
        factory,
        subject,
        proof,
        work_claim=work_claim,
        clock_skew_seconds=configuration.paid_access_clock_skew_seconds,
        metering_policy=MeteringPolicy.for_environment(configuration.app_env),
        after=after,
    )
