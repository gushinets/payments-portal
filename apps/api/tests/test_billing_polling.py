"""Default polling and the deliberately narrow opt-in webhook surface."""

from pathlib import Path

from app.core.settings import Settings
from app.main import create_app
from apps.api.tests.support.settings import api_test_environment

ROOT = Path(__file__).resolve().parents[3]


def test_polling_is_default_with_only_one_opt_in_receiver() -> None:
    schema = create_app().openapi()
    assert [path for path in schema["paths"] if "webhook" in path] == ["/api/billing/lbx/webhook"]
    assert list(schema["paths"]["/api/billing/lbx/webhook"]) == ["post"]
    assert "parameters" not in schema["paths"]["/api/billing/lbx/webhook"]["post"]
    assert Settings.model_fields["lbx_webhook_enabled"].default is False
    assert Settings.model_fields["lbx_webhook_secret"].default.get_secret_value() == ""
    assert not any(
        key.startswith("LBX_WEBHOOK_")
        for key in api_test_environment(environ={"LBX_WEBHOOK_ENABLED": "true", "LBX_WEBHOOK_SECRET": "example"})
    )
    for name in (
        ".env.example",
        ".env.production.example",
        "docker-compose.yml",
        "docker-compose.prod.yml",
        "docker-compose.agent.yml",
        "scripts/repo.py",
    ):
        source = (ROOT / name).read_text()
        assert "LBX_WEBHOOK_ENABLED" in source and "LBX_WEBHOOK_SECRET" in source
    for name in (
        "http/billing_webhook.py",
        "http/body.py",
        "integrations/lbx/webhook.py",
        "domains/billing/webhooks.py",
        "domains/billing/webhook_contracts.py",
        "infrastructure/queries/billing_webhooks.py",
        "infrastructure/persistence/billing_webhooks.py",
    ):
        assert not (ROOT / "apps/api/app" / name).exists()
