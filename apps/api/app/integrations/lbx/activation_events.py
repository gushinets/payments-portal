"""Decode the LBX 043 event into its whitelisted activation correlation."""

from dataclasses import dataclass

from pydantic import BaseModel, Field

from app.domains.billing.first_activation_contracts import ActivationPair

_ACTIVATION_EVENT = "create_subscription"


class _Event(BaseModel):
    event: str = Field(strict=True, min_length=1, max_length=128)
    parameters: dict[str, object] | None = None


@dataclass(frozen=True)
class DecodedActivationEvent:
    pair: ActivationPair
    source_event: str


def decode_activation_event(body: bytearray) -> DecodedActivationEvent | None:
    event = _Event.model_validate_json(body)
    if event.event != _ACTIVATION_EVENT:
        return None
    return DecodedActivationEvent(ActivationPair.model_validate(event.parameters), event.event)
