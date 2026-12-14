from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote, urlsplit

from dotenv import load_dotenv
from pydantic import Field, SecretStr, StringConstraints, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.core.backend_consumers import BackendConsumer
from app.core.url_validation import (
    validate_production_cors_origin,
    validate_production_public_url,
)

SUPPORTED_INSTANCE_TENANT_ID = "anytoolai"
SUPPORTED_INSTANCE_REGION = "ru"


def require_supported_instance_scope(*, tenant_id: str, region: str) -> None:
    """Reject deployment scopes that do not have a supported bootstrap."""
    if (tenant_id, region) != (SUPPORTED_INSTANCE_TENANT_ID, SUPPORTED_INSTANCE_REGION):
        raise ValueError(
            "unsupported instance scope: the current bootstrap supports only "
            f"{SUPPORTED_INSTANCE_TENANT_ID}/{SUPPORTED_INSTANCE_REGION}"
        )


def _split_csv_value(raw: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in raw.split(",") if part.strip())


class AppEnv(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


@dataclass(frozen=True)
class LbxCurrencyMapping:
    """The supported provider money contract; no exchange or implicit ID meaning."""

    provider_currency_id: int
    iso_currency: Literal["RUB"] = "RUB"
    units: Literal["major"] = "major"
    scale: Literal[2] = 2


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
        hide_input_in_errors=True,
    )

    app_env: AppEnv
    instance_tenant_id: Annotated[
        str,
        StringConstraints(strip_whitespace=True, to_lower=True, min_length=1),
    ]
    instance_region: Annotated[
        str,
        StringConstraints(strip_whitespace=True, to_lower=True, min_length=1),
    ]
    app_public_base_url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    database_url: Annotated[str, StringConstraints(strip_whitespace=True)] = ""
    cors_allow_origins: Annotated[tuple[str, ...], NoDecode]
    postgres_db: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    postgres_user: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    postgres_password: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] | None = Field(
        default=None, validate_default=True
    )
    postgres_host: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    postgres_port: int
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = "support@any-tool-ai.ru"
    smtp_use_tls: bool = True
    sentry_dsn: Annotated[str, StringConstraints(strip_whitespace=True)] = ""
    sentry_release: Annotated[str, StringConstraints(strip_whitespace=True)] = ""
    kernel_base_url: str = ""
    kernel_service_token: SecretStr = SecretStr("")
    backend_consumers: tuple[BackendConsumer, ...] = Field(default=(), max_length=16, repr=False)
    kernel_mock_enabled: bool = False
    purchase_test_terms_enabled: bool = False
    # Deployment supplies its supported clock guarantee; no guessed default.
    paid_access_clock_skew_seconds: int | None = Field(default=None, gt=0, lt=300)
    # Application policy, in seconds/bytes/operations; not a source-provider SLA.
    catalog_source_timeout_seconds: float = Field(default=2.0, ge=0.001, le=120, allow_inf_nan=False)
    catalog_total_timeout_seconds: float = Field(default=3.0, ge=0.001, le=120, allow_inf_nan=False)
    preflight_total_timeout_seconds: float = Field(default=10.0, gt=0, le=120, allow_inf_nan=False)
    preflight_cleanup_timeout_seconds: float = Field(default=0.25, gt=0, le=5, allow_inf_nan=False)
    preflight_max_active: int = Field(default=8, ge=1, le=128)
    preflight_max_waiting: int = Field(default=8, ge=0, le=128)
    kernel_connect_timeout_seconds: float = Field(default=1.0, gt=0, le=30, allow_inf_nan=False)
    kernel_read_timeout_seconds: float = Field(default=2.0, gt=0, le=30, allow_inf_nan=False)
    kernel_max_response_bytes: int = Field(default=262144, ge=1024, le=1048576)
    kernel_max_retries: int = Field(default=1, ge=0, le=2)
    kernel_retry_delay_seconds: float = Field(default=0.1, ge=0, le=5, allow_inf_nan=False)
    billing_worker_enabled: bool = True
    billing_worker_urgent_concurrency: int = Field(default=2, ge=1, le=16)
    billing_worker_normal_concurrency: int = Field(default=1, ge=1, le=16)
    billing_worker_delivery_concurrency: int = Field(default=1, ge=1, le=16)
    # Leave room for the claim/apply margin and refusal retry within urgent cadence.
    billing_worker_io_timeout_seconds: float = Field(default=60, gt=0, le=240, allow_inf_nan=False)
    billing_worker_scan_batch_size: int = Field(default=100, ge=1, le=100)
    billing_widget_activation_window_seconds: int = Field(default=300, gt=0, le=3600)
    lbx_base_url: str = ""
    lbx_server_username: SecretStr = SecretStr("")
    lbx_server_password: SecretStr = SecretStr("")
    lbx_widget_signing_secret: SecretStr = SecretStr("")
    lbx_webhook_enabled: bool = False
    lbx_webhook_secret: SecretStr = SecretStr("")
    lbx_seller_organization_id: str = ""
    lbx_customer_payment_delay_days: int | None = Field(default=None, ge=0)
    lbx_currency_id: str = "1"
    lbx_currency: str = "RUB"
    lbx_connect_timeout_seconds: float = Field(default=1.0, gt=0, le=30, allow_inf_nan=False)
    lbx_read_timeout_seconds: float = Field(default=2.0, gt=0, le=30, allow_inf_nan=False)
    lbx_max_response_bytes: int = Field(default=524288, ge=1024, le=1048576)
    # Total HTTP exchanges per logical read, INCLUDING auth and one reauth.
    lbx_max_get_attempts: int = Field(default=5, ge=1, le=8)
    lbx_retry_delay_seconds: float = Field(default=0.1, ge=0, le=5, allow_inf_nan=False)
    lbx_max_retry_delay_seconds: float = Field(default=2.0, ge=0, le=5, allow_inf_nan=False)
    # Shared trusted local path for ALL operator processes in this deployment.
    # Required by dry-run/publish only; query and the HTTP API do not use it.
    mapping_operator_lock_file: Path | None = None
    mapping_lock_timeout_seconds: float = Field(default=2.0, gt=0, le=10, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_backend_consumers(self) -> Settings:
        consumers, products, secrets, sources = set(), set(), set(), set()
        for consumer in self.backend_consumers:
            if consumer.consumer_id in consumers:
                raise ValueError("Backend consumer IDs must be unique")
            consumers.add(consumer.consumer_id)
            if consumer.technical_source_id in sources:
                raise ValueError("Each technical source must have one backend owner")
            sources.add(consumer.technical_source_id)
            if (consumer.tenant_id, consumer.region) != (self.instance_tenant_id, self.instance_region):
                raise ValueError("Backend consumer must belong to the instance scope")
            if products & consumer.allowed_products:
                raise ValueError("Each product must have one backend owner")
            products.update(consumer.allowed_products)
            if any(
                secret is not None and secret == self.kernel_service_token
                for secret in (
                    consumer.backend_to_portal_current_secret,
                    consumer.backend_to_portal_previous_secret,
                )
            ):
                raise ValueError("Backend incoming credentials must differ from the active Kernel outgoing key")
            for secret in (
                consumer.backend_to_portal_current_secret,
                consumer.backend_to_portal_previous_secret,
                consumer.portal_to_backend_current_secret,
                consumer.portal_to_backend_previous_secret,
            ):
                if secret is None:
                    continue
                raw = secret.get_secret_value()
                if raw in secrets:
                    raise ValueError("Backend consumer credentials must not overlap")
                secrets.add(raw)
            if self.app_env == AppEnv.PRODUCTION:
                validate_production_public_url(consumer.callback_url, "Backend callback")
                validate_production_public_url(consumer.backend_base_url, "Backend origin")
        return self

    @field_validator("paid_access_clock_skew_seconds", "lbx_customer_payment_delay_days", mode="before")
    @classmethod
    def optional_integer(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("smtp_use_tls", mode="before")
    @classmethod
    def parse_smtp_use_tls(cls, value: Any) -> bool:
        if isinstance(value, str):
            return value.lower() == "true"
        return bool(value)

    @field_validator("smtp_use_tls")
    @classmethod
    def require_tls_for_production_smtp(cls, value: bool, info: ValidationInfo) -> bool:
        if info.data.get("app_env") == AppEnv.PRODUCTION and info.data.get("smtp_host") and not value:
            raise ValueError("SMTP_USE_TLS must be true when SMTP is enabled in production")
        return value

    @field_validator("cors_allow_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: Any) -> tuple[str, ...]:
        if isinstance(value, str):
            return _split_csv_value(value)
        if value is None:
            return ()
        return tuple(value)

    @field_validator("app_public_base_url")
    @classmethod
    def require_https_public_base_url_in_production(cls, value: str, info: ValidationInfo) -> str:
        if info.data.get("app_env") == AppEnv.PRODUCTION:
            return validate_production_public_url(value, "APP_PUBLIC_BASE_URL")
        return value

    @field_validator("sentry_dsn")
    @classmethod
    def require_https_sentry_dsn_in_production(cls, value: str, info: ValidationInfo) -> str:
        if value and info.data.get("app_env") == AppEnv.PRODUCTION:
            return validate_production_public_url(value, "SENTRY_DSN")
        return value

    @model_validator(mode="before")
    @classmethod
    def derive_database_url_from_postgres_environment(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        if str(data.get("database_url") or "").strip():
            if data.get("app_env") == AppEnv.DEVELOPMENT and data.get("postgres_password") == "":
                return {**data, "postgres_password": None}
            return data

        postgres_db = str(data.get("postgres_db") or "").strip()
        postgres_user = str(data.get("postgres_user") or "").strip()
        postgres_password = str(data.get("postgres_password") or "")
        if not (postgres_db and postgres_user and postgres_password):
            return data

        postgres_host = str(data.get("postgres_host") or "postgres").strip() or "postgres"
        postgres_port = int(data.get("postgres_port") or 5432)
        database_url = (
            f"postgresql+psycopg://{quote(postgres_user, safe='')}:"
            f"{quote(postgres_password, safe='')}@{postgres_host}:{postgres_port}/"
            f"{quote(postgres_db, safe='')}"
        )
        return {**data, "database_url": database_url}

    @field_validator("database_url")
    @classmethod
    def require_database_url(cls, value: str, info: ValidationInfo) -> str:
        if not value.strip():
            raise ValueError("DATABASE_URL is required")
        if info.data.get("app_env") == AppEnv.PRODUCTION:
            try:
                url = make_url(value)
                backend = url.get_backend_name()
            except (ArgumentError, ValueError):
                raise ValueError("Production DATABASE_URL must use PostgreSQL") from None
            if backend != "postgresql":
                raise ValueError("Production DATABASE_URL must use PostgreSQL")
            if url.drivername == "postgresql":
                return url.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)
            if url.drivername != "postgresql+psycopg":
                raise ValueError("Production DATABASE_URL must use psycopg")
        return value

    @field_validator("postgres_password")
    @classmethod
    def require_postgres_password(cls, value: str | None, info: ValidationInfo) -> str | None:
        # A derived URL already requires the password. Only an explicit
        # development URL can stand alone as the connection input.
        if value is None and (info.data.get("app_env") != AppEnv.DEVELOPMENT or not info.data.get("database_url")):
            raise ValueError("POSTGRES_PASSWORD is required")
        return value

    @field_validator("cors_allow_origins")
    @classmethod
    def require_cors_origins(cls, value: tuple[str, ...], info: ValidationInfo) -> tuple[str, ...]:
        if not value:
            raise ValueError("CORS_ALLOW_ORIGINS is required")
        if info.data.get("app_env") == AppEnv.PRODUCTION:
            return tuple(validate_production_cors_origin(origin) for origin in value)
        return value

    @model_validator(mode="after")
    def require_supported_bootstrap_scope(self) -> Settings:
        require_supported_instance_scope(
            tenant_id=self.instance_tenant_id,
            region=self.instance_region,
        )
        return self

    @model_validator(mode="after")
    def require_sentry_release_when_enabled(self) -> Settings:
        if self.sentry_dsn and not self.sentry_release:
            raise ValueError("SENTRY_RELEASE is required when SENTRY_DSN is configured")
        return self

    @model_validator(mode="after")
    def require_safe_kernel_configuration(self) -> Settings:
        if self.preflight_cleanup_timeout_seconds >= self.billing_worker_io_timeout_seconds:
            raise ValueError("worker cleanup reserve must be shorter than the worker total timeout")
        if self.preflight_cleanup_timeout_seconds >= self.preflight_total_timeout_seconds:
            raise ValueError("preflight cleanup reserve must be shorter than the total timeout")
        if self.kernel_mock_enabled and self.app_env == AppEnv.PRODUCTION:
            raise ValueError("Kernel mock requires development/test")
        if self.purchase_test_terms_enabled and self.app_env == AppEnv.PRODUCTION:
            raise ValueError("Purchase test terms require development/test")
        token = self.kernel_service_token.get_secret_value()
        if not self.kernel_base_url and not token:
            return self
        if not self.kernel_base_url or not token:
            raise ValueError("KERNEL_BASE_URL and KERNEL_SERVICE_TOKEN must be configured together")
        try:
            parsed = urlsplit(self.kernel_base_url)
            port = parsed.port
        except ValueError:
            raise ValueError("KERNEL_BASE_URL must be an HTTP(S) origin") from None
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or any(char.isspace() or ord(char) < 33 for char in self.kernel_base_url)
            or port == 0
        ):
            raise ValueError("KERNEL_BASE_URL must be an HTTP(S) origin without credentials or query")
        if not token.isascii() or any(not 33 <= ord(char) <= 126 for char in token):
            raise ValueError("KERNEL_SERVICE_TOKEN must be a nonempty printable service token without whitespace")
        if self.app_env == AppEnv.PRODUCTION:
            validate_production_public_url(self.kernel_base_url, "KERNEL_BASE_URL")
            if parsed.hostname == "kernel-mock" or parsed.hostname.startswith("kernel-mock."):
                raise ValueError("Kernel mock requires development/test")
        return self

    @property
    def lbx_configuration_error(self) -> str | None:
        """Server API readiness only; partial billing config cannot break auth.

        Return field names/codes only. Do not attach input values or credentials.
        """
        username = self.lbx_server_username.get_secret_value()
        password = self.lbx_server_password.get_secret_value()
        configured = (
            self.lbx_base_url,
            username,
            password,
        )
        if not any(configured):
            return "lbx_not_configured"
        if not all(configured):
            return "lbx_connection_fields_required"
        if not self.lbx_provider_origin:
            return "lbx_base_url_invalid"
        if ":" in username or any(ord(char) < 32 or ord(char) == 127 for char in username + password):
            return "lbx_server_credentials_invalid"
        if self.app_env == AppEnv.PRODUCTION:
            try:
                validate_production_public_url(self.lbx_base_url, "LBX_BASE_URL")
            except ValueError:
                return "lbx_base_url_requires_public_https"
        return None

    @property
    def lbx_webhook_configured(self) -> bool:
        return (
            self.lbx_webhook_enabled
            and bool(self.lbx_webhook_secret.get_secret_value())
            and self.lbx_configuration_error is None
        )

    @property
    def lbx_widget_configuration_error(self) -> str | None:
        """Account bootstrap readiness; no offer/calendar/seller dependency."""
        if self.lbx_configuration_error is not None:
            return self.lbx_configuration_error
        if not self.lbx_widget_signing_secret.get_secret_value():
            return "lbx_widget_signing_secret_required"
        return None

    @property
    def lbx_purchase_configuration_error(self) -> str | None:
        """Product-bound preparation readiness; account viewing remains independent."""
        if self.lbx_widget_configuration_error is not None:
            return self.lbx_widget_configuration_error
        seller = self.lbx_seller_organization_id
        if not seller:
            return "lbx_seller_organization_id_required"
        if not seller.isascii() or not seller.isdecimal() or not seller.lstrip("0"):
            return "lbx_seller_organization_id_invalid"
        if self.lbx_currency_mapping is None:
            return "lbx_currency_invalid"
        return None

    @property
    def lbx_currency_mapping(self) -> LbxCurrencyMapping | None:
        currency_id = self.lbx_currency_id
        if (
            self.lbx_currency != "RUB"
            or not currency_id.isascii()
            or not currency_id.isdecimal()
            or not currency_id.lstrip("0")
        ):
            return None
        try:
            return LbxCurrencyMapping(provider_currency_id=int(currency_id))
        except ValueError:
            return None

    @property
    def lbx_provider_origin(self) -> str:
        """Canonical trusted origin without credentials, path or default port."""
        try:
            parsed = urlsplit(self.lbx_base_url)
            port = parsed.port
            hostname = (parsed.hostname or "").encode("idna").decode("ascii").lower()
        except (ValueError, UnicodeError):
            return ""
        if (
            parsed.scheme not in {"http", "https"}
            or not hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or any(char.isspace() or ord(char) < 33 for char in self.lbx_base_url)
            or port == 0
        ):
            return ""
        if ":" in hostname:
            hostname = f"[{hostname}]"
        suffix = "" if port is None or (parsed.scheme, port) in {("http", 80), ("https", 443)} else f":{port}"
        return f"{parsed.scheme}://{hostname}{suffix}"

    @property
    def lbx_external_billing_account_id(self) -> str:
        """One provider origin in the existing deployment scope, independent of credentials.

        Proven historical storage scopes can be retained by the product-head
        resolver. No immutable row is relabelled to this fresh-deployment ID.
        """
        if not self.lbx_provider_origin:
            return ""
        identity = json.dumps(
            [self.instance_tenant_id, self.instance_region, self.lbx_provider_origin], separators=(",", ":")
        )
        return "lbx-connection:v2:" + hashlib.sha256(identity.encode()).hexdigest()

    @property
    def lbx_legacy_credential_scope(self) -> str | None:
        """Recognize the previous derivation only for these exact credentials/origin.

        This is compatibility evidence, never the identity of a new connection.
        Publication retains the proven origin on its mutable head so subsequent
        username rotation no longer depends on this legacy derivation.
        """
        username = self.lbx_server_username.get_secret_value()
        if not self.lbx_provider_origin or not username:
            return None
        identity = json.dumps([self.lbx_provider_origin, username], separators=(",", ":"))
        return "lbx-connection:v1:" + hashlib.sha256(identity.encode()).hexdigest()


def _load_settings_env_file(settings_file: Path | str = Path(__file__)) -> str | None:
    # Pydantic's dotenv source must honor the same process opt-out as
    # python-dotenv; disabling environment injection alone still reads the file.
    if os.getenv("PYTHON_DOTENV_DISABLED", "").lower() in {"1", "true", "t", "yes", "y"}:
        return None
    search_root = Path(settings_file).resolve().parent
    for directory in (search_root, *search_root.parents):
        dotenv_file = directory / ".env"
        if dotenv_file.is_file():
            dotenv_path = str(dotenv_file)
            load_dotenv(dotenv_path, override=False)
            return dotenv_path
        if (directory / "AGENTS.md").is_file() and (directory / "apps" / "api").is_dir():
            break
    return None


settings = Settings(_env_file=_load_settings_env_file())
