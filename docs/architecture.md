# System Architecture & Distributed HPC Design

## 1. End-to-End Cloud + HPC Architecture

The platform separates the **lightweight Cloud API & Storage Hub** (deployed on AWS EC2 without PyTorch, MPI, or model weights) from the **Remote HPC Compute Worker** (executing C++ OpenMP kernels, PyTorch NAFNet inference, and multi-process MPI).

```mermaid
flowchart LR
    Browser["Browser (React + Vite SPA)"] -->|HTTP :80| Nginx["Nginx Reverse Proxy\n(/, /api/, /outputs/, /results/)"]
    Nginx -->|Static SPA| WebRoot["/var/www/cloud-hpc-deblur"]
    Nginx -->|Reverse Proxy 127.0.0.1:8000| FastAPI["FastAPI EC2 API Hub\n(src/api/app.py, --workers 1)"]
    FastAPI --> JobMgr["HPCJobManager\n(Single-Job Lock + outputs/jobs/)"]

    Worker["Remote HPC Worker\n(src/worker/client.py)"] <-->|"Heartbeat, Poll, Image DL,\nResult Upload (HTTP)"| Nginx
    Worker -->|sequential / openmp| LocalEngine["DeblurInferenceEngine\n(C++ OpenMP + NAFNet CPU/CUDA)"]
    Worker -->|"mpi / hybrid\n(mpiexec / mpirun -n P)"| MPIRunner["src/worker/mpi_runner.py\n(Ranks 0..P-1, 64 px Halo Strips)"]
    MPIRunner --> Kernels["deblur_kernels\n(C++17 OpenMP Extension)"]
    LocalEngine --> Kernels
```

### Deployment Status Distinction
- **Original Verified AWS OpenMP Workflow (November 25):** Live EC2 `/api/jobs` execution history confirmed cloud job submission, remote input/reference download, C++ OpenMP preprocessing + NAFNet inference (1 and 2 OpenMP threads), OpenMP PSNR/SSIM evaluation, and restored image upload back to EC2.
- **Newer MPI/Hybrid Worker & Telemetry Protocol (Locally Verified Only):** Worker heartbeats (`POST /api/jobs/worker/heartbeat`), separated `api_hub` / `worker` telemetry (`GET /api/system`), offline-worker UI notices, and multi-rank MPI/Hybrid strip execution (`src/worker/mpi_runner.py`) have been verified **locally** via `tests/test_worker_e2e.py`, `tests/test_mpi_subprocess.py`, and headless browser E2E (`scripts/e2e_browser_test.mjs`). **These Phase 1–5 updates have not yet been deployed to AWS EC2.**

---

## 2. Cloud Request, Worker Heartbeat & Job Lifecycle Flow

```mermaid
sequenceDiagram
    participant U as Browser UI
    participant N as Nginx (:80)
    participant A as FastAPI Hub (src/api)
    participant W as HPCWorker (src/worker/client.py)
    participant M as mpi_runner.py (Ranks 0..P-1)

    loop Every ~8s
        W->>A: POST /api/jobs/worker/heartbeat (CPU, RAM, GPU, MPI, OpenMP caps)
        A-->>W: {"status": "ok"}
    end

    U->>N: GET /api/system
    N->>A: Proxy /api/system
    A-->>U: ApiHubSystemInfo + WorkerSystemInfo (online/offline)

    U->>N: POST /api/jobs (image, optional reference_image, mode, P, T, device, scheduler)
    N->>A: Proxy /api/jobs
    A->>A: Validate file/dims/worker caps + _submit_lock + persist outputs/jobs/<job_id>/
    A-->>U: 202 Accepted {job_id, status: "queued"}

    loop Poll every 2s
        W->>A: GET /api/jobs/worker/poll
    end
    A-->>W: {has_job: true, job_id, mode, processes, threads, device, scheduler, input_blur_url, reference_sharp_url}

    W->>A: GET /outputs/jobs/<job_id>/input_blur.* (+ reference_sharp.* if present)
    alt mode in ("sequential", "openmp")
        W->>W: In-process DeblurInferenceEngine + deblur_kernels (T threads)
    else mode in ("mpi", "hybrid")
        W->>M: subprocess mpiexec/mpirun -n P python -m src.worker.mpi_runner
        M-->>W: restored_deblur.png + metrics.json (comm_ms, peak_rss_mb, timings)
    end

    W->>A: POST /api/jobs/worker/<job_id>/complete (PNG + quality_metrics + timing_breakdown + logs)
    A-->>W: {"status": "ok"}
    U->>A: GET /api/jobs/<job_id>/result & /api/jobs/<job_id>/download
```

