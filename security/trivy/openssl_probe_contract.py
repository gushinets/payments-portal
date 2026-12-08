"""Shared wire shapes for the isolated OpenSSL verification fixture."""

from __future__ import annotations

from typing import Literal, TypedDict


class Family(TypedDict):
    intent: str
    revision: str
    version: str


class Library(TypedDict):
    path: str
    sha256: str
    soname: str


class Provider(TypedDict):
    path: str
    sha256: str
    family: str


class Versions(TypedDict):
    system_revision: str
    wheel_revision: str
    python_ssl: str
    system_crypto: str
    wheel_crypto: str
    libpq_build: int
    libpq_runtime: int


class Evidence(TypedDict):
    paths: dict[str, str]
    sha256: dict[str, str]
    versions: Versions
    providers: list[Provider]
    active_providers: dict[str, list[str]]


class Manifest(TypedDict):
    schema: int
    image_id: str
    platform: str
    families: dict[str, Family]
    roles: dict[str, Library]
    libpq: dict[str, int]
    providers: list[Provider]
    active_providers: dict[str, list[str]]


RejectionReason = Literal["unknown_issuer", "hostname_mismatch"]


class DatabaseProbeResult(TypedDict):
    status: Literal["pass"]
    check: RejectionReason


class NativeProbeResult(Evidence):
    status: Literal["pass"]
    check: Literal["native_tls"]
    order: Literal["ssl-first", "psycopg-first"]


class HttpsProbeResult(TypedDict):
    status: Literal["passed"]
    pools: list[str]
