"""System telemetry and hardware capability inspection routes."""

from fastapi import APIRouter, Depends
from src.api.schemas import SystemInfoResponse
from src.api.system_info import get_system_telemetry
from src.api.job_manager import HPCJobManager
from src.api.dependencies import get_job_manager

router = APIRouter(prefix="/system", tags=["System"])


@router.get("", response_model=SystemInfoResponse)
async def get_system_info(manager: HPCJobManager = Depends(get_job_manager)):
    """Inspects separated EC2 API hub telemetry and connected worker capabilities."""
    worker_status = manager.get_worker_status()
    return get_system_telemetry(worker_status=worker_status)