### Key Protocol Endpoints (`src/api/routes/jobs.py`)
- `POST /api/jobs`: Validates extension (`.png`, `.jpg`, `.jpeg`, `.bmp`, `.webp`), size ($\le 25\text{ MB}$), OpenCV decode, dimensions ($64\text{ px}$ to $4096\text{ px}$), matching reference dimensions, active worker capabilities (`cuda_available`, `mpi_supported`, `cpu_logical_cores`), and single-active-job concurrency (`409 Conflict` if busy).
- `POST /api/jobs/worker/heartbeat`: Records `WorkerHeartbeatRequest` telemetry (`hostname`, `os_name`, `device_type`, `cpu_model`, `cpu_physical_cores`, `cpu_logical_cores`, `cpu_usage_percent`, `memory_*`, `openmp_supported`, `max_openmp_threads`, `mpi_supported`, `mpi_vendor`, `cpp_extension_loaded`, `model_checkpoint_available`, `cuda_available`, `gpu_name`, `gpu_total_vram_mb`, `cuda_version`).
- `GET /api/jobs/worker/poll`: Atomically transitions the next `queued` job to `running` (`stage="preprocessing"`) and returns download URLs.
- `POST /api/jobs/worker/{job_id}/complete`: Decodes and saves `restored_deblur.png`, stores `quality_metrics`, `timing_breakdown` (including `mpi_comm_ms`, `network_transfer_ms`, `peak_rss_mb`), and logs, then clears `_active_job_id`.
- `POST /api/jobs/worker/{job_id}/fail`: Marks the job `failed` and clears `_active_job_id`.

---

## 3. Two Parallelism Levels: Batch vs. Single-Image Worker

### 3.1 Batch Pipeline (`src/main.py`)
Processes datasets (GoPro pairs or deterministic `1280×720` synthetic fallback pairs) across $P$ MPI ranks:
- **Static Distribution (`src/mpi/distributor.py` — `WorkloadDistributor`):** Evenly assigns image indices `[0, N-1]` across ranks, distributing remainder `N % P` to lowest ranks.
- **Dynamic Scheduling (`src/mpi/scheduler.py` — `DynamicScheduler`):** Rank 0 acts as master coordinator using point-to-point MPI tags (`TAG_REQUEST = 1`, `TAG_TASK = 2`, `TAG_TERMINATE = 3`); worker ranks (`1..P-1`) pull image chunks on demand.
- **Aggregation (`src/mpi/aggregator.py` — `ResultAggregator`):** Gathers per-rank metrics via `comm.gather(..., root=0)` and writes `benchmark_results.csv` and `per_image_metrics.csv`.

### 3.2 Single-Image Strip Partitioning & 64 px Halo (`src/worker/mpi_runner.py`)
When a user submits a single image in `mpi` or `hybrid` mode through the web API:
1. **Model Initialization:** Each rank loads `NAFNet-GoPro-width32.pth` independently (`model_load_s` measured before `comm.Barrier()`).
2. **Rank-0 Load & Broadcast:** Rank 0 decodes `input_blur` (and optional `reference_sharp`), computes horizontal strip boundaries via `compute_strip_slices(orig_H, strip_count, halo=64)`, and broadcasts `meta` (`{"ok": True, "H", "W", "C"}` or `{"ok": False, "error"}`) via `comm.bcast`.
3. **64 px Halo Overlap:** Each strip $i$ defines a core output interval `[y0_core, y1_core)` and an extended input window `[y0_halo, y1_halo) = [max(0, y0_core - 64), min(H, y1_core + 64))`. The 64 px context matches NAFNet's U-Net receptive-field padding multiple so strip edges do not introduce visible seam artifacts.
4. **Static vs. Dynamic Strip Scheduling:**
   - **Static (`comm.scatter`):** `strip_count = size` (1 strip per rank `0..P-1`).
   - **Dynamic (`scheduler == "dynamic" and size >= 3`):** Rank 0 coordinates `strip_count = (size - 1) * 2` strips via `DynamicScheduler` tags (`TAG_REQUEST`, `TAG_TASK`, `TAG_TERMINATE`) while ranks `1..P-1` request and process strips on demand. If `size < 3`, execution falls back to static `comm.scatter` (`scheduler_effective: "static"`).
5. **Stitching & Full-Frame OpenMP Metrics:** Rank 0 gathers `local_outputs` via `comm.gather`, extracts `[y0_core - y0_halo : y0_core - y0_halo + (y1_core - y0_core)]` from each restored strip into `reconstructed[y0_core:y1_core, :, :]`, writes `restored_deblur.png`, and evaluates full-frame OpenMP PSNR/SSIM if a reference image was supplied.

> **Note on `comm_ms`:** `mpi_runner.py` records `comm_ms = (local_comm_s + gather_comm_s) * 1000.0` on Rank 0. In `dynamic` mode or unbalanced static strips (interior strips have up to $2\times 64$ px extra halo rows compared to top/bottom strips), this metric captures both MPI message transfer and Rank-0 synchronization wait time while worker ranks finish compute.

---

