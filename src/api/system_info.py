"""System telemetry and hardware capability inspection for HPC Deblurring."""

import os
import shutil
import socket
import platform
from pathlib import Path
from typing import Optional, Dict, Any
import psutil

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

try:
    import torch
except ImportError:
    torch = None

from src.api.schemas import (
    SystemInfoResponse,
    CPUSystemInfo,
    MemorySystemInfo,
    DiskSystemInfo,
    GPUSystemInfo,
    HPCSystemInfo,
    ApiHubSystemInfo,
    WorkerSystemInfo,
)


def _detect_host_cpu() -> CPUSystemInfo:
    cpu_model = platform.processor() or "Unknown CPU"
    if platform.system() == "Windows":
        cpu_model = os.environ.get("PROCESSOR_IDENTIFIER", cpu_model)
    elif os.path.exists("/proc/cpuinfo"):
        try:
            with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
                for line in f:
                    if "model name" in line:
                        cpu_model = line.split(":", 1)[1].strip()
                        break
        except Exception:
            pass

    physical_cores = psutil.cpu_count(logical=False) or 1
    logical_cores = psutil.cpu_count(logical=True) or 1
    cpu_usage = psutil.cpu_percent(interval=None)
    return CPUSystemInfo(
        model=cpu_model,
        physical_cores=physical_cores,
        logical_cores=logical_cores,
        current_usage_percent=float(cpu_usage),
    )


def _detect_host_memory() -> MemorySystemInfo:
    mem = psutil.virtual_memory()
    return MemorySystemInfo(
        total_gb=round(mem.total / (1024**3), 2),
        available_gb=round(mem.available / (1024**3), 2),
        used_percent=round(mem.percent, 1),
    )


def _detect_host_disk() -> DiskSystemInfo:
    disk_path = os.path.abspath(os.sep)
    du = psutil.disk_usage(disk_path)
    return DiskSystemInfo(
        total_gb=round(du.total / (1024**3), 2),
        free_gb=round(du.free / (1024**3), 2),
        used_percent=round(du.percent, 1),
    )


def _detect_host_gpu() -> GPUSystemInfo:
    gpu_available = torch.cuda.is_available() if torch is not None else False
    device_name = None
    total_vram_mb = None
    alloc_vram_mb = None
    res_vram_mb = None
    cuda_ver = None

    if gpu_available:
        try:
            device_name = torch.cuda.get_device_name(0)
            props = torch.cuda.get_device_properties(0)
            total_vram_mb = round(props.total_memory / (1024**2), 1)
            alloc_vram_mb = round(torch.cuda.memory_allocated(0) / (1024**2), 1)
            res_vram_mb = round(torch.cuda.memory_reserved(0) / (1024**2), 1)
            cuda_ver = torch.version.cuda or "N/A"
        except Exception:
            pass

    return GPUSystemInfo(
        available=gpu_available,
        device_name=device_name,
        total_vram_mb=total_vram_mb,
        allocated_vram_mb=alloc_vram_mb,
        reserved_vram_mb=res_vram_mb,
        cuda_version=cuda_ver,
    )


