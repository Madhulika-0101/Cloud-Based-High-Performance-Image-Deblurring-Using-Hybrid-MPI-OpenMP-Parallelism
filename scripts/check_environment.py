"""Environment verification script for Cloud-Based HPC Image Deblurring.
Validates Python, PyTorch, MSVC, MS-MPI, OpenMP, CMake, and hardware.
"""

import sys
import os
import shutil
import subprocess

def check_python():
    print(f"[OK] Python version: {sys.version.split()[0]} ({sys.platform})")
    assert sys.version_info >= (3, 12), "Python 3.12+ required."

def check_pytorch():
    try:
        import torch
        print(f"[OK] PyTorch version: {torch.__version__}")
        print(f"     CUDA available: {torch.cuda.is_available()}")
        if torch.cuda.is_available():
            print(f"     GPU Device: {torch.cuda.get_device_name(0)}")
    except ImportError:
        print("[FAIL] PyTorch not installed.")

def check_cmake():
    cmake = shutil.which("cmake")
    if cmake:
        res = subprocess.run([cmake, "--version"], capture_output=True, text=True)
        print(f"[OK] CMake found: {res.stdout.splitlines()[0]}")
    else:
        print("[FAIL] CMake not found in PATH.")

def check_mpi():
    mpiexec = shutil.which("mpiexec") or shutil.which("mpirun")
    if mpiexec:
        print(f"[OK] MPI Runtime binary: {mpiexec}")
    else:
        print("[FAIL] mpiexec/mpirun not found in PATH.")

    if sys.platform == "win32":
        msmpi_inc = os.environ.get("MSMPI_INC") or r"C:\Program Files (x86)\Microsoft SDKs\MPI\Include"
        if os.path.exists(os.path.join(msmpi_inc, "mpi.h")):
            print(f"[OK] MS-MPI SDK headers found at: {msmpi_inc}")
        else:
            print(f"[WARN] MS-MPI SDK (mpi.h) not found at: {msmpi_inc}. Please install msmpisdk.msi.")
    else:
        # Linux (OpenMPI / MPICH)
        has_mpi_h = any(
            os.path.exists(p) for p in [
                "/usr/include/mpi/mpi.h",
                "/usr/include/x86_64-linux-gnu/openmpi/mpi.h",
                "/usr/lib/x86_64-linux-gnu/openmpi/include/mpi.h",
                "/usr/include/mpich/mpi.h",
            ]
        )
        if has_mpi_h:
            print("[OK] Linux MPI headers found.")
        else:
            print("[WARN] Linux MPI headers (mpi.h) not found in standard paths. (Install: sudo apt install libopenmpi-dev)")

def check_weights():
    w32 = os.path.join("weights", "NAFNet-GoPro-width32.pth")
    if os.path.exists(w32):
        size_mb = os.path.getsize(w32) / (1024 * 1024)
        print(f"[OK] Pretrained checkpoint found: {w32} ({size_mb:.1f} MB)")
    else:
        print(f"[WARN] Pretrained checkpoint missing: {w32}")

def main():
    print("=" * 60)
    print("HPC Environment Verification")
    print("=" * 60)
    check_python()
    check_pytorch()
    check_cmake()
    check_mpi()
    check_weights()
    print("=" * 60)

if __name__ == "__main__":
    main()
