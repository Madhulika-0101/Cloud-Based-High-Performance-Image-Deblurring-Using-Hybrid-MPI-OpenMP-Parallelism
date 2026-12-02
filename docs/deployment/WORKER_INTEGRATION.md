# Phase 7.3.6 — Windows HPC Worker Integration Report

**Date:** 2026-12-02  
**Worker Node:** `<WORKER_HOST>` (Windows 11, AMD 6P / 12L cores, 23.34 GiB RAM, Python 3.12.10, `deblur_kernels` C++ OpenMP, `Microsoft MPI 10.1.12498.52`, NAFNet GoPro width32 checkpoint)  
**Target API Hub:** `http://13.238.195.73` (EC2 `t3.small`, Ubuntu 24.04.5 LTS, `HPC_WORKER_MODE=1`, zero PyTorch/MPI/OpenMP)  
**Status:** **PASSED — LIVE PRODUCTION WORKER VERIFIED (ALL 4 EXECUTION MODES)**

---

## 1. Worker / API Contract Verification

Audited `src/worker/client.py`, `src/worker/mpi_runner.py`, `src/api/routes/jobs.py`, and `src/api/job_manager.py`:

| Contract Point | Endpoint / Field | Live Observed Behavior |
|---|---|---|
| **Heartbeat** | `POST /api/jobs/worker/heartbeat` (every 8 s; hub TTL 15 s) | `/api/system` switched from `api_hub_only` to `remote_worker` (`worker.online=true`, `hostname=<WORKER_HOST>`, `mpi_supported=true`, `openmp_supported=true`) |
| **Polling** | `GET /api/jobs/worker/poll` (every 2 s) | Cleanly claimed pending jobs without 404/500 |
| **Job Submission** | `POST /api/jobs` (`image`, optional `reference_image`, `mode`, `processes`, `threads`, `device`, `scheduler`) | Returned `202 Accepted` with `job_YYYYMMDD_HHMMSS_<hex>` |
| **Input Download** | `GET /outputs/jobs/<job_id>/input_blur.png` & `reference_sharp.png` | Downloaded cleanly (~1.8–1.9 s over WAN to Sydney) |
| **Processing** | In-process `DeblurInferenceEngine` (`sequential`/`openmp`) or `mpiexec.exe -n <P> python -m src.worker.mpi_runner` (`mpi`/`hybrid`) | All 4 modes executed cleanly on Windows worker |
| **Result Upload** | `POST /api/jobs/worker/<job_id>/complete` (`restored_image`, `quality_metrics`, `timing_breakdown`, `logs`, `image_info`) | HTTP 200 OK (~1.8–1.9 s upload); PSNR/SSIM & all timing fields persisted |
| **Result Retrieval** | `GET /api/jobs/<job_id>/result` & `GET /api/jobs/<job_id>/download` | Valid PNG decoded matching input dimensions `(256, 256, 3)` |
| **Worker Disconnect** | Worker stopped -> waited >15 s TTL | `/api/system` transitioned cleanly back to `worker.online=false`, `execution_source=api_hub_only`, `last_heartbeat_age_s=90.5` |

---

## 2. Live Execution Summary (4 Modes on `data/browser_tests/test_blur.png` + `test_sharp.png`, 256×256)

| Mode | Config | Job ID | Status | PSNR (dB) | SSIM | Worker Wall (s) | Client E2E (s) |
|---|---|---|---|---:|---:|---:|---:|
| **Sequential** | 1P × 1T | `job_20261202_111732_5c5a99` | **PASSED** | `14.09` | `0.1396` | `5.53` | `11.745` |
| **OpenMP** | 1P × 2T | `job_20261202_111746_8cd8cd` | **PASSED** | `14.09` | `0.1396` | `4.89` | `11.755` |
| **MPI** | 2P × 1T (static) | `job_20261202_111801_cce5ff` | **PASSED** | `14.08` | `0.1398` | `12.34` | `20.418` |
| **Hybrid** | 2P × 2T (static) | `job_20261202_111824_72a96f` | **PASSED** | `14.08` | `0.1398` | `11.85` | `20.237` |