def get_system_telemetry(
    worker_telemetry: Optional[Dict[str, Any]] = None,
    worker_status: Optional[Dict[str, Any]] = None,
) -> SystemInfoResponse:
    """Collects separated EC2 API hub telemetry and connected compute worker telemetry."""
    cpu_info = _detect_host_cpu()
    mem_info = _detect_host_memory()
    disk_info = _detect_host_disk()
    gpu_info = _detect_host_gpu()

    host_cpp_ok = False
    try:
        import deblur_kernels  # noqa: F401
        host_cpp_ok = True
    except Exception:
        host_cpp_ok = False

    host_mpi_ok = False
    host_mpi_vendor = "Unavailable"
    try:
        from mpi4py import MPI
        if shutil.which("mpirun") or shutil.which("mpiexec"):
            host_mpi_ok = True
            host_mpi_vendor = MPI.Get_library_version()[:60]
    except Exception:
        pass

    host_checkpoint_exists = (PROJECT_ROOT / "weights" / "NAFNet-GoPro-width32.pth").exists()
    hub_only = bool(os.environ.get("HPC_WORKER_MODE")) or (not host_cpp_ok and not host_checkpoint_exists)
    host_os = f"{platform.system()} {platform.release()}"

    api_hub_info = ApiHubSystemInfo(
        role="api_hub",
        hostname=socket.gethostname(),
        os_name=host_os,
        api_status="healthy",
        cpu=cpu_info,
        memory=mem_info,
        disk=disk_info,
        openmp_supported=host_cpp_ok,
        mpi_supported=host_mpi_ok,
        cpp_extension_loaded=host_cpp_ok,
        cuda_available=gpu_info.available,
        note=(
            "Lightweight API & storage hub; compute jobs dispatch to WSL2 worker."
            if hub_only
            else "Local host with native compute extensions available."
        ),
    )

    # Resolve worker telemetry (either passed directly or via worker_status bundle)
    if worker_status is not None and worker_telemetry is None:
        if worker_status.get("online"):
            worker_telemetry = worker_status.get("telemetry")

    last_hb_at = worker_status.get("last_heartbeat_at") if worker_status else None
    last_hb_age = worker_status.get("last_heartbeat_age_s") if worker_status else None

    if worker_telemetry is not None:
        w_cpp = bool(worker_telemetry.get("cpp_extension_loaded", False))
        w_omp = bool(worker_telemetry.get("openmp_supported", False))
        w_threads = int(worker_telemetry.get("max_openmp_threads", cpu_info.logical_cores))
        w_mpi = bool(worker_telemetry.get("mpi_supported", False))
        w_mpi_vendor = str(worker_telemetry.get("mpi_vendor", "Unavailable"))
        w_ckpt = bool(worker_telemetry.get("model_checkpoint_available", False))
        w_host = worker_telemetry.get("hostname")
        w_os = worker_telemetry.get("os_name")
        w_cuda = bool(worker_telemetry.get("cuda_available", False))
        w_gpu_name = worker_telemetry.get("gpu_name")
        w_dev_type = worker_telemetry.get("device_type") or ("CUDA GPU" if w_cuda else "CPU")

        w_cpu = None
        if worker_telemetry.get("cpu_logical_cores") is not None:
            w_cpu = CPUSystemInfo(
                model=worker_telemetry.get("cpu_model") or "Detected on worker",
                physical_cores=int(worker_telemetry.get("cpu_physical_cores") or 1),
                logical_cores=int(worker_telemetry.get("cpu_logical_cores") or w_threads),
                current_usage_percent=float(worker_telemetry.get("cpu_usage_percent") or 0.0),
            )

        w_mem = None
        if worker_telemetry.get("memory_total_gb") is not None:
            w_mem = MemorySystemInfo(
                total_gb=float(worker_telemetry.get("memory_total_gb") or 0.0),
                available_gb=float(worker_telemetry.get("memory_available_gb") or 0.0),
                used_percent=float(worker_telemetry.get("memory_used_percent") or 0.0),
            )

        w_gpu = GPUSystemInfo(
            available=w_cuda,
            device_name=w_gpu_name,
            total_vram_mb=worker_telemetry.get("gpu_total_vram_mb"),
            cuda_version=worker_telemetry.get("cuda_version"),
        )

        worker_info = WorkerSystemInfo(
            online=True,
            status="online",
            hostname=w_host,
            os_name=w_os,
            last_heartbeat_at=last_hb_at,
            last_heartbeat_age_s=last_hb_age,
            device_type=w_dev_type,
            cpu=w_cpu,
            memory=w_mem,
            gpu=w_gpu,
            openmp_supported=w_omp,
            max_openmp_threads=w_threads,
            mpi_supported=w_mpi,
            mpi_vendor=w_mpi_vendor,
            cpp_extension_loaded=w_cpp,
            model_checkpoint_available=w_ckpt,
            note=f"Connected compute worker '{w_host or 'unknown'}' active ({w_dev_type}).",
        )

        hpc_info = HPCSystemInfo(
            openmp_supported=w_omp,
            max_openmp_threads=w_threads,
            mpi_supported=w_mpi,
            mpi_vendor=w_mpi_vendor,
            cpp_extension_loaded=w_cpp,
            model_checkpoint_available=w_ckpt,
            execution_source="remote_worker",
            worker_online=True,
            worker_hostname=w_host,
            openmp_note="Active on compute worker" if w_omp else "OpenMP kernel not loaded on worker",
            mpi_note=w_mpi_vendor if w_mpi else "MPI runtime/mpi4py unavailable on worker",
            cpp_extension_note="deblur_kernels loaded on worker" if w_cpp else "Compiled C++ extension missing on worker",
            model_checkpoint_note="GoPro width32 ready on worker" if w_ckpt else "Model checkpoint missing on worker",
        )
    else:
        offline_reason = (
            f"Worker offline (last seen {last_hb_age:.0f}s ago at {last_hb_at})."
            if last_hb_at and last_hb_age is not None
            else "No WSL2 compute worker heartbeat received yet."
        )
        worker_info = WorkerSystemInfo(
            online=False,
            status="offline",
            last_heartbeat_at=last_hb_at,
            last_heartbeat_age_s=last_hb_age,
            device_type="Unavailable (worker offline)",
            note=offline_reason,
        )

        hpc_info = HPCSystemInfo(
            openmp_supported=host_cpp_ok,
            max_openmp_threads=cpu_info.logical_cores,
            mpi_supported=host_mpi_ok,
            mpi_vendor=host_mpi_vendor,
            cpp_extension_loaded=host_cpp_ok,
            model_checkpoint_available=host_checkpoint_exists,
            execution_source="api_hub_only" if hub_only else "local_host",
            worker_online=False,
            worker_hostname=None,
            openmp_note="Max threads" if host_cpp_ok else "Not on API hub — runs on WSL2 worker",
            mpi_note=host_mpi_vendor if host_mpi_ok else "Not installed on API hub (runs on worker)",
            cpp_extension_note="deblur_kernels loaded" if host_cpp_ok else "Not installed on API hub (runs on worker)",
            model_checkpoint_note="GoPro width32" if host_checkpoint_exists else "Stored on WSL2 worker (not on EC2 hub)",
        )

    return SystemInfoResponse(
        cpu=cpu_info,
        memory=mem_info,
        disk=disk_info,
        gpu=gpu_info,
        hpc=hpc_info,
        api_hub=api_hub_info,
        worker=worker_info,
        os_name=host_os,
    )
