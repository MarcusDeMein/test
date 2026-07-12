import logging
import time
import uuid

from fastapi import FastAPI, Request

from app.api.approval_requests import router as approval_requests_router
from app.api.health import router as health_router
from app.config import get_settings
from app.errors import register_exception_handlers

logger = logging.getLogger("approval_service")


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    app = FastAPI(
        title="approval-service",
        version="1.0.0",
        description="Content approval workflow service",
    )

    register_exception_handlers(app)

    @app.middleware("http")
    async def request_logging(request: Request, call_next):
        # Only method / path / status / duration are logged — never bodies,
        # headers or query strings, so secrets and PII cannot leak into logs.
        request_id = request.headers.get("X-Request-Id") or uuid.uuid4().hex
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception(
                "request_failed method=%s path=%s request_id=%s",
                request.method,
                request.url.path,
                request_id,
            )
            raise
        duration_ms = (time.perf_counter() - started) * 1000
        logger.info(
            "%s %s status=%s duration_ms=%.1f request_id=%s",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
            request_id,
        )
        response.headers["X-Request-Id"] = request_id
        return response

    app.include_router(health_router)
    app.include_router(approval_requests_router)
    return app


app = create_app()
