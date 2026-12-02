"""HPC Deblurring Job Submission, Polling, Results, and Download routes."""

import os
import json
from pathlib import Path
from typing import Optional, List
import cv2
import numpy as np
import psutil
try:
    import torch
except ImportError:
    torch = None
from fastapi import APIRouter, UploadFile, File, Form, HTTPException, Depends, Query
from fastapi.responses import FileResponse

from src.api.schemas import (
    JobStatus,
    JobStage,
    ExecutionMode,
    InferenceDevice,
    SchedulerType,
    JobSubmissionResponse,
    JobStatusResponse,
    JobResultResponse,
    JobConfigurationResponse,
    ImageMetadataResponse,
    ImageUrlsResponse,
    QualityMetricsResponse,
    TimingBreakdownResponse,
    WorkerHeartbeatRequest,
    ALLOWED_IMAGE_EXTENSIONS,
    MAX_IMAGE_SIZE_BYTES,
    MIN_IMAGE_DIMENSION,
    MAX_IMAGE_DIMENSION,
)
from src.api.job_manager import HPCJobManager, HPCBusyError, is_valid_job_id
from src.api.dependencies import get_job_manager

router = APIRouter(prefix="/jobs", tags=["Jobs"])


@router.post("", response_model=JobSubmissionResponse, status_code=202)
async def submit_job(
    image: UploadFile = File(..., description="The blurred image file (PNG/JPEG/BMP)"),
    reference_image: Optional[UploadFile] = File(None, description="Optional ground-truth sharp image for PSNR/SSIM evaluation"),
    mode: ExecutionMode = Form(ExecutionMode.SEQUENTIAL, description="HPC execution mode"),
    processes: int = Form(1, ge=1, description="MPI processes"),
    threads: int = Form(1, ge=1, description="OpenMP threads per process"),
    device: InferenceDevice = Form(InferenceDevice.CPU, description="Inference device (cpu or cuda)"),
    scheduler: SchedulerType = Form(SchedulerType.STATIC, description="Workload scheduler"),
    manager: HPCJobManager = Depends(get_job_manager),
):
    """Submits a new HPC image deblurring job with concurrency lock and input validation."""
    # 1. Concurrency Check
    if manager.is_busy():
        active_id = manager.active_job_id or "running process"
        raise HTTPException(
            status_code=409,
            detail=(
                f"HPC engine busy: Job '{active_id}' is currently executing. "
                "Only one HPC job may run at a time to prevent resource contention."
            ),
        )

    # 2. Validate Uploaded Blurry Image
    if not image.filename:
        raise HTTPException(status_code=400, detail="Uploaded image filename is missing.")
    ext = Path(image.filename).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported image extension '{ext}'. Allowed extensions: {sorted(ALLOWED_IMAGE_EXTENSIONS)}",
        )

    blur_bytes = await image.read()
    if len(blur_bytes) == 0:
        raise HTTPException(status_code=400, detail="Uploaded image file is empty.")
    if len(blur_bytes) > MAX_IMAGE_SIZE_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"Image file exceeds maximum allowed size of {MAX_IMAGE_SIZE_BYTES // (1024 * 1024)} MB.",
        )

    # Actual image decoding and dimension validation
    blur_buf = np.frombuffer(blur_bytes, dtype=np.uint8)
    decoded_blur = cv2.imdecode(blur_buf, cv2.IMREAD_COLOR)
    if decoded_blur is None:
        raise HTTPException(status_code=400, detail="Corrupted or invalid image file: OpenCV decoding failed.")
    b_h, b_w = decoded_blur.shape[:2]
    if b_h < MIN_IMAGE_DIMENSION or b_w < MIN_IMAGE_DIMENSION:
        raise HTTPException(
            status_code=400,
            detail=f"Image dimensions ({b_w}x{b_h}) are below minimum requirement ({MIN_IMAGE_DIMENSION}x{MIN_IMAGE_DIMENSION}).",
        )
    if b_h > MAX_IMAGE_DIMENSION or b_w > MAX_IMAGE_DIMENSION:
        raise HTTPException(
            status_code=400,
            detail=f"Image dimensions ({b_w}x{b_h}) exceed maximum allowed dimension ({MAX_IMAGE_DIMENSION}x{MAX_IMAGE_DIMENSION}).",
        )

    # 3. Validate Optional Reference Sharp Image
    sharp_bytes = None
    sharp_filename = None
    if reference_image is not None and reference_image.filename:
        ref_ext = Path(reference_image.filename).suffix.lower()
        if ref_ext not in ALLOWED_IMAGE_EXTENSIONS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported reference image extension '{ref_ext}'. Allowed: {sorted(ALLOWED_IMAGE_EXTENSIONS)}",
            )
        sharp_bytes = await reference_image.read()
        if len(sharp_bytes) > MAX_IMAGE_SIZE_BYTES:
            raise HTTPException(
                status_code=400,
                detail=f"Reference image file exceeds maximum allowed size of {MAX_IMAGE_SIZE_BYTES // (1024 * 1024)} MB.",
            )
        ref_buf = np.frombuffer(sharp_bytes, dtype=np.uint8)
        decoded_sharp = cv2.imdecode(ref_buf, cv2.IMREAD_COLOR)
        if decoded_sharp is None:
            raise HTTPException(status_code=400, detail="Corrupted or invalid reference image file: OpenCV decoding failed.")
        s_h, s_w = decoded_sharp.shape[:2]
        if s_h != b_h or s_w != b_w:
            raise HTTPException(
                status_code=400,
                detail=f"Reference image dimensions ({s_w}x{s_h}) must match blurry image dimensions ({b_w}x{b_h}).",
            )
        sharp_filename = reference_image.filename

    # 4. Validate Device & Execution Parameters against Active Compute Node
    worker_telemetry = manager.get_active_worker_telemetry()
    remote_worker_mode = (torch is None) or bool(os.environ.get("HPC_WORKER_MODE"))

    if worker_telemetry is not None:
        cuda_available = bool(worker_telemetry.get("cuda_available", False))
        max_cores = int(
            worker_telemetry.get("cpu_logical_cores")
            or worker_telemetry.get("max_openmp_threads")
            or 16
        )
        mpi_available = bool(worker_telemetry.get("mpi_supported", False))
    else:
        cuda_available = torch.cuda.is_available() if torch is not None else False
        local_cores = psutil.cpu_count(logical=True) or 2
        # In hub-only remote mode before worker connects, allow up to 16 queued units
        # so jobs can wait for the worker; the worker validates at execution time.
        max_cores = max(local_cores, 16) if remote_worker_mode else local_cores
        mpi_available = True  # Checked by worker / local launcher

    if device == InferenceDevice.CUDA and not cuda_available:
        target_label = "connected compute worker" if worker_telemetry is not None else "this host"
        raise HTTPException(
            status_code=400,
            detail=f"CUDA device requested, but CUDA is not available on {target_label}.",
        )

    if mode == ExecutionMode.SEQUENTIAL:
        processes = 1
        threads = 1
    elif mode == ExecutionMode.OPENMP:
        processes = 1
        if threads > max_cores:
            raise HTTPException(
                status_code=400,
                detail=f"Requested {threads} OpenMP threads exceeds compute node logical cores ({max_cores}).",
            )
    elif mode == ExecutionMode.MPI:
        threads = 1
        if worker_telemetry is not None and not mpi_available:
            raise HTTPException(
                status_code=400,
                detail="MPI mode requested, but MPI runtime/mpi4py is unavailable on the connected worker.",
            )
        if processes > max_cores:
            raise HTTPException(
                status_code=400,
                detail=f"Requested {processes} MPI processes exceeds compute node logical cores ({max_cores}).",
            )
    elif mode == ExecutionMode.HYBRID:
        if worker_telemetry is not None and not mpi_available:
            raise HTTPException(
                status_code=400,
                detail="Hybrid mode requested, but MPI runtime/mpi4py is unavailable on the connected worker.",
            )
        if (processes * threads) > (max_cores * 2):
            raise HTTPException(
                status_code=400,
                detail=f"Requested total worker units ({processes * threads}) excessively exceeds compute node cores ({max_cores}).",
            )

    # 6. Submit Job to Job Manager
    try:
        response = await manager.submit_job(
            blur_bytes=blur_bytes,
            blur_filename=image.filename,
            sharp_bytes=sharp_bytes,
            sharp_filename=sharp_filename,
            mode=mode,
            processes=processes,
            threads=threads,
            device=device,
            scheduler=scheduler,
        )
        return response
    except HPCBusyError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to submit job: {str(e)}")


