"""System telemetry and hardware capability inspection routes."""

from fastapi import APIRouter
from src.api.schemas import SystemInfoResponse
from src.api.system_info import get_system_telemetry

router = APIRouter(prefix="/system", tags=["System"])


@router.get("", response_model=SystemInfoResponse)
async def get_system_info():
    """Inspects host CPU cores, physical RAM, GPU VRAM, and OpenMP/MPI detection."""
    return get_system_telemetry()
