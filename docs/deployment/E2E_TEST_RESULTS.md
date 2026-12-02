# Phase 7.3.7 — Live End-to-End Validation Results

**Date (UTC):** `2026-12-02T11:17:24Z – 11:20:11Z`  
**Raw Evidence:** [live_e2e_raw.json](live_e2e_raw.json) & [live_worker_stdout.log](live_worker_stdout.log)  
**Test Script:** [run_live_e2e.py](../../scripts/deploy/tests/run_live_e2e.py) (`E2E_EXIT_CODE=0`)

---

## 1. Functional End-to-End Test Matrix (All Live Against EC2 `13.238.195.73`)

| Test Case | Result | Observed Evidence |
|---|---|---|
| Homepage (`GET /`) | **PASSED** | HTTP 200, 458-byte SPA HTML shell |
| Frontend Assets (`/assets/*`) | **PASSED** | 2/2 assets HTTP 200, zero `localhost:8000` |
| API Health (`GET /api/health`) | **PASSED** | HTTP 200, `status=healthy`, `version=1.0.0`, `hpc_engine_ready=true` |
| System Info (worker offline -> online -> offline) | **PASSED** | `api_hub_only` -> `remote_worker` (`<WORKER_HOST>`) -> `api_hub_only` after >15 s TTL (`last_heartbeat_age_s=90.5`) |
| Invalid Input (`corrupt.png`) | **PASSED** | HTTP `400`: `{"detail":"Corrupted or invalid image file: OpenCV decoding failed."}` |
| Job Creation & Status Polling | **PASSED** | 4/4 jobs accepted (`202`), polled cleanly to `completed` |
| Worker Heartbeat & Dispatch | **PASSED** | Claimed and completed 4/4 jobs sequentially |
| Sequential Mode (1P × 1T) | **PASSED** | `job_20261202_111732_5c5a99`, valid 256×256×3 PNG (`108,889 B`) |
| OpenMP Mode (1P × 2T) | **PASSED** | `job_20261202_111746_8cd8cd`, valid 256×256×3 PNG (`108,889 B`) |
| MPI Mode (2P × 1T, static) | **PASSED** | `job_20261202_111801_cce5ff`, `mpiexec.exe -n 2`, valid 256×256×3 PNG (`109,272 B`) |
| Hybrid MPI-OpenMP Mode (2P × 2T, static) | **PASSED** | `job_20261202_111824_72a96f`, `mpiexec.exe -n 2` × 2T/rank, valid 256×256×3 PNG (`109,272 B`) |
| Result Upload & Download | **PASSED** | All 4 downloaded PNGs decoded cleanly via OpenCV, matching exact input dimensions `(256, 256, 3)` |
| History Endpoint (`GET /api/jobs`) | **PASSED** | Returned 20 job records including all 4 newly executed jobs |
| HPC Numerical Consistency | **PASSED** | PSNR consistent within `0.01 dB` (`14.09` Seq/OMP vs `14.08` MPI/Hybrid) and SSIM within `0.0002` (`0.1396` vs `0.1398`) — confirming correct strip partitioning & stitching with 64 px halo |
