"""Pydantic schemas and request/response models for the HPC Image Deblurring API."""

import os
from enum import Enum
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, field_validator, model_validator


class ExecutionMode(str, Enum):
    SEQUENTIAL = "sequential"
    OPENMP = "openmp"
    MPI = "mpi"
    HYBRID = "hybrid"


class InferenceDevice(str, Enum):
    CPU = "cpu"
    CUDA = "cuda"


class SchedulerType(str, Enum):
    STATIC = "static"
    DYNAMIC = "dynamic"


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class JobStage(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    PREPROCESSING = "preprocessing"
    MODEL_INFERENCE = "model_inference"
    POSTPROCESSING = "postprocessing"
    METRICS_EVALUATION = "metrics_evaluation"
    COMPLETED = "completed"
    FAILED = "failed"


# --- Validation Constants ---
MAX_IMAGE_SIZE_BYTES = 25 * 1024 * 1024  # 25 MB limit
ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
MIN_IMAGE_DIMENSION = 64
MAX_IMAGE_DIMENSION = 4096


class JobSubmissionResponse(BaseModel):
    job_id: str
    status: JobStatus = JobStatus.QUEUED
    mode: ExecutionMode
    processes: int
    threads: int
    device: InferenceDevice
    submitted_at: str
    message: str


class JobStatusResponse(BaseModel):
    job_id: str
    status: JobStatus
    stage: JobStage
    elapsed_seconds: float
    submitted_at: str
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    logs: List[str] = Field(default_factory=list)
    error: Optional[str] = None


class QualityMetricsResponse(BaseModel):
    reference_available: bool = False
    psnr_db: Optional[float] = None
    ssim: Optional[float] = None
    note: Optional[str] = None


class TimingBreakdownResponse(BaseModel):
    preprocessing_ms: float
    inference_ms: float
    postprocessing_ms: float
    metric_calculation_ms: float
    total_compute_ms: float
    total_wall_time_s: float


class ImageMetadataResponse(BaseModel):
    original_height: int
    original_width: int
    padded_height: int
    padded_width: int
    channels: int


class ImageUrlsResponse(BaseModel):
    input_blurred: str
    reference_sharp: Optional[str] = None
    restored_deblurred: Optional[str] = None
    download_url: Optional[str] = None


class JobConfigurationResponse(BaseModel):
    mode: ExecutionMode
    processes: int
    threads: int
    total_workers: int
    device: InferenceDevice
    scheduler: SchedulerType


class JobResultResponse(BaseModel):
    job_id: str
    status: JobStatus
    configuration: JobConfigurationResponse
    image_info: ImageMetadataResponse
    urls: ImageUrlsResponse
    quality_metrics: QualityMetricsResponse
    timing_breakdown: TimingBreakdownResponse


class HealthResponse(BaseModel):
    status: str
    version: str
    timestamp: str
    hpc_engine_ready: bool
    active_job_id: Optional[str] = None


class CPUSystemInfo(BaseModel):
    model: str
    physical_cores: int
    logical_cores: int
    current_usage_percent: float


class MemorySystemInfo(BaseModel):
    total_gb: float
    available_gb: float
    used_percent: float


class GPUSystemInfo(BaseModel):
    available: bool
    device_name: Optional[str] = None
    total_vram_mb: Optional[float] = None
    allocated_vram_mb: Optional[float] = None
    reserved_vram_mb: Optional[float] = None
    cuda_version: Optional[str] = None


class HPCSystemInfo(BaseModel):
    openmp_supported: bool
    max_openmp_threads: int
    mpi_supported: bool
    mpi_vendor: str
    cpp_extension_loaded: bool
    model_checkpoint_available: bool


class SystemInfoResponse(BaseModel):
    cpu: CPUSystemInfo
    memory: MemorySystemInfo
    gpu: GPUSystemInfo
    hpc: HPCSystemInfo
    os_name: str


class BenchmarkConfigRecord(BaseModel):
    mode: str
    processes: int
    threads: int
    total_workers: int
    device: str
    total_images: int
    wall_clock_time_s: float
    max_rank_time_s: float
    throughput_imgs_per_s: float
    mean_psnr_db: float
    mean_ssim: float
    mean_pre_ms: float
    mean_inf_ms: float
    mean_post_ms: float
    mean_metric_ms: float
    speedup: float = 1.0
    parallel_efficiency_percent: float = 100.0



class BenchmarkSummaryResponse(BaseModel):
    timestamp: str
    dataset_name: str
    total_configurations: int
    image_count: int
    configurations: List[BenchmarkConfigRecord]
