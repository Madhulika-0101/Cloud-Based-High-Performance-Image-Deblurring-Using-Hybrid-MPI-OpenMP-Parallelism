"""HPC Job Management Engine with Cross-Process Concurrency Guard and Async Execution."""

import os
import sys
import re
import time
import json
import uuid
import math
import asyncio
from datetime import datetime, timezone
from typing import Dict, Any, Optional, List, Tuple
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

import cv2
import numpy as np
try:
    import torch
except ImportError:
    torch = None
import filelock

JOB_ID_REGEX = re.compile(r"^job_\d{8}_\d{6}_[a-zA-Z0-9]+$")


def is_valid_job_id(job_id: str) -> bool:
    """Validates that a job ID follows the strict job_{timestamp}_{hex} format to prevent path traversal."""
    return bool(JOB_ID_REGEX.match(job_id))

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
)
try:
    from src.inference.model_loader import load_nafnet_model
    from src.inference.inference_engine import DeblurInferenceEngine
    import deblur_kernels
    HPC_LOCAL_ENGINE_AVAILABLE = True
except ImportError:
    load_nafnet_model = None
    DeblurInferenceEngine = None
    deblur_kernels = None
    HPC_LOCAL_ENGINE_AVAILABLE = False


class HPCBusyError(Exception):
    """Raised when an HPC job cannot start because the engine is currently busy."""
    pass