# ==============================================================================
# Worker Dispatch Endpoints (HPC Distributed Compute Node Interface)
# ==============================================================================

@router.post("/worker/heartbeat")
async def worker_heartbeat(
    payload: WorkerHeartbeatRequest,
    manager: HPCJobManager = Depends(get_job_manager),
):
    """Records live HPC capabilities and liveness from a connected compute worker."""
    manager.record_worker_heartbeat(payload.model_dump())
    return {"status": "ok"}


@router.get("/worker/poll")
async def poll_worker_task(manager: HPCJobManager = Depends(get_job_manager)):
    """Allows a remote HPC compute worker (e.g. WSL2 on Ryzen/GPU) to poll and claim pending jobs."""
    job = manager.get_pending_job_for_worker()
    if not job:
        return {"has_job": False}

    jid = job["job_id"]
    blur_name = Path(job["files"]["input_blur"]).name
    ref_name = Path(job["files"]["reference_sharp"]).name if job.get("has_reference") and job["files"].get("reference_sharp") else None

    return {
        "has_job": True,
        "job_id": jid,
        "mode": job["mode"],
        "processes": job["processes"],
        "threads": job["threads"],
        "device": job["device"],
        "scheduler": job["scheduler"],
        "has_reference": job.get("has_reference", False),
        "input_blur_url": f"/outputs/jobs/{jid}/{blur_name}",
        "reference_sharp_url": f"/outputs/jobs/{jid}/{ref_name}" if ref_name else None,
    }