## 4. Hybrid MPI × OpenMP Configuration & Thread Safety

- **Per-Rank PyTorch Thread Pinning:** Both `src/inference/model_loader.py` and `DeblurInferenceEngine` enforce `torch.set_num_threads(1)` (and `torch.set_num_interop_threads(1)` at load time) on CPU so $P$ MPI processes do not spawn $P \times N_{\text{cores}}$ competing PyTorch thread pools.
- **Safe OpenMP Thread Passing:** `DeblurInferenceEngine.process_image(..., threads=active_threads)` passes `active_threads` directly to each `deblur_kernels` C++ call (`normalize_rgb`, `hwc_to_chw`, `pad_image_reflect`, `crop_image`, `chw_to_hwc`, `denormalize_rgb`, `calculate_psnr`, `calculate_ssim`) using `omp_set_num_threads` or `num_threads(...)` clauses safely—explicitly avoiding `deblur_kernels.set_num_threads(threads)` in `__init__`, which on Linux mutates shared `libgomp` state and can override `torch.set_num_threads(1)`.
- **Core Budget Guards:**
  - `POST /api/jobs` rejects `mpi` requests with `processes > max_cores`, `openmp` requests with `threads > max_cores`, and `hybrid` requests with `processes * threads > max_cores * 2`.
  - `HPCWorker._run_mpi_subprocess` enforces the same limits locally against `cpu_logical_cores` before invoking `mpiexec`/`mpirun`.

---

## 5. API Hub vs. Compute Worker Telemetry (`GET /api/system`)

`src/api/system_info.py` (`get_system_telemetry`) returns a dual-perspective `SystemInfoResponse`:
- **`api_hub` (`ApiHubSystemInfo`):** Hostname, OS, CPU, RAM, disk, and extension availability on the FastAPI server (`role: "api_hub"`).
- **`worker` (`WorkerSystemInfo`):** Online status (`online: True` when a heartbeat arrived within the last **15.0 seconds**), `last_heartbeat_at`, `last_heartbeat_age_s`, worker hostname/OS, CPU/RAM/GPU hardware, `openmp_supported`, `mpi_supported`, `mpi_vendor`, `cpp_extension_loaded`, and `model_checkpoint_available`.
- **`hpc` (`HPCSystemInfo`):** Unified summary with `execution_source`:
  - `"remote_worker"` when a worker heartbeat is active.
  - `"api_hub_only"` when `HPC_WORKER_MODE` is set (or local `deblur_kernels` and checkpoint are absent) and no worker is online.
  - `"local_host"` when running standalone locally with native extensions and checkpoint present.

On the frontend, `DashboardPage.tsx` renders separate **EC2 API Host (Control & Storage Hub)** and **Connected Compute Worker (WSL2 / HPC Node)** cards, and both `DashboardPage.tsx` and `DeblurPage.tsx` display an explicit amber `role="alert"` offline-worker banner whenever `execution_source === "api_hub_only"` and `worker.online === false`.

*(Historical UI verification screenshots from the November 22 local build are stored in [outputs/browser_evidence/](../outputs/browser_evidence/); Phase 4 dual-card and MPI/Hybrid UI checks ran in headless Edge against `frontend/dist/` using `scripts/e2e_browser_test.mjs`.)*

---

## 6. Failure Handling & Recovery

| Failure Scenario | Implemented Mechanism |
| :--- | :--- |
| **Rank 0 fails image decode in MPI** | `mpi_runner.py` wraps Rank 0 `cv2.imread` + strip prep in `try/except` and broadcasts `{"ok": False, "error": ...}` via `comm.bcast(meta, root=0)` so all ranks raise `RuntimeError` together instead of hanging. |
| **Worker runtime / MPI subprocess failure** | `HPCWorker.process_job` catches exceptions (including non-zero `mpiexec` exit or 300s subprocess timeout) and posts `POST /api/jobs/worker/{job_id}/fail`, transitioning the job to `failed` and releasing `_active_job_id`. |
| **Worker disconnects mid-job** | `HPCJobManager._recover_stale_worker_jobs(stale_timeout_s=120.0)` marks `running` jobs as `failed` if the worker heartbeat has been offline (>15s) and the job started >120s ago. |
| **API server restart** | `HPCJobManager._load_persisted_jobs()` scans `outputs/jobs/*/job_meta.json`, marks interrupted `running` jobs as `failed`, and preserves `queued` jobs so a reconnecting worker can claim them. |
| **Concurrent job submissions** | `HPCJobManager._submit_lock` (`asyncio.Lock`), `is_busy()`, and `filelock.FileLock` (`outputs/hpc_execution.lock`) enforce single-active-job execution, returning `HTTP 409`. |
| **Worker offline at submission time** | In `api_hub_only` mode, jobs queue persistently on disk (`status="queued"`) while `DeblurPage.tsx` warns the user that execution waits until the worker reconnects. |
