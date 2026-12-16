"""Prepare accepted purchases and historical bindings with synthetic billing data."""

from __future__ import annotations

import copy
import hashlib
import time
from dataclasses import replace
from datetime import date, timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.composition.purchase_observation import prepared_subscription_observation as _observation
from app.composition.purchases import confirm_purchase, review_purchase
from app.composition.sources import SourceResources
from app.core.time import utc_now
from app.domains.catalog.link_publication import publish_product_link
from app.domains.catalog.product_link import current_offer_fingerprint
from app.domains.purchases import financial, service
from app.domains.purchases.contracts import LegalSelection, Purchase, PurchaseMeaning
from app.integrations.lbx.financial import NewAgreement, NewSubscription, Subscription
from app.models import (
    AuthSession,
    CommercialMappingRevision,
    CommercialProductHead,
    ExternalCreateOperationKind as Kind,
    User,
)
from apps.api.tests.factories.original_operation import original_proof
from apps.api.tests.support.any709_step1 import link_document, link_selection, step1_settings
from apps.api.tests.support.any709_step3 import PurchaseTransport

TOKEN = "isolated-portal-token"


def seed(factory: sessionmaker[Session], *, verified: bool = True) -> None:
    config = step1_settings()
    with factory() as db:
        user = User(
            id=uuid4(),
            tenant_id=config.instance_tenant_id,
            region=config.instance_region,
            email="synthetic@example.com",
            email_normalized="synthetic@example.com",
            email_verified_at=utc_now() if verified else None,
            first_name="Synthetic",
        )
        db.add(user)
        db.flush()
        db.add(
            AuthSession(
                user_id=user.id,
                tenant_id=user.tenant_id,
                region=user.region,
                token_hash=hashlib.sha256(TOKEN.encode()).hexdigest(),
                expires_at=utc_now() + timedelta(days=1),
            )
        )
        db.commit()


def setup_purchase(factory: sessionmaker[Session]) -> PurchaseTransport:
    seed(factory)
    config = step1_settings()
    publish_product_link(
        factory,
        evaluation=link_document(),
        expected_previous_revision=0,
        deadline=time.monotonic() + 5,
        lock_timeout_seconds=1,
        provider_origin=config.lbx_provider_origin,
    )
    transport = PurchaseTransport()
    transport.pool = factory.kw["bind"].pool
    return transport


async def accept(sources: SourceResources, factory: sessionmaker[Session], *, key: str = "one-request") -> Purchase:
    config = step1_settings()
    link, offer, documents, _terms = await review_purchase(
        sources, config, factory=factory, token=TOKEN, product_id="proposal_ai"
    )
    meaning = PurchaseMeaning(
        product_id="proposal_ai",
        revision_id=link.mapping_revision_id,
        expected_fingerprint=offer.fingerprint,
        documents=tuple(
            LegalSelection(document_version_id=doc.document_version_id, acceptance_text_hash=doc.acceptance_text_hash)
            for doc in documents
        ),
    )
    return await confirm_purchase(sources, config, factory=factory, token=TOKEN, key=key, meaning=meaning)


def historical_link(
    factory: sessionmaker[Session],
    template: Purchase,
    transport: PurchaseTransport,
    product: str,
    number: int,
    *,
    uncertain_agreement: bool = False,
    uncertain_subscription: bool = False,
    tariff_id: int = 701,
) -> Purchase:
    """Construct accepted historical fixtures via real local acceptance/bind paths.

    Historical eligibility does not consult today's Kernel enablement. Retarget
    the current offer owner when reusing its tariff, preserving historical pins
    for enabled and disabled products. No external CREATE runs.
    """
    config = step1_settings()
    if tariff_id == template.accepted.selection.tariff_id:
        with factory() as db:
            owner, revision = db.execute(
                select(CommercialProductHead.product_id, CommercialProductHead.revision_number)
                .join(
                    CommercialMappingRevision,
                    CommercialMappingRevision.mapping_revision_id == CommercialProductHead.mapping_revision_id,
                )
                .where(
                    CommercialProductHead.external_billing_account_id == template.account_id,
                    CommercialMappingRevision.billing_offer_id == template.accepted.selection.billing_offer_id,
                )
            ).one()
        publish_product_link(
            factory,
            evaluation=link_document(selection=link_selection(product_id=owner, tariff_id=701 + number)),
            expected_previous_revision=revision,
            deadline=time.monotonic() + 5,
            lock_timeout_seconds=1,
            provider_origin=config.lbx_provider_origin,
        )
    selection = link_selection(product_id=product, tariff_id=tariff_id)
    linked = publish_product_link(
        factory,
        evaluation=link_document(selection=selection),
        expected_previous_revision=0,
        deadline=time.monotonic() + 5,
        lock_timeout_seconds=1,
        provider_origin=config.lbx_provider_origin,
    )
    linked = linked.stored
    offer = template.accepted.offer
    if tariff_id != offer.tariff_id:
        offer = replace(offer, tariff_id=tariff_id)
        offer = replace(offer, fingerprint=current_offer_fingerprint(template.account_id, selection, offer))
    meaning = template.accepted.meaning.model_copy(
        update={
            "product_id": product,
            "revision_id": linked.mapping_revision_id,
            "expected_fingerprint": offer.fingerprint,
        }
    )
    purchase = service.pin_purchase(
        factory, config, TOKEN, product, meaning, linked, offer, template.accepted.documents
    )
    agreement_id, subscription_id = 456 + number, 567 + number
    for kind, provider_id in ((Kind.AGREEMENT, agreement_id), (Kind.SUBSCRIPTION, subscription_id)):
        op = next(op for op in purchase.operations if op.kind == kind)
        request = (
            NewAgreement(
                user_id=345, organization_id=21, agreement_number=op.key, create_date=date(2026, 10, 28)
            ).request_document()
            if kind == Kind.AGREEMENT
            else NewSubscription(
                agreement_id=agreement_id,
                tariff_id=tariff_id,
                period_id=901,
                tariff_service_id=1001,
                quantity=1,
                outer_id=op.key,
            ).request_document()
        )
        claimed = financial.claim_financial(factory, purchase, op, request, configuration=config, token=TOKEN)
        if kind == Kind.AGREEMENT:
            if uncertain_agreement:
                return service.read_purchase(factory, purchase.user_id, purchase.id)
            agreement = copy.deepcopy(transport.agreements[0])
            agreement.update(agreement_id=agreement_id, agreement_number=op.key, create_date=request["create_date"])
            transport.agreements.append(agreement)
            financial.bind_financial(
                factory, purchase, claimed, provider_id, proof=original_proof(factory, purchase, claimed, transport)
            )
        else:
            sub = copy.deepcopy(transport.subscriptions[0])
            sub.update(subscription_id=subscription_id, agreement_id=agreement_id, tariff_id=tariff_id, outer_id=op.key)
            transport.subscriptions.append(sub)
            observation = _observation(Subscription.model_validate(sub), purchase)
            if not uncertain_subscription:
                financial.bind_financial(
                    factory,
                    purchase,
                    claimed,
                    provider_id,
                    proof=original_proof(
                        factory, service.read_purchase(factory, purchase.user_id, purchase.id), claimed, transport
                    ),
                    observation=observation,
                )
        purchase = service.read_purchase(factory, purchase.user_id, purchase.id)
    return purchase
