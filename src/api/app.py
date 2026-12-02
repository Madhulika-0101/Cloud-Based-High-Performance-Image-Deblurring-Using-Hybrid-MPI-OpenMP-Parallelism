"""FastAPI Application entry point and configuration for Cloud-HPC Image Deblurring."""

import os
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from src.api.job_manager import HPCJobManager
from src.api.routes.health import router as health_router
from src.api.routes.system import router as system_router
from src.api.routes.benchmarks import router as benchmarks_router
from src.api.routes.jobs import router as jobs_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Ensure HPC Job Manager is initialized for the configured output directory
    base_output_dir = os.environ.get("HPC_OUTPUT_DIR", "outputs")
    existing = getattr(app.state, "job_manager", None)
    if existing is None or str(existing.base_output_dir) != str(Path(base_output_dir)):
        app.state.job_manager = HPCJobManager(base_output_dir=base_output_dir)

    # Ensure required runtime directories exist
    Path(base_output_dir).mkdir(parents=True, exist_ok=True)
    Path("results/plots").mkdir(parents=True, exist_ok=True)

    yield

    # Shutdown: Release cross-process lock if still held by this process
    manager = getattr(app.state, "job_manager", None)
    if manager is not None:
        try:
            if manager._cross_process_lock.is_locked:
                manager._cross_process_lock.release()
        except Exception:
            pass


app = FastAPI(
    title="Cloud-Based HPC Image Deblurring API",
    description=(
        "Production REST API for high-performance image deblurring using NAFNet, "
        "custom C++ OpenMP kernels, and MPI distributed parallelism."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

# Ensure job_manager is initialized on app.state by default
app.state.job_manager = HPCJobManager(base_output_dir=os.environ.get("HPC_OUTPUT_DIR", "outputs"))


# CORS Configuration for local frontend and cloud deployment
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "*",  # Permissive during development; restricted in production
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Static file serving for job outputs and benchmark plots
outputs_path = Path(os.environ.get("HPC_OUTPUT_DIR", "outputs"))
outputs_path.mkdir(parents=True, exist_ok=True)
app.mount("/outputs", StaticFiles(directory=str(outputs_path)), name="outputs")

results_path = Path("results")
results_path.mkdir(parents=True, exist_ok=True)
app.mount("/results", StaticFiles(directory=str(results_path)), name="results")

# Register API routers with /api prefix
app.include_router(health_router, prefix="/api")
app.include_router(system_router, prefix="/api")
app.include_router(benchmarks_router, prefix="/api")
app.include_router(jobs_router, prefix="/api")


@app.get("/")
async def root():
    return {
        "title": "Cloud-Based HPC Image Deblurring API",
        "version": "1.0.0",
        "documentation": "/docs",
        "health_check": "/api/health",
    }
