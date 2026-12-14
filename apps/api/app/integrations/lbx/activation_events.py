"""Decode the LBX 043 event into its whitelisted activation correlation."""

from pydantic import BaseModel, Field

from app.domains.billing.first_activation_contracts import ACTIVATION_EVENT, ActivationPair


class _Event(BaseModel):
    event: str = Field(strict=True, min_length=1, max_length=128)
    parameters: dict[str, object] | None = None


def decode_activation_event(body: bytearray) -> ActivationPair | None:
    event = _Event.model_validate_json(body)
    return ActivationPair.model_validate(event.parameters) if event.event == ACTIVATION_EVENT else None
