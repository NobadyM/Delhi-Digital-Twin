import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app.database import engine, Base
from app.ml.manager import model_manager
from app.services.worker import ingestion_worker
from app.routers import legacy, observations, forecasts, anomalies, health, pilot

logging.basicConfig(
    level=logging.INFO if not settings.DEBUG else logging.DEBUG,
    format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
)
logger = logging.getLogger("baramati_twin.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize storage and services, then stop background work cleanly."""
    logger.info("Initializing Baramati Digital Twin backend services...")
    Base.metadata.create_all(bind=engine)
    logger.info("Database tables verified/created successfully.")

    model_manager.load_model()
    if model_manager.is_loaded():
        logger.info("Existing anomaly model loaded (version: %s)", model_manager.version)
    else:
        logger.warning(
            "No trained anomaly model loaded; the existing fallback rules remain active. "
            "Do not interpret fallback output as a Baramati-trained ML result."
        )

    await ingestion_worker.start()
    yield

    logger.info("Shutting down Baramati Digital Twin background worker...")
    await ingestion_worker.stop()
    logger.info("Baramati Digital Twin backend stopped.")


app = FastAPI(
    title=settings.APP_NAME,
    description=(
        "Digital Twin backend for Baramati-area air-quality grid monitoring. "
        "Provides persisted telemetry, forecasts and anomaly indicators. "
        "The current upstream AQI value is US AQI, not CPCB India AQI. "
        "Experimental CPCB pilot inference is isolated under /api/ml/pilot and does not create alerts."
    ),
    version=settings.APP_VERSION,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_logging_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    start_time = time.time()
    request.state.request_id = request_id

    try:
        response = await call_next(request)
        process_time = (time.time() - start_time) * 1000
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Process-Time-Ms"] = f"{process_time:.2f}"
        logger.info(
            "[%s] %s %s status=%s duration=%.1fms",
            request_id[:8],
            request.method,
            request.url.path,
            response.status_code,
            process_time,
        )
        return response
    except Exception as exc:
        logger.error(
            "[%s] Unhandled error for %s %s: %s",
            request_id[:8], request.method, request.url.path, exc,
            exc_info=True,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "status": "error",
                "message": "Internal server error occurred. Please try again later.",
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )


app.include_router(legacy.router)
app.include_router(observations.router)
app.include_router(forecasts.router)
app.include_router(anomalies.router)
app.include_router(health.router)
app.include_router(pilot.router)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host=settings.HOST, port=settings.PORT, reload=settings.DEBUG)