@router.post("/worker/{job_id}/complete")
async def complete_worker_job(
    job_id: str,
    restored_image: UploadFile = File(...),
    quality_metrics: str = Form(...),
    timing_breakdown: str = Form(...),
    logs: str = Form("[]"),
    image_info: Optional[str] = Form(None),
    manager: HPCJobManager = Depends(get_job_manager),
):
    """Receives restored image and micro-benchmark telemetry from an HPC compute worker."""
    if not is_valid_job_id(job_id):
        raise HTTPException(status_code=404, detail="Invalid job ID format.")
    try:
        metrics_dict = json.loads(quality_metrics)
        timings_dict = json.loads(timing_breakdown)
        logs_list = json.loads(logs)
        info_dict = json.loads(image_info) if image_info else None
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {e}")

    restored_bytes = await restored_image.read()
    try:
        manager.complete_job_from_worker(
            job_id=job_id,
            restored_bytes=restored_bytes,
            quality_metrics=metrics_dict,
            timing_breakdown=timings_dict,
            logs=logs_list,
            image_info=info_dict,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "ok", "job_id": job_id}


@router.post("/worker/{job_id}/fail")
async def fail_worker_job(
    job_id: str,
    error: str = Form(...),
    manager: HPCJobManager = Depends(get_job_manager),
):
    """Receives error notification from an HPC compute worker."""
    if not is_valid_job_id(job_id):
        raise HTTPException(status_code=404, detail="Invalid job ID format.")
    manager.fail_job_from_worker(job_id, error)
    return {"status": "failed_recorded", "job_id": job_id}


