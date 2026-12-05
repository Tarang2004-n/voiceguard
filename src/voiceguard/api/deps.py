"""FastAPI dependencies: container, sessions, API-key auth with tenant + role."""

from __future__ import annotations

import hmac
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session, sessionmaker

from voiceguard.config import ApiPrincipal, Settings
from voiceguard.workers.processor import EventProcessor
from voiceguard.workers.queue import EventQueue


@dataclass
class Container:
    settings: Settings
    factory: sessionmaker[Session]
    processor: EventProcessor
    queue: EventQueue
    counters: Counter[str] = field(default_factory=Counter)


def container(request: Request) -> Container:
    return request.app.state.container


def db(c: Container = Depends(container)) -> Iterator[Session]:
    s = c.factory()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def principal(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"), c: Container = Depends(container)
) -> ApiPrincipal:
    if not x_api_key:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing X-API-Key header")
    for secret, p in c.settings.principals().items():
        if hmac.compare_digest(secret.encode(), x_api_key.encode()):
            return p
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid API key")


def require(role: str) -> Callable[[ApiPrincipal], ApiPrincipal]:
    def dep(p: ApiPrincipal = Depends(principal)) -> ApiPrincipal:
        if not p.has(role):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"role '{role}' required")
        return p

    return dep
