# Windows Installation & Environment Setup Guide

## Prerequisites

- **OS:** Windows 11 (x86-64)
- **Python:** 3.12 (via `uv`)
- **C++:** Visual Studio 2022 Community (MSVC with `/openmp`)
- **CMake:** 3.20+ (CMake 4.1.1 installed)
- **MPI:** Microsoft MPI v10.1.2 Runtime & SDK

## Step 1: Microsoft MPI Installation

1. **Runtime:** Install `msmpisetup.exe` from Microsoft.
2. **SDK:** Download `msmpisdk.msi` and run it (or extract it) to provide `mpi.h` and `msmpi.lib`.
   - Verify environment variables `MSMPI_BIN`, `MSMPI_INC`, and `MSMPI_LIB64`.

## Step 2: Python Environment Setup via uv

```powershell
# In project root
uv init --python 3.12
uv sync
```

## Step 3: Compiling C++ OpenMP Extension

```powershell
# Build native C++ kernels with pybind11 and OpenMP
mkdir build
cd build
cmake .. -DCMAKE_BUILD_TYPE=Release
cmake --build . --config Release
cd ..
```

## Step 4: Verification

```powershell
uv run python scripts/check_environment.py
```
