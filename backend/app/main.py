"""FastAPI application: event intake, pipeline control, read models, health and metrics.

OpenAPI is generated from these routes. Swagger UI is at /docs and the raw spec at /openapi.json.
"""

import asyncio
import logging
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from prometheus_client import generate_latest
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import code_sources
from .broker import build_broker
from .config import Settings
from .contracts import (
    DeliveryView,
    EffectView,
    EventIn,
    EventView,
    MessageView,
    ModuleSource,
    PipelineStatus,
    Principal,
    ReplayResult,
    Role,
    TickResult,
)
from .db import create_engine_for, database_ready, initialize_schema
from .errors import AppError, app_error_handler, error_body
from .pipeline import Pipeline
from .security import principal_for, require_role
from .telemetry import configure_tracing

logger = logging.getLogger("p24")
VERSION = "1.0.0"
TAGS = [
    {"name": "Events", "description": "Producer intake through the transactional outbox."},
    {"name": "Pipeline", "description": "Relay and consume passes, status counts and the event flow."},
    {"name": "Dead letters", "description": "Messages that exhausted retries or failed permanently. Replay returns them."},
    {"name": "Read models", "description": "Messages, effects and delivery log for the caller's tenant."},
    {"name": "Session and code", "description": "Caller identity and allowlisted source for the Knowledge Base."},
    {"name": "Health", "description": "Liveness, readiness and Prometheus metrics. No authentication."},
]


