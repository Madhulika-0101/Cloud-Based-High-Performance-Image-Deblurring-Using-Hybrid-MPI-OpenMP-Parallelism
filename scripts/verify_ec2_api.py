"""Verification script to test that FastAPI and API routers initialize cleanly on EC2."""

import sys
from pathlib import Path

# Ensure project root is on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.api.app import app
from src.api.system_info import get_system_telemetry
from src.api.job_manager import HPCJobManager

telemetry = get_system_telemetry()
manager = HPCJobManager()

print("=== EC2 API VALIDATION SUMMARY ===")
print(f"FastAPI App:       {app.title} (v{app.version})")
print(f"CPU Model:         {telemetry.cpu.model}")
print(f"Logical Cores:     {telemetry.cpu.logical_cores}")
print(f"Available RAM:     {telemetry.memory.available_gb} GB")
print(f"OpenMP Supported:  {telemetry.hpc.openmp_supported}")
print(f"MPI Supported:     {telemetry.hpc.mpi_supported}")
print(f"Checkpoint Found:  {telemetry.hpc.model_checkpoint_available}")
print(f"Job Manager Ready: {not manager.is_busy()}")
print("=== VALIDATION COMPLETE: API STARTS CLEANLY ON EC2 ===")
