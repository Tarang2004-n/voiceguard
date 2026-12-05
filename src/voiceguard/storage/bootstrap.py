"""Migrations + idempotent seeding (tenants, YAML policies)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from voiceguard.config import ROOT_DIR, Settings
from voiceguard.services import policy_service
from voiceguard.storage.models import Tenant


def migrate(url: str) -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(ROOT_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")


def seed(session: Session, settings: Settings) -> None:
    for tid, name in settings.tenants():
        if session.get(Tenant, tid) is None:
            session.add(Tenant(id=tid, name=name))
    session.flush()
    policy_service.sync_from_dir(session, Path(settings.policies_dir))


def bootstrap(engine: Engine, settings: Settings, use_migrations: bool = True) -> None:
    if use_migrations:
        migrate(str(engine.url.render_as_string(hide_password=False)))
    else:
        from voiceguard.storage.models import Base

        Base.metadata.create_all(engine)
    with Session(engine) as s:
        seed(s, settings)
        s.commit()
