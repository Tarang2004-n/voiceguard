"""FastAPI application factory."""

from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from voiceguard import __version__
from voiceguard.api.deps import Container
from voiceguard.api.routers import calls, metrics, policies, simulations, system, violations
from voiceguard.config import Settings, get_settings
from voiceguard.observability import configure_logging, correlation_id, get_logger, log_kv
from voiceguard.storage.bootstrap import bootstrap
from voiceguard.storage.db import make_engine, session_factory
from voiceguard.workers.processor import EventProcessor
from voiceguard.workers.queue import build_queue

log = get_logger("voiceguard.api")


def create_app(settings: Settings | None = None, use_migrations: bool = True) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    engine = make_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI):  # noqa: ANN202
        if settings.auto_migrate:
            bootstrap(engine, settings, use_migrations=use_migrations)
        factory = session_factory(engine)
        processor = EventProcessor(factory)
        app.state.container = Container(settings, factory, processor, build_queue(settings, processor))
        log_kv(log, 20, "api started", queue=settings.queue_backend, db=engine.dialect.name)
        yield
        engine.dispose()

    app = FastAPI(
        title="VoiceGuard API",
        version=__version__,
        lifespan=lifespan,
        description="Continuous safety monitoring and invariant verification for autonomous voice "
        "agents. Authenticate with the `X-API-Key` header.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o for o in settings.cors_origins.split(",") if o],
        allow_methods=["GET", "POST"],
        allow_headers=["X-API-Key", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )

    @app.middleware("http")
    async def correlation(request: Request, call_next):  # noqa: ANN001, ANN202
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        token = correlation_id.set(rid[:64])
        t0 = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            correlation_id.reset(token)
        response.headers["X-Request-ID"] = rid[:64]
        c = getattr(request.app.state, "container", None)
        if c is not None:
            c.counters[f"http_{response.status_code // 100}xx"] += 1
        if request.url.path not in ("/api/v1/health",):
            log_kv(
                log,
                20,
                "request",
                method=request.method,
                path=request.url.path,
                status=response.status_code,
                ms=round((time.perf_counter() - t0) * 1000, 1),
                correlation_id=rid[:64],
            )
        return response

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        errs = [{"loc": e.get("loc"), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()]
        return JSONResponse({"detail": errs}, status_code=422)  # input values are not echoed back (PII)

    for r in (system, calls, violations, policies, metrics, simulations):
        app.include_router(r.router)
    _mount_frontend(app, settings)
    return app


def _mount_frontend(app: FastAPI, settings: Settings) -> None:
    """Serve the built SPA from the API process when present (local mode). Docker uses nginx instead."""
    dist = settings.frontend_dist
    if not (dist / "index.html").exists():
        return
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path.startswith("api/"):
            from fastapi import HTTPException

            raise HTTPException(404, "not found")
        target = (dist / path).resolve()
        if path and target.is_file() and dist.resolve() in target.parents:
            return FileResponse(target)
        return FileResponse(dist / "index.html")
