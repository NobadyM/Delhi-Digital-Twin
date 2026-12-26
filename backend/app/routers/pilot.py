"""Read-only endpoints for experimental CPCB pilot shadow scoring."""
from typing import Dict, List, Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, ConfigDict
from app.ml.pilot import FEATURES, pilot_model_manager

router = APIRouter(prefix="/api/ml/pilot", tags=["Experimental ML Pilot"])


class PollutantRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    PM2_5: float = Field(alias="PM2.5", ge=0)
    PM10: float = Field(ge=0)
    NO2: float = Field(ge=0)
    CO: float = Field(ge=0, description="mg/m3")
    OZONE: float = Field(ge=0, description="µg/m3")


class PilotScoreRequest(BaseModel):
    pollutants: PollutantRow
    hourly_window: Optional[List[PollutantRow]] = Field(
        default=None, min_length=24, max_length=24,
        description="Exactly 24 consecutive hourly rows; required for LSTM scoring."
    )


@router.get("/status")
def pilot_status():
    return pilot_model_manager.status()


@router.post("/score")
def pilot_score(payload: PilotScoreRequest):
    current = payload.pollutants.model_dump(by_alias=True)
    window = (
        [row.model_dump(by_alias=True) for row in payload.hourly_window]
        if payload.hourly_window is not None else None
    )
    try:
        return pilot_model_manager.score(current, window)
    except (RuntimeError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=503 if isinstance(exc, RuntimeError) else 422, detail=str(exc))
