"""Health and readiness routes."""

from datetime import datetime, timezone
from fastapi import APIRouter, Depends
from src.api.schemas import HealthResponse
from src.api.job_manager import HPCJobManager
from src.api.dependencies import get_job_manager

router = APIRouter(prefix="/health", tags=["Health"])


@router.get("", response_model=HealthResponse)
async def check_health(manager: HPCJobManager = Depends(get_job_manager)):
    """Verifies service operational status and HPC engine availability."""
    now_iso = datetime.now(timezone.utc).isoformat()
    return HealthResponse(
        status="healthy",
        version="1.0.0",
        timestamp=now_iso,
        hpc_engine_ready=not manager.is_busy(),
        active_job_id=manager.active_job_id,
    )
