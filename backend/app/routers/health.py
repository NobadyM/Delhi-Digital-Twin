from datetime import datetime, timezone, timedelta
from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy import text
from app.config import settings
from app.database import get_db
from app.models import Observation, WorkerLog
from app.schemas import HealthResponse, ModelStatusResponse
from app.ml.manager import model_manager
from app.services.worker import ingestion_worker

router = APIRouter(tags=["System Health & Admin"])


@router.get("/api/health", response_model=HealthResponse)
def get_health(db: Session = Depends(get_db)):
    """Return database, ingestion and production-ML readiness information."""
    db_ok = False
    station_count = 0
    last_obs_time = None
    freshness = "UNAVAILABLE"
    latest_worker = None
    latest_obs = None

    try:
        db.execute(text("SELECT 1"))
        db_ok = True
        latest_obs = (
            db.query(Observation)
            .order_by(Observation.observation_timestamp.desc())
            .first()
        )
        if latest_obs:
            # Repeated hourly upstream measurements may be ingested successfully
            # without creating a new Observation row. Derive measurement age
            # independently from the latest worker-cycle timestamp.
            observed_at = latest_obs.observation_timestamp
            if observed_at.tzinfo is None:
                observed_at = observed_at.replace(tzinfo=timezone.utc)
            age = datetime.now(timezone.utc) - observed_at.astimezone(timezone.utc)
            if age < timedelta(minutes=-5) or age > timedelta(minutes=settings.STALE_THRESHOLD_MINUTES):
                freshness = "STALE"
            elif age <= timedelta(minutes=settings.DELAYED_THRESHOLD_MINUTES):
                freshness = "LIVE"
            else:
                freshness = "DELAYED"

        latest_worker = (
            db.query(WorkerLog)
            .filter(WorkerLog.job_name == "open_meteo_ingestion")
            .order_by(WorkerLog.started_at.desc())
            .first()
        )
        if latest_worker:
            last_obs_time = latest_worker.completed_at or latest_worker.started_at
        elif latest_obs:
            last_obs_time = latest_obs.ingestion_timestamp
        station_count = db.query(Observation.station_name).distinct().count()
    except Exception:
        db_ok = False

    # A working database/ingestion service is operational even while experimental
    # ML remains disabled. The model endpoint reports ML readiness separately.
    return HealthResponse(
        status="healthy" if db_ok and ingestion_worker._running and (not latest_worker or latest_worker.status == "SUCCESS") else "degraded",
        database_connected=db_ok,
        active_stations_count=station_count,
        last_ingestion_timestamp=last_obs_time,
        data_freshness=freshness,
        model_loaded=model_manager.is_loaded(),
        worker_running=ingestion_worker._running,
        version=settings.APP_VERSION,
    )


@router.get("/api/model/status", response_model=ModelStatusResponse)
def get_model_status():
    """Report production model readiness without mislabelling the pilot models."""
    return ModelStatusResponse(
        model_name="Baramati Air Quality Anomaly Detection",
        version=model_manager.version,
        algorithm=(
            "Isolation Forest is disabled; experimental CPCB pilot artifacts are not enabled for production alerts"
            if not model_manager.is_loaded()
            else "Configured anomaly model"
        ),
        features=model_manager.features,
        is_loaded=model_manager.is_loaded(),
        contamination=0.0,
        last_inference_timestamp=model_manager.last_inference_time,
    )


@router.post("/api/admin/trigger-ingestion")
async def trigger_ingestion(x_admin_key: str = Header(None)):
    """Trigger a controlled ingestion cycle."""
    if (settings.ENVIRONMENT == "production" and not settings.ADMIN_API_KEY) or x_admin_key != settings.ADMIN_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing administration key",
        )

    res = await ingestion_worker.trigger_once()
    return {
        "status": "success",
        "result": res,
        "triggered_at": datetime.now(timezone.utc).isoformat(),
    }