def principal_dependency(*roles: Role):
    async def dependency(request: Request, x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> Principal:
        principal = principal_for(request.app.state.settings.auth_keys, x_api_key)
        if roles:
            require_role(principal, *roles)
        return principal

    return dependency


def pipeline_of(request: Request) -> Pipeline:
    return request.app.state.pipeline


async def _auto_tick(pipeline: Pipeline, interval: float) -> None:
    while True:
        try:
            await pipeline.tick(tenant_id=None, trigger="background")
        except Exception:  # keep the loop alive; the error class is logged, never payload content
            logger.exception("background pipeline tick failed")
        await asyncio.sleep(interval)


def create_app(settings: Settings) -> FastAPI:
    configure_tracing()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine: AsyncEngine = create_engine_for(settings.database_url)
        await initialize_schema(engine)
        broker = build_broker(settings)
        app.state.engine = engine
        app.state.settings = settings
        app.state.pipeline = Pipeline(engine, broker, settings)
        task = None
        if settings.auto_tick_seconds > 0:
            task = asyncio.create_task(_auto_tick(app.state.pipeline, settings.auto_tick_seconds))
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
            await broker.close()
            await engine.dispose()

    app = FastAPI(
        title="P24 Event-Driven Agent Integration",
        version=VERSION,
        summary="Transactional outbox, idempotent consumer, retries and a dead-letter queue.",
        description=(
            "Producers emit versioned events through a transactional outbox. A relay moves them to the "
            "broker. A consumer deduplicates on event_id, runs one handler per event type, retries with "
            "backoff and routes permanent failures to the DLQ. Authenticate with the X-API-Key header. "
            "Errors use the envelope {error: {code, message}, request_id}."
        ),
        openapi_tags=TAGS,
        lifespan=lifespan,
        docs_url="/docs",
        openapi_url="/openapi.json",
    )
    app.add_exception_handler(AppError, app_error_handler)

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        supplied = request.headers.get("X-Request-ID", "")
        request_id = supplied if 0 < len(supplied) <= 64 and supplied.replace("-", "").isalnum() else uuid4().hex
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {"msg": "invalid request"}
        location = ".".join(str(part) for part in first.get("loc", ())[1:]) or "body"
        return JSONResponse(status_code=422, content=error_body(
            "VALIDATION_FAILED", f"{location}: {first.get('msg', 'invalid')}", request.state.request_id))

    @app.exception_handler(StarletteHTTPException)
    async def http_handler(request: Request, exc: StarletteHTTPException):
        code = "NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR"
        return JSONResponse(status_code=exc.status_code, content=error_body(
            code, str(exc.detail), request.state.request_id))

    @app.exception_handler(Exception)
    async def unhandled_handler(request: Request, exc: Exception):
        logger.error("unhandled error on %s: %s", request.url.path, type(exc).__name__)
        return JSONResponse(status_code=500, content=error_body(
            "INTERNAL_ERROR", "Unexpected failure. Use request_id when reporting it.", request.state.request_id))

    # ----- health and metrics (no auth) ---------------------------------------------------------

    @app.get("/health/live", tags=["Health"], summary="Liveness probe",
             description="The process is running. Does not touch the database.")
    async def live() -> dict:
        return {"status": "ok"}

    @app.get("/health/ready", tags=["Health"], summary="Readiness probe",
             description="Ready when PostgreSQL answers. Returns 503 DEPENDENCY_UNAVAILABLE otherwise.")
    async def ready(request: Request) -> dict:
        try:
            ok = await database_ready(request.app.state.engine)
        except Exception as exc:
            raise AppError(503, "DEPENDENCY_UNAVAILABLE", "PostgreSQL is not reachable") from exc
        if not ok:
            raise AppError(503, "DEPENDENCY_UNAVAILABLE", "PostgreSQL is not reachable")
        return {"status": "ready", "broker": request.app.state.settings.broker, "version": VERSION}

    @app.get("/metrics", tags=["Health"], summary="Prometheus metrics", response_class=PlainTextResponse,
             description="Counters for relayed events, consumer outcomes and pipeline ticks.")
    async def metrics() -> Response:
        return Response(generate_latest(), media_type="text/plain; version=0.0.4")

    # ----- session and code ---------------------------------------------------------------------

    @app.get("/api/v1/session", tags=["Session and code"], summary="Who am I",
             description="Returns the tenant, caller and role bound to the API key.")
    async def session(request: Request, principal: Principal = Depends(principal_dependency())) -> dict:
        return {"tenant_id": principal.tenant_id, "caller_id": principal.caller_id, "role": principal.role.value,
                "broker": request.app.state.settings.broker, "version": VERSION,
                "faults_enabled": request.app.state.settings.faults_enabled}

    @app.get("/api/v1/code/{module}", tags=["Session and code"], response_model=ModuleSource,
             summary="Read an allowlisted source module",
             description="Returns one allowlisted module from the running backend. Other paths return 404.")
    async def code(module: str, _: Principal = Depends(principal_dependency())) -> ModuleSource:
        found = code_sources.read_module(module)
        if found is None:
            raise AppError(404, "MODULE_NOT_ALLOWED", "That module is not on the Code Explained allowlist")
        return ModuleSource(module=module, path=f"app/{found[0]}", source=found[1])

    # ----- events -------------------------------------------------------------------------------

    @app.post("/api/v1/events", tags=["Events"], status_code=202, response_model=EventView,
              summary="Emit a versioned event",
              description=(
                  "Writes the producer change and the outbox row in one transaction. Requires the producer "
                  "role and an Idempotency-Key. Replaying the same key and body returns 200 with replayed=true. "
                  "The same key with a different body returns 409 IDEMPOTENCY_CONFLICT. Fault injection is "
                  "rejected with 422 when FAULTS_ENABLED is false."
              ),
              responses={409: {"description": "Idempotency-Key reused with a different body"}})
    async def emit(body: EventIn, response: Response, request: Request,
                   idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=128,
                                                 description="Client key; scoped to the tenant."),
                   principal: Principal = Depends(principal_dependency(Role.producer))) -> EventView:
        if body.fault.value != "none" and not request.app.state.settings.faults_enabled:
            raise AppError(422, "SIMULATION_NOT_ALLOWED", "Fault injection is disabled in this environment")
        view = await pipeline_of(request).publish(principal.tenant_id, body, idempotency_key)
        if view.replayed:
            response.status_code = 200
        return view

    @app.get("/api/v1/events", tags=["Read models"], response_model=list[EventView],
             summary="List recent events in the tenant")
    async def events(request: Request, limit: int = Query(50, ge=1, le=200),
                     principal: Principal = Depends(principal_dependency())) -> list[EventView]:
        return await pipeline_of(request).events(principal.tenant_id, limit=limit)

    # ----- pipeline -----------------------------------------------------------------------------

    @app.post("/api/v1/pipeline/tick", tags=["Pipeline"], response_model=TickResult,
              summary="Run one relay and consume pass now",
              description="Operator action. Relays unpublished outbox rows, then processes leased messages for "
                          "the caller's tenant. Use it to drive the flow deterministically.")
    async def tick(request: Request, principal: Principal = Depends(principal_dependency(Role.operator))) -> TickResult:
        return await pipeline_of(request).tick(tenant_id=principal.tenant_id, trigger="api")

    @app.get("/api/v1/pipeline/status", tags=["Pipeline"], response_model=PipelineStatus,
             summary="Counts for every stage of the flow")
    async def status(request: Request, principal: Principal = Depends(principal_dependency())) -> PipelineStatus:
        return await pipeline_of(request).status(principal.tenant_id)

    @app.get("/api/v1/messages", tags=["Read models"], response_model=list[MessageView],
             summary="Broker messages by state")
    async def messages(request: Request, state: str | None = Query(None, pattern="^(ready|leased|acked|dead)$"),
                       limit: int = Query(50, ge=1, le=200),
                       principal: Principal = Depends(principal_dependency())) -> list[MessageView]:
        return await pipeline_of(request).messages(principal.tenant_id, state=state, limit=limit)

    # ----- dead letters -------------------------------------------------------------------------

    @app.get("/api/v1/dlq", tags=["Dead letters"], response_model=list[MessageView],
             summary="Dead-lettered messages in the tenant")
    async def dlq(request: Request, principal: Principal = Depends(principal_dependency())) -> list[MessageView]:
        return await pipeline_of(request).messages(principal.tenant_id, state="dead", limit=200)

    @app.post("/api/v1/dlq/replay", tags=["Dead letters"], response_model=ReplayResult,
              summary="Replay every dead letter in the tenant",
              description="Operator action. Resets attempts. A message whose effect was already applied is "
                          "acknowledged as a duplicate, not applied twice.")
    async def replay_all(request: Request, principal: Principal = Depends(principal_dependency(Role.operator))) -> ReplayResult:
        return await pipeline_of(request).replay(principal.tenant_id)

    @app.post("/api/v1/dlq/{message_id}/replay", tags=["Dead letters"], response_model=ReplayResult,
              summary="Replay one dead letter",
              description="Operator action. 404 when the message is not in the tenant. 409 STATE_CONFLICT when it is not dead.",
              responses={404: {"description": "No such dead letter in this tenant"},
                         409: {"description": "The message is not in the dead state"}})
    async def replay_one(message_id: int, request: Request,
                         principal: Principal = Depends(principal_dependency(Role.operator))) -> ReplayResult:
        pipeline = pipeline_of(request)
        state = await pipeline.message_state(principal.tenant_id, message_id)
        if state is None:
            raise AppError(404, "NOT_FOUND", "No message with that ID in this tenant")
        if state != "dead":
            raise AppError(409, "STATE_CONFLICT", f"Message is {state}, not dead")
        return await pipeline.replay(principal.tenant_id, message_id=message_id)

    # ----- read models --------------------------------------------------------------------------

    @app.get("/api/v1/effects", tags=["Read models"], response_model=list[EffectView],
             summary="Side effects committed by consumers")
    async def effects(request: Request, limit: int = Query(50, ge=1, le=200),
                      principal: Principal = Depends(principal_dependency())) -> list[EffectView]:
        return await pipeline_of(request).effects(principal.tenant_id, limit=limit)

    @app.get("/api/v1/delivery-log", tags=["Read models"], response_model=list[DeliveryView],
             summary="Every consumer decision, newest first",
             description="Outcomes: applied, duplicate_suppressed, retry_scheduled, dead_lettered, acked, ack_lost.")
    async def delivery_log(request: Request, limit: int = Query(100, ge=1, le=500),
                           principal: Principal = Depends(principal_dependency())) -> list[DeliveryView]:
        return await pipeline_of(request).deliveries(principal.tenant_id, limit=limit)

    return app
