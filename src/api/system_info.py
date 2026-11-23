"""System telemetry and hardware capability inspection for HPC Deblurring."""

import os
import platform
import psutil
try:
    import torch
except ImportError:
    torch = None
from src.api.schemas import (
    SystemInfoResponse,
    CPUSystemInfo,
    MemorySystemInfo,
    GPUSystemInfo,
    HPCSystemInfo,
)


def get_system_telemetry() -> SystemInfoResponse:
    """Collects live system hardware information and HPC capability status."""
    # 1. CPU Telemetry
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

    cpu_info = CPUSystemInfo(
        model=cpu_model,
        physical_cores=physical_cores,
        logical_cores=logical_cores,
        current_usage_percent=float(cpu_usage),
    )

    # 2. RAM Telemetry
    mem = psutil.virtual_memory()
    total_gb = round(mem.total / (1024**3), 2)
    avail_gb = round(mem.available / (1024**3), 2)
    used_pct = round(mem.percent, 1)

    mem_info = MemorySystemInfo(
        total_gb=total_gb,
        available_gb=avail_gb,
        used_percent=used_pct,
    )

    # 3. GPU Telemetry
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

    gpu_info = GPUSystemInfo(
        available=gpu_available,
        device_name=device_name,
        total_vram_mb=total_vram_mb,
        allocated_vram_mb=alloc_vram_mb,
        reserved_vram_mb=res_vram_mb,
        cuda_version=cuda_ver,
    )

    # 4. HPC Telemetry
    cpp_ok = False
    try:
        import deblur_kernels
        cpp_ok = True
    except Exception:
        cpp_ok = False

    mpi_ok = False
    mpi_vendor = "Unavailable"
    try:
        from mpi4py import MPI
        mpi_ok = True
        mpi_vendor = MPI.Get_library_version()[:60]
    except Exception:
        pass

    checkpoint_exists = os.path.exists("weights/NAFNet-GoPro-width32.pth")

    hpc_info = HPCSystemInfo(
        openmp_supported=cpp_ok,
        max_openmp_threads=logical_cores,
        mpi_supported=mpi_ok,
        mpi_vendor=mpi_vendor,
        cpp_extension_loaded=cpp_ok,
        model_checkpoint_available=checkpoint_exists,
    )

    return SystemInfoResponse(
        cpu=cpu_info,
        memory=mem_info,
        gpu=gpu_info,
        hpc=hpc_info,
        os_name=f"{platform.system()} {platform.release()}",
    )