@router.get("/{job_id}", response_model=JobStatusResponse)
async def get_job_status(job_id: str, manager: HPCJobManager = Depends(get_job_manager)):
    """Polls execution status, pipeline stage, elapsed wall time, and logs for a job."""
    if not is_valid_job_id(job_id):
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
    job = manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")

    return JobStatusResponse(
        job_id=job["job_id"],
        status=JobStatus(job["status"]),
        stage=JobStage(job.get("stage", JobStage.QUEUED.value)),
        elapsed_seconds=job.get("elapsed_seconds", 0.0),
        submitted_at=job["submitted_at"],
        started_at=job.get("started_at"),
        completed_at=job.get("completed_at"),
        logs=job.get("logs", []),
        error=job.get("error"),
    )


@router.get("/{job_id}/result", response_model=JobResultResponse)
async def get_job_result(job_id: str, manager: HPCJobManager = Depends(get_job_manager)):
    """Retrieves full image metrics, timing breakdown, and download URLs for a completed job."""
    if not is_valid_job_id(job_id):
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
    job = manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")

    if job["status"] != JobStatus.COMPLETED.value:
        raise HTTPException(
            status_code=400,
            detail=f"Job '{job_id}' is not completed yet (current status: '{job['status']}').",
        )

    out_file = Path(job["files"]["restored_deblur"]).resolve()
    if not out_file.is_relative_to(manager.jobs_dir.resolve()) or not out_file.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Restored output file is missing for completed job '{job_id}'.",
        )

    # Build URLs with actual file extensions from disk
    input_blur_name = Path(job["files"]["input_blur"]).name
    ref_sharp_name = Path(job["files"]["reference_sharp"]).name if job.get("has_reference") and job["files"].get("reference_sharp") else None

    urls = ImageUrlsResponse(
        input_blurred=f"/outputs/jobs/{job_id}/{input_blur_name}",
        reference_sharp=f"/outputs/jobs/{job_id}/{ref_sharp_name}" if ref_sharp_name else None,
        restored_deblurred=f"/outputs/jobs/{job_id}/restored_deblur.png",
        download_url=f"/api/jobs/{job_id}/download",
    )

    cfg = JobConfigurationResponse(
        mode=ExecutionMode(job["mode"]),
        processes=job["processes"],
        threads=job["threads"],
        total_workers=job["total_workers"],
        device=InferenceDevice(job["device"]),
        scheduler=SchedulerType(job["scheduler"]),
    )

    img_info = ImageMetadataResponse(**job["image_info"])
    quality = QualityMetricsResponse(**job["quality_metrics"])
    timings = TimingBreakdownResponse(**job["timing_breakdown"])

    return JobResultResponse(
        job_id=job["job_id"],
        status=JobStatus(job["status"]),
        configuration=cfg,
        image_info=img_info,
        urls=urls,
        quality_metrics=quality,
        timing_breakdown=timings,
    )


@router.get("/{job_id}/download")
async def download_restored_image(job_id: str, manager: HPCJobManager = Depends(get_job_manager)):
    """Directly streams the restored deblurred image as an attachment."""
    if not is_valid_job_id(job_id):
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
    job = manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")

    out_file = Path(job["files"]["restored_deblur"]).resolve()
    if not out_file.is_relative_to(manager.jobs_dir.resolve()) or not out_file.exists():
        raise HTTPException(status_code=404, detail=f"Restored image file not found for job '{job_id}'.")

    return FileResponse(
        str(out_file),
        media_type="image/png",
        filename=f"deblurred_{job_id}.png",
    )


@router.get("", response_model=List[JobStatusResponse])
async def list_recent_jobs(
    limit: int = Query(20, ge=1, le=100),
    manager: HPCJobManager = Depends(get_job_manager),
):
    """Returns the most recent jobs with status and elapsed timings."""
    jobs = manager.list_jobs(limit=limit)
    return [
        JobStatusResponse(
            job_id=j["job_id"],
            status=JobStatus(j["status"]),
            stage=JobStage(j.get("stage", JobStage.QUEUED.value)),
            elapsed_seconds=j.get("elapsed_seconds", 0.0),
            submitted_at=j["submitted_at"],
            started_at=j.get("started_at"),
            completed_at=j.get("completed_at"),
            logs=j.get("logs", []),
            error=j.get("error"),
        )
        for j in jobs
    ]