class HPCJobManager:
    """Manages HPC Deblurring job lifecycle with cross-process locking and execution tracking."""

    def __init__(self, base_output_dir: str = "outputs"):
        self.base_output_dir = Path(base_output_dir)
        self.jobs_dir = self.base_output_dir / "jobs"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)

        self.lock_file_path = self.base_output_dir / "hpc_execution.lock"
        self._submit_lock = asyncio.Lock()
        self._async_lock = asyncio.Lock()
        self._cross_process_lock = filelock.FileLock(str(self.lock_file_path), timeout=0.05)

        # In-memory job state cache
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._active_job_id: Optional[str] = None

        # Remote compute worker heartbeat & capability cache
        self._worker_telemetry: Optional[Dict[str, Any]] = None
        self._worker_last_seen: Optional[float] = None
        self._worker_last_seen_iso: Optional[str] = None

        # Model cache to avoid reloading weights repeatedly
        self._models: Dict[str, Any] = {}

        # Load existing jobs from disk
        self._load_persisted_jobs()

    def _load_persisted_jobs(self):
        """Discovers existing jobs from disk on manager startup, recovering interrupted jobs."""
        if not self.jobs_dir.exists():
            return
        for job_folder in self.jobs_dir.iterdir():
            if job_folder.is_dir() and is_valid_job_id(job_folder.name):
                meta_file = job_folder / "job_meta.json"
                if meta_file.exists():
                    try:
                        with open(meta_file, "r", encoding="utf-8") as f:
                            data = json.load(f)
                            # Recover any running jobs that were interrupted by an unexpected server restart.
                            # Queued jobs are preserved so connected HPC workers can claim them.
                            if data.get("status") == JobStatus.RUNNING.value:
                                data["status"] = JobStatus.FAILED.value
                                data["stage"] = JobStage.FAILED.value
                                data["error"] = "Job was interrupted by server restart or process termination."
                                data["completed_at"] = datetime.now(timezone.utc).isoformat()
                                if "logs" in data and isinstance(data["logs"], list):
                                    data["logs"].append("[ERROR] Job interrupted by server restart.")
                                with open(meta_file, "w", encoding="utf-8") as fw:
                                    json.dump(data, fw, indent=2)
                            self._jobs[data["job_id"]] = data
                    except Exception:
                        pass

    @property
    def active_job_id(self) -> Optional[str]:
        return self._active_job_id

    def _recover_stale_worker_jobs(self, stale_timeout_s: float = 120.0):
        """Fails remote-dispatched running jobs if the worker disconnected beyond stale_timeout_s."""
        if HPC_LOCAL_ENGINE_AVAILABLE and not os.environ.get("HPC_WORKER_MODE"):
            return
        now = time.time()
        worker_online = (
            self._worker_last_seen is not None and (now - self._worker_last_seen) <= 15.0
        )
        if worker_online:
            return
        for jid, job in list(self._jobs.items()):
            if job.get("status") == JobStatus.RUNNING.value and job.get("started_at"):
                try:
                    started_dt = datetime.fromisoformat(job["started_at"])
                    age_s = (datetime.now(timezone.utc) - started_dt).total_seconds()
                    if age_s > stale_timeout_s:
                        job["status"] = JobStatus.FAILED.value
                        job["stage"] = JobStage.FAILED.value
                        job["error"] = (
                            f"Compute worker disconnected or timed out after {age_s:.0f}s "
                            "without completing the job."
                        )
                        job["completed_at"] = datetime.now(timezone.utc).isoformat()
                        ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
                        job["logs"].append(f"[{ts}] [ERROR] {job['error']}")
                        self._persist_job(job)
                        if self._active_job_id == jid:
                            self._active_job_id = None
                except Exception:
                    pass

    def is_busy(self, stale_running_timeout_s: float = 120.0) -> bool:
        """Checks if an HPC job is currently queued or running."""
        self._recover_stale_worker_jobs(stale_timeout_s=stale_running_timeout_s)
        if self._active_job_id is not None:
            return True
        for job in self._jobs.values():
            if job.get("status") in (JobStatus.QUEUED.value, JobStatus.RUNNING.value):
                return True
        try:
            # Test if lock can be acquired briefly
            with self._cross_process_lock.acquire(timeout=0.01):
                return False
        except filelock.Timeout:
            # Lock is genuinely held by another process/task — engine is busy.
            return True
        except Exception:
            # Any other error (permissions, OS error, etc.) — assume not busy so
            # submissions are not permanently blocked by infrastructure issues.
            return False

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves job state from memory or disk with path traversal guard."""
        if not is_valid_job_id(job_id):
            return None
        if job_id in self._jobs:
            return self._jobs[job_id]
        job_folder = (self.jobs_dir / job_id).resolve()
        if not job_folder.is_relative_to(self.jobs_dir.resolve()):
            return None
        meta_file = job_folder / "job_meta.json"
        if meta_file.exists():
            try:
                with open(meta_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self._jobs[job_id] = data
                    return data
            except Exception:
                return None
        return None

    def list_jobs(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Returns the most recent jobs ordered by submission time descending."""
        all_jobs = list(self._jobs.values())
        all_jobs.sort(key=lambda j: j.get("submitted_at", ""), reverse=True)
        return all_jobs[:limit]

    def _get_model(self, device: str = "cpu"):
        """Cached model retrieval."""
        if not HPC_LOCAL_ENGINE_AVAILABLE:
            raise RuntimeError(
                "Local NAFNet inference engine is not available on this host. "
                "Inference is dispatched to connected compute workers."
            )
        if device not in self._models:
            checkpoint = PROJECT_ROOT / "weights" / "NAFNet-GoPro-width32.pth"
            if not checkpoint.exists():
                raise FileNotFoundError(f"Model checkpoint not found at: {checkpoint}")
            self._models[device] = load_nafnet_model(str(checkpoint), width=32, device=device)
        return self._models[device]

    def _persist_job(self, job_data: Dict[str, Any]):
        """Persists job metadata to disk."""
        job_id = job_data["job_id"]
        job_folder = self.jobs_dir / job_id
        job_folder.mkdir(parents=True, exist_ok=True)
        meta_file = job_folder / "job_meta.json"
        with open(meta_file, "w", encoding="utf-8") as f:
            json.dump(job_data, f, indent=2)

    async def submit_job(
        self,
        blur_bytes: bytes,
        blur_filename: str,
        sharp_bytes: Optional[bytes] = None,
        sharp_filename: Optional[str] = None,
        mode: ExecutionMode = ExecutionMode.SEQUENTIAL,
        processes: int = 1,
        threads: int = 1,
        device: InferenceDevice = InferenceDevice.CPU,
        scheduler: SchedulerType = SchedulerType.STATIC,
    ) -> JobSubmissionResponse:
        """Validates and queues an HPC deblurring job, ensuring single-active execution."""
        async with self._submit_lock:
            # Check concurrency lock atomically before registering a new job
            if self.is_busy():
                current_id = self._active_job_id or "another process"
                raise HPCBusyError(
                    f"HPC engine busy: Job '{current_id}' is currently executing. "
                    "Only one HPC job may run at a time to prevent resource contention."
                )

            # Generate unique job ID
            timestamp_str = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            unique_suffix = uuid.uuid4().hex[:6]
            job_id = f"job_{timestamp_str}_{unique_suffix}"
            job_dir = self.jobs_dir / job_id
            job_dir.mkdir(parents=True, exist_ok=True)

            # Save uploaded blurry image
            blur_ext = Path(blur_filename).suffix.lower() or ".png"
            input_blur_path = job_dir / f"input_blur{blur_ext}"
            with open(input_blur_path, "wb") as f:
                f.write(blur_bytes)

            # Save optional reference sharp image
            reference_sharp_path = None
            has_reference = False
            if sharp_bytes and len(sharp_bytes) > 0:
                sharp_ext = Path(sharp_filename).suffix.lower() or ".png"
                reference_sharp_path = job_dir / f"reference_sharp{sharp_ext}"
                with open(reference_sharp_path, "wb") as f:
                    f.write(sharp_bytes)
                has_reference = True

            submitted_at = datetime.now(timezone.utc).isoformat()

            job_data: Dict[str, Any] = {
                "job_id": job_id,
                "status": JobStatus.QUEUED.value,
                "stage": JobStage.QUEUED.value,
                "mode": mode.value,
                "processes": processes,
                "threads": threads,
                "total_workers": processes * threads,
                "device": device.value,
                "scheduler": scheduler.value,
                "submitted_at": submitted_at,
                "started_at": None,
                "completed_at": None,
                "elapsed_seconds": 0.0,
                "logs": [f"[{submitted_at}] Job submitted and queued."],
                "has_reference": has_reference,
                "files": {
                    "input_blur": str(input_blur_path),
                    "reference_sharp": str(reference_sharp_path) if reference_sharp_path else None,
                    "restored_deblur": str(job_dir / "restored_deblur.png"),
                },
                "image_info": None,
                "quality_metrics": None,
                "timing_breakdown": None,
                "error": None,
            }

            self._jobs[job_id] = job_data
            self._persist_job(job_data)

            # If local inference engine is available and not in remote worker mode, execute locally
            if HPC_LOCAL_ENGINE_AVAILABLE and not os.environ.get("HPC_WORKER_MODE"):
                self._active_job_id = job_id
                asyncio.create_task(self._execute_job_task(job_id))
            else:
                job_data["logs"].append(f"[{submitted_at}] Job queued in cloud hub, awaiting HPC compute worker...")
                self._persist_job(job_data)

            return JobSubmissionResponse(
                job_id=job_id,
                status=JobStatus.QUEUED,
                mode=mode,
                processes=processes,
                threads=threads,
                device=device,
                submitted_at=submitted_at,
                message="Job accepted and queued for execution.",
            )

    async def _execute_job_task(self, job_id: str):
        """Asynchronously executes the HPC job with cross-process and asyncio locking."""
        async with self._async_lock:
            try:
                self._cross_process_lock.acquire(timeout=0.1)
            except filelock.Timeout:
                job_data = self._jobs[job_id]
                job_data["status"] = JobStatus.FAILED.value
                job_data["stage"] = JobStage.FAILED.value
                job_data["error"] = "HPC engine lock contention detected across processes."
                self._persist_job(job_data)
                self._active_job_id = None
                return

            self._active_job_id = job_id
            job_data = self._jobs[job_id]
            job_data["status"] = JobStatus.RUNNING.value
            job_data["started_at"] = datetime.now(timezone.utc).isoformat()
            self._persist_job(job_data)

            try:
                # Run the actual compute workload in a worker thread so event loop remains free
                await asyncio.to_thread(self._run_compute_pipeline, job_id)
            except Exception as e:
                job_data["status"] = JobStatus.FAILED.value
                job_data["stage"] = JobStage.FAILED.value
                job_data["error"] = str(e)
                job_data["logs"].append(f"[ERROR] Pipeline failed: {str(e)}")
            finally:
                job_data["completed_at"] = datetime.now(timezone.utc).isoformat()
                self._persist_job(job_data)
                self._active_job_id = None
                try:
                    self._cross_process_lock.release()
                except Exception:
                    pass

    def _run_compute_pipeline(self, job_id: str):
        """Synchronous compute runner executing the exact HPC pipeline."""
        job_data = self._jobs[job_id]
        t_start = time.perf_counter()

        def log(msg: str):
            ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
            entry = f"[{ts}] {msg}"
            job_data["logs"].append(entry)
            job_data["elapsed_seconds"] = round(time.perf_counter() - t_start, 2)
            self._persist_job(job_data)

        # 1. Load image files
        input_blur_path = job_data["files"]["input_blur"]
        blur_bgr = cv2.imread(input_blur_path)
        if blur_bgr is None:
            raise ValueError(f"Could not decode blurred input image: {input_blur_path}")
        blur_rgb = cv2.cvtColor(blur_bgr, cv2.COLOR_BGR2RGB)
        orig_H, orig_W, C = blur_rgb.shape

        pad_H = int(math.ceil(orig_H / 64.0)) * 64
        pad_W = int(math.ceil(orig_W / 64.0)) * 64

        job_data["image_info"] = {
            "original_height": orig_H,
            "original_width": orig_W,
            "padded_height": pad_H,
            "padded_width": pad_W,
            "channels": C,
        }

        # Check reference sharp image
        sharp_rgb = None
        if job_data["has_reference"] and job_data["files"]["reference_sharp"]:
            sharp_bgr = cv2.imread(job_data["files"]["reference_sharp"])
            if sharp_bgr is not None:
                sharp_rgb = cv2.cvtColor(sharp_bgr, cv2.COLOR_BGR2RGB)
                if sharp_rgb.shape != blur_rgb.shape:
                    log(f"Warning: Reference image dimensions {sharp_rgb.shape} differ from blur {blur_rgb.shape}. PSNR/SSIM evaluation disabled.")
                    sharp_rgb = None

        log(f"Input image loaded: {orig_W}x{orig_H} (padded to {pad_W}x{pad_H}).")

        # 2. Configure OpenMP threads (pass per-kernel rather than mutating global libgomp)
        threads = job_data["threads"]
        mode = job_data["mode"]
        if mode in ["sequential", "mpi"]:
            threads = 1
        if job_data["device"] == "cpu" and torch is not None and torch.get_num_threads() != 1:
            torch.set_num_threads(1)
        log(f"Configured OpenMP with {threads} thread(s). Device: {job_data['device']}.")

        # 3. Model acquisition
        log("Loading / acquiring NAFNet model...")
        model = self._get_model(device=job_data["device"])
        engine = DeblurInferenceEngine(model, device=job_data["device"], threads=threads)

        # 4. Execute Pipeline
        job_data["stage"] = JobStage.PREPROCESSING.value
        log("Executing C++ OpenMP preprocessing kernels (normalize, HWC->CHW, reflect padding)...")

        # Use dummy sharp if reference is not available to maintain standard engine call
        dummy_sharp = sharp_rgb if sharp_rgb is not None else np.zeros_like(blur_rgb)

        job_data["stage"] = JobStage.MODEL_INFERENCE.value
        log(f"Executing NAFNet forward pass on {job_data['device'].upper()}...")

        # Process image through existing engine
        deblurred_rgb, timings = engine.process_image(blur_rgb, dummy_sharp, threads=threads)

        job_data["stage"] = JobStage.POSTPROCESSING.value
        log("Executing C++ OpenMP postprocessing kernels (crop, CHW->HWC, denormalize)...")

        # Save restored image
        out_path = job_data["files"]["restored_deblur"]
        deblurred_bgr = cv2.cvtColor(deblurred_rgb, cv2.COLOR_RGB2BGR)
        cv2.imwrite(out_path, deblurred_bgr)
        log(f"Restored deblurred image saved to: {out_path}")

        # 5. Quality Metrics Evaluation
        job_data["stage"] = JobStage.METRICS_EVALUATION.value
        if sharp_rgb is not None:
            log("Evaluating perceptual quality metrics (OpenMP PSNR and SSIM) against sharp reference...")
            psnr_val = round(timings["psnr"], 2)
            ssim_val = round(timings["ssim"], 4)
            quality_metrics = {
                "reference_available": True,
                "psnr_db": psnr_val,
                "ssim": ssim_val,
                "note": f"Evaluated against reference image using C++ OpenMP kernels with {threads} threads.",
            }
            log(f"Metrics evaluated: PSNR = {psnr_val} dB, SSIM = {ssim_val}")
        else:
            log("Ground truth reference image not provided; PSNR and SSIM are unavailable.")
            quality_metrics = {
                "reference_available": False,
                "psnr_db": None,
                "ssim": None,
                "note": "Reference image unavailable — PSNR and SSIM cannot be calculated for arbitrary uploaded images.",
            }
            timings["metric_ms"] = 0.0

        t_end = time.perf_counter()
        total_wall_s = round(t_end - t_start, 2)

        timing_breakdown = {
            "preprocessing_ms": round(timings["pre_ms"], 2),
            "inference_ms": round(timings["inf_ms"], 2),
            "postprocessing_ms": round(timings["post_ms"], 2),
            "metric_calculation_ms": round(timings["metric_ms"], 2),
            "total_compute_ms": round(timings["total_ms"], 2),
            "total_wall_time_s": total_wall_s,
        }

        job_data["quality_metrics"] = quality_metrics
        job_data["timing_breakdown"] = timing_breakdown
        job_data["status"] = JobStatus.COMPLETED.value
        job_data["stage"] = JobStage.COMPLETED.value
        job_data["elapsed_seconds"] = total_wall_s
        log(f"Job completed successfully in {total_wall_s}s. Compute time: {timing_breakdown['total_compute_ms']:.1f}ms.")

    def get_pending_job_for_worker(self) -> Optional[Dict[str, Any]]:
        """Finds the next queued job for a remote HPC compute worker to process."""
        self._recover_stale_worker_jobs()
        if self._active_job_id is not None:
            return None
        for existing in self._jobs.values():
            if existing.get("status") == JobStatus.RUNNING.value:
                return None
        for jid, job in self._jobs.items():
            if job.get("status") == JobStatus.QUEUED.value:
                prev_status = job.get("status")
                prev_stage = job.get("stage")
                prev_started_at = job.get("started_at")
                try:
                    job["status"] = JobStatus.RUNNING.value
                    job["stage"] = JobStage.PREPROCESSING.value
                    job["started_at"] = datetime.now(timezone.utc).isoformat()
                    ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
                    job["logs"].append(f"[{ts}] Dispatched to connected HPC compute worker.")
                    self._active_job_id = jid
                    self._persist_job(job)
                    return job
                except Exception:
                    job["status"] = prev_status
                    job["stage"] = prev_stage
                    job["started_at"] = prev_started_at
                    self._active_job_id = None
                    raise
        return None

    def complete_job_from_worker(
        self,
        job_id: str,
        restored_bytes: bytes,
        quality_metrics: Dict[str, Any],
        timing_breakdown: Dict[str, Any],
        logs: List[str],
        image_info: Optional[Dict[str, Any]] = None,
    ):
        """Finalizes a job executed by a remote HPC compute worker."""
        job_data = self.get_job(job_id)
        if not job_data:
            raise KeyError(f"Job '{job_id}' not found.")
        if not restored_bytes:
            raise ValueError("Uploaded restored image is empty.")
        decoded = cv2.imdecode(np.frombuffer(restored_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        if decoded is None:
            raise ValueError("Uploaded restored image could not be decoded.")

        # Save restored image
        out_path = Path(job_data["files"]["restored_deblur"])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "wb") as f:
            f.write(restored_bytes)

        if image_info:
            job_data["image_info"] = image_info
        job_data["quality_metrics"] = quality_metrics
        job_data["timing_breakdown"] = timing_breakdown
        if logs:
            job_data["logs"].extend(logs)
        now_iso = datetime.now(timezone.utc).isoformat()
        job_data["completed_at"] = now_iso
        job_data["status"] = JobStatus.COMPLETED.value
        job_data["stage"] = JobStage.COMPLETED.value
        job_data["elapsed_seconds"] = timing_breakdown.get("total_wall_time_s", 0.0)
        ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
        job_data["logs"].append(f"[{ts}] Completed by remote HPC worker in {job_data['elapsed_seconds']}s.")
        self._persist_job(job_data)
        self._active_job_id = None

    def record_worker_heartbeat(self, telemetry: Dict[str, Any]):
        """Records capabilities and liveness timestamp from a connected compute worker."""
        self._worker_telemetry = dict(telemetry)
        self._worker_last_seen = time.time()
        self._worker_last_seen_iso = datetime.now(timezone.utc).isoformat()

    def get_active_worker_telemetry(self, max_age_s: float = 15.0) -> Optional[Dict[str, Any]]:
        """Returns the latest worker capability telemetry if seen within max_age_s."""
        if self._worker_telemetry is None or self._worker_last_seen is None:
            return None
        if (time.time() - self._worker_last_seen) > max_age_s:
            return None
        return self._worker_telemetry

    def get_worker_status(self, max_age_s: float = 15.0) -> Dict[str, Any]:
        """Returns worker liveness metadata and telemetry (even if currently offline)."""
        if self._worker_last_seen is None:
            return {
                "online": False,
                "last_heartbeat_at": None,
                "last_heartbeat_age_s": None,
                "telemetry": None,
            }
        age_s = max(0.0, round(time.time() - self._worker_last_seen, 1))
        online = age_s <= max_age_s
        return {
            "online": online,
            "last_heartbeat_at": self._worker_last_seen_iso,
            "last_heartbeat_age_s": age_s,
            "telemetry": self._worker_telemetry if online else None,
        }

    def fail_job_from_worker(self, job_id: str, error_message: str):
        """Marks a job failed from worker error."""
        job_data = self.get_job(job_id)
        if not job_data:
            return
        job_data["status"] = JobStatus.FAILED.value
        job_data["stage"] = JobStage.FAILED.value
        job_data["error"] = error_message
        now_iso = datetime.now(timezone.utc).isoformat()
        job_data["completed_at"] = now_iso
        ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
        job_data["logs"].append(f"[{ts}] [ERROR] Worker failed: {error_message}")
        self._persist_job(job_data)
        self._active_job_id = None
