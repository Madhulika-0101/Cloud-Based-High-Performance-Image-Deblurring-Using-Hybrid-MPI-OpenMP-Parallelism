# Troubleshooting Guide

## 1. Missing MS-MPI Headers (`mpi.h`)
- **Symptom:** `fatal error C1083: Cannot open include file: 'mpi.h'`
- **Cause:** Only the MS-MPI runtime (`msmpisetup.exe`) was installed, not the SDK (`msmpisdk.msi`).
- **Solution:** Run `msmpisdk.msi` to install the headers in `C:\Program Files (x86)\Microsoft SDKs\MPI\Include` and set `MSMPI_INC`.

## 2. PyTorch Thread Oversubscription
- **Symptom:** OpenMP threads slow down; CPU utilization shows heavy context switching.
- **Cause:** PyTorch spawns background threads per process that compete with OpenMP threads.
- **Solution:** Call `torch.set_num_threads(1)` and `torch.set_num_interop_threads(1)` explicitly inside the inference engine.

## 3. MS-MPI Process Launcher on Windows
- **Symptom:** `mpiexec -n 4 python ...` fails or cannot find the virtual environment.
- **Solution:** Use full absolute path to the `.venv\Scripts\python.exe` interpreter or invoke via the provided PowerShell wrapper script `scripts/run_mpi.ps1`.
