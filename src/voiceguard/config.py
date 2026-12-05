"""Runtime configuration (12-factor, environment driven)."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]

Role = Literal["ingest", "viewer", "reviewer", "admin", "platform_admin"]
# platform_admin = operator of the shared policy catalogue (policies apply to every tenant); it is also a full
# admin of its own tenant. Tenant admins can run simulations/benchmarks for their tenant but cannot change
# policies that would alter how other tenants' calls are evaluated.
ROLE_RANK: dict[str, int] = {"ingest": 0, "viewer": 1, "reviewer": 2, "admin": 3, "platform_admin": 4}


@dataclass(frozen=True)
class ApiPrincipal:
    key_id: str
    tenant_id: str
    role: str

    def has(self, role: str) -> bool:
        # "ingest" is a separate capability: ingest keys can only write events.
        if role == "ingest":
            return self.role in ("ingest", "admin", "platform_admin")
        if self.role == "ingest":
            return False
        return ROLE_RANK[self.role] >= ROLE_RANK[role]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VG_", env_file=".env", extra="ignore")

    env: str = "local"
    database_url: str = f"sqlite:///{ROOT_DIR / 'data' / 'voiceguard.db'}"
    queue_backend: Literal["redis", "inline"] = "inline"
    redis_url: str = "redis://localhost:6379/0"
    stream_name: str = "voiceguard:events"
    consumer_group: str = "detectors"
    dead_letter_stream: str = "voiceguard:events:dlq"
    max_delivery_attempts: int = 5
    claim_idle_ms: int = 30_000

    policies_dir: Path = ROOT_DIR / "policies"
    model_dir: Path = ROOT_DIR / "data" / "model"
    benchmark_dir: Path = ROOT_DIR / "benchmarks" / "results"

    # "id:tenant:role" comma-separated pairs of key=value  (key=secret:tenant:role)
    api_keys: str = (
        "demo-admin-key=tenant_acme:platform_admin,demo-reviewer-key=tenant_acme:reviewer,"
        "demo-viewer-key=tenant_acme:viewer,demo-ingest-key=tenant_acme:ingest,"
        "demo-globex-admin-key=tenant_globex:admin"
    )
    seed_tenants: str = "tenant_acme:Acme Lending (demo),tenant_globex:Globex Finance (demo)"

    ml_review_threshold: float = 0.60
    ml_uncertain_low: float = 0.40

    llm_enabled: bool = True
    llm_provider: Literal["mock", "openai_compatible"] = "mock"
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_timeout_s: float = 8.0
    llm_max_retries: int = 2

    pii_engine: Literal["regex", "presidio"] = "regex"
    cors_origins: str = "http://localhost:5173,http://localhost:8080"
    log_level: str = "INFO"
    auto_migrate: bool = True
    worker_heartbeat_file: str | None = None  # touched each worker loop; used by the container healthcheck
    frontend_dist: Path = ROOT_DIR / "frontend" / "dist"

    def principals(self) -> dict[str, ApiPrincipal]:
        out: dict[str, ApiPrincipal] = {}
        for i, item in enumerate(x.strip() for x in self.api_keys.split(",") if x.strip()):
            secret, _, rest = item.partition("=")
            tenant, _, role = rest.partition(":")
            if role not in ROLE_RANK:
                raise ValueError(f"invalid role in VG_API_KEYS entry #{i}")
            out[secret] = ApiPrincipal(key_id=f"key{i}", tenant_id=tenant, role=role)
        return out

    def tenants(self) -> list[tuple[str, str]]:
        return [tuple(x.split(":", 1)) for x in self.seed_tenants.split(",") if x]  # type: ignore[misc]


@lru_cache
def get_settings() -> Settings:
    return Settings()
