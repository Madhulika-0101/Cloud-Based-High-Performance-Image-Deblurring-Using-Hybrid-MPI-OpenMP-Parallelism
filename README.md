# Cloud-Based High-Performance Image Deblurring Using Hybrid MPI-OpenMP Parallelism

[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/downloads/release/python-3120/)
[![uv](https://img.shields.io/badge/managed%20by-uv-orange.svg)](https://astral.sh/uv)
[![MSVC OpenMP](https://img.shields.io/badge/OpenMP-MSVC%20v19.44-green.svg)](https://visualstudio.microsoft.com/)
[![MPI](https://img.shields.io/badge/MPI-MS--MPI%20v10.1-red.svg)](https://github.com/microsoft/Microsoft-MPI)

---

## 1. Project Objective & Problem Statement

Motion blur degrades high-resolution digital imagery, and deep neural restoration models such as **NAFNet (Nonlinear Activation Free Network)** are computationally expensive on CPU hardware (~19–22 seconds per 1280×720 frame on a single CPU thread).

This project designs, implements, and benchmarks a **Hybrid MPI–OpenMP High-Performance Computing (HPC)** system for image deblurring, paired with a **Cloud API Hub + Remote Compute Worker** web platform.

Core engineering and HPC objectives:
- **Distributed-memory parallelism (MPI / `mpi4py`):**
  - *Batch mode (`src/main.py`):* Partitions collections of images across MPI ranks using static block decomposition (`WorkloadDistributor`) or dynamic master-worker scheduling (`DynamicScheduler`).
  - *Single-image worker mode (`src/worker/mpi_runner.py`):* Partitions individual high-resolution images into overlapping horizontal strips with a **64 px halo** across MPI ranks and stitches the core slices back on Rank 0.
- **Shared-memory parallelism (C++17 + OpenMP via `pybind11`):** Accelerates RGB uint8↔float32 normalization, HWC↔CHW layout transposition, reflection padding/cropping, MSE, PSNR, and SSIM in `deblur_kernels`, while pinning PyTorch CPU inference to `torch.set_num_threads(1)` to avoid thread oversubscription.
- **Hybrid MPI + OpenMP execution:** Combines $P$ distributed MPI ranks with $T$ OpenMP threads per rank.
- **Cloud API Hub + Remote Compute Worker (Option A):** Keeps the AWS EC2 control plane lightweight (Nginx + FastAPI + React static bundle) while dispatching heavy MPI/OpenMP/PyTorch jobs over HTTP polling to a remote HPC compute worker.
- **Reproducible empirical benchmarking:** Evaluates strong scaling, speedup, parallel efficiency, throughput, and variance across Sequential, OpenMP, MPI, and Hybrid configurations.

---

## 2. Hybrid MPI–OpenMP Architecture & NAFNet Inference Pipeline

### 2.1 NAFNet Inference Pipeline (`src/inference/`)
Each image (or MPI strip) passes through `DeblurInferenceEngine.process_image()` (`src/inference/inference_engine.py`):
1. **OpenMP Preprocessing (`deblur_kernels`):**
   - `normalize_rgb`: uint8 `[0, 255]` → float32 `[0.0, 1.0]` (`H, W, 3`).
   - `hwc_to_chw`: Reorders layout to `(3, H, W)`.
   - `pad_image_reflect`: Reflect-pads height and width up to multiples of `64` (required by NAFNet's U-Net encoder-decoder depth).
2. **NAFNet Forward Pass (`src/inference/nafnet_model.py`, `src/inference/model_loader.py`):**
   - Loads pretrained `NAFNet-GoPro-width32.pth` (`width=32`, strict checkpoint validation, frozen weights).
   - Enforces `torch.set_num_threads(1)` on CPU so PyTorch intra-op threads do not contend with MPI ranks or OpenMP threads.
3. **OpenMP Postprocessing (`deblur_kernels`):**
   - `crop_image`: Removes reflection padding back to original `(H, W)`.
   - `chw_to_hwc` & `denormalize_rgb`: Clamps and converts float32 `[0.0, 1.0]` back to uint8 `[0, 255]`.
4. **OpenMP Quality Evaluation (when ground-truth reference is available):**
   - `calculate_mse`, `calculate_psnr`, and `calculate_ssim` evaluated on the final restored uint8 frame.

> **Thread-safety note:** `DeblurInferenceEngine` passes `active_threads` directly to each `deblur_kernels` function instead of calling `deblur_kernels.set_num_threads(...)`, preventing `omp_set_num_threads()` from mutating global `libgomp` state on Linux and overriding `torch.set_num_threads(1)`.

### 2.2 C++ OpenMP Extension (`cpp/`)
- **Kernels:** `cpp/include/image_kernels.hpp`, `cpp/src/image_kernels.cpp`, `cpp/include/metrics.hpp`, `cpp/src/metrics.cpp`.
- **PyBind11 Bindings:** `cpp/bindings/bindings.cpp` exposes `normalize_rgb`, `denormalize_rgb`, `hwc_to_chw`, `chw_to_hwc`, `pad_image_reflect`, `crop_image`, `calculate_mse`, `calculate_psnr`, `calculate_ssim`, `set_num_threads`, and `get_num_threads`.
- **Cross-Platform Build:** `CMakeLists.txt` compiles with `/openmp` on MSVC (Windows) and `-fopenmp -O3` on GCC/Clang (Linux). Prebuilt Windows binary `deblur_kernels.cp312-win_amd64.pyd` resides at the repository root.

### 2.3 Cloud API Hub + Remote Compute Worker (`src/api/`, `src/worker/`, `frontend/`)
- **FastAPI Hub (`src/api/app.py`):** Serves REST endpoints (`/api/health`, `/api/system`, `/api/benchmarks`, `/api/jobs`), static job outputs (`/outputs`), and benchmark files (`/results`). Enforces single-active-job locking (`asyncio.Lock` + `filelock.FileLock`) and persists job metadata under `outputs/jobs/<job_id>/job_meta.json`. PyTorch, `deblur_kernels`, and `mpi4py` are **optional** on the API hub.
- **Remote Compute Worker (`src/worker/client.py`):** Polls `GET /api/jobs/worker/poll`, sends periodic hardware/capability heartbeats (`POST /api/jobs/worker/heartbeat` every ~8s), downloads input/reference images, runs `sequential`/`openmp` in-process or launches `mpirun`/`mpiexec -n <P> python -m src.worker.mpi_runner` for `mpi`/`hybrid` modes, and uploads the restored PNG + JSON telemetry (`POST /api/jobs/worker/{job_id}/complete`).
- **React + Vite + Tailwind Frontend (`frontend/`):** Provides 4 views—Live Telemetry Dashboard (`DashboardPage.tsx`), Interactive Deblur Studio (`DeblurPage.tsx`), HPC Analytics (`AnalyticsPage.tsx`), and Job History (`HistoryPage.tsx`)—including dual EC2 API Host / Connected Compute Worker cards and explicit offline-worker alert banners.

See [docs/architecture.md](docs/architecture.md) for detailed sequence diagrams, strip-partitioning internals, and failure recovery behavior.

---

## 3. Execution Modes

| Mode | MPI Processes ($P$) | OpenMP Threads ($T$) | Batch Pipeline (`src/main.py`) | Cloud Worker Single-Image (`src/worker/`) |
| :--- | :---: | :---: | :--- | :--- |
| **`sequential`** | 1 | 1 | Single process, 1 thread | In-process `DeblurInferenceEngine(threads=1)` |
| **`openmp`** | 1 | $T \ge 1$ | Single process, $T$ OpenMP threads | In-process `DeblurInferenceEngine(threads=T)` |
| **`mpi`** | $P \ge 1$ | 1 | Image-level static/dynamic distribution | `mpiexec`/`mpirun -n P` over 64 px halo horizontal strips |
| **`hybrid`** | $P \ge 1$ | $T \ge 1$ | Image-level MPI + $T$ OpenMP threads/rank | `mpiexec`/`mpirun -n P` halo strips + $T$ OpenMP threads/rank |

---

## 4. Installation & Environment Setup

### 4.1 Prerequisites
- **Windows (Verified Local HPC Node):** Windows 11 x86-64, Python 3.12 via `uv`, Visual Studio 2022 (MSVC `/openmp`), CMake 3.20+, [Microsoft MPI v10.1](https://github.com/microsoft/Microsoft-MPI) (`msmpisetup.exe` + `msmpisdk.msi`), Node.js 20+/22+ (for frontend).
- **Linux / Ubuntu (Compute Worker or Lightweight EC2 Hub):** Ubuntu 22.04/24.04, Python 3.12, `build-essential`, `cmake`, `libopenmpi-dev`, `openmpi-bin`, `libgomp1`, `nginx` (for EC2 hub).

### 4.2 Windows Setup (Full HPC + Worker + API)
```powershell
# 1. Install Python & dev dependencies into .venv
uv sync --extra dev

# 2. (Optional) Rebuild C++ OpenMP extension if not using existing .pyd
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release

# 3. Verify Python, PyTorch, CMake, MS-MPI, and model weights
uv run python scripts/check_environment.py
```

### 4.3 Linux Setup
- **Compute Worker (with PyTorch CPU + OpenMP + OpenMPI):**
  ```bash
  sudo apt update && sudo apt install -y build-essential cmake libopenmpi-dev openmpi-bin libgomp1 libgl1 libglib2.0-0 python3-venv python3-dev
  python3 -m venv .venv
  source .venv/bin/activate
  pip install --upgrade pip setuptools wheel
  pip install -r requirements-linux.txt
  bash scripts/build_linux.sh
  python3 scripts/check_environment.py
  ```
- **Lightweight EC2 API Hub (no PyTorch, MPI, or weights required at runtime):**
  `scripts/deploy_ec2.sh` and `scripts/cloud-hpc-deblur.service` show the bare-metal EC2 setup (`uvicorn src.api.app:app --host 127.0.0.1 --port 8000 --workers 1` behind `scripts/nginx-baremetal.conf`). When running in hub-only mode, set `HPC_WORKER_MODE=1` so `GET /api/system` reports `execution_source: "api_hub_only"` until a remote worker heartbeat connects.

### 4.4 Frontend Setup
```powershell
cd frontend
npm ci
npm run lint
npm run build   # uses frontend/.env.production (VITE_API_BASE_URL= for relative /api paths)
```

---

## 5. Running the System

### 5.1 Batch CLI Execution (`src/main.py`)
If `data/GoPro` is not present locally, `src.main` falls back to deterministic `1280×720` synthetic blur/sharp pairs.

**Windows (PowerShell / MS-MPI):**
```powershell
# Mode A: Sequential (1P x 1T)
uv run python -m src.main --mode sequential --threads 1 --limit 4

# Mode B: MPI-Only (4P x 1T, static or dynamic)
& "C:\Program Files\Microsoft MPI\Bin\mpiexec.exe" -n 4 .\.venv\Scripts\python.exe -m src.main --mode mpi --threads 1 --limit 4 --scheduler static

# Mode C: OpenMP-Only (1P x 4T)
uv run python -m src.main --mode openmp --threads 4 --limit 4

# Mode D: Hybrid MPI-OpenMP (4P x 2T)
& "C:\Program Files\Microsoft MPI\Bin\mpiexec.exe" -n 4 .\.venv\Scripts\python.exe -m src.main --mode hybrid --threads 2 --limit 4
```
*(Convenience PowerShell scripts are also available in [scripts/run_sequential.ps1](scripts/run_sequential.ps1), [scripts/run_openmp.ps1](scripts/run_openmp.ps1), [scripts/run_mpi.ps1](scripts/run_mpi.ps1), and [scripts/run_hybrid.ps1](scripts/run_hybrid.ps1).)*

**Linux (OpenMPI):**
```bash
mpirun -n 4 .venv/bin/python -m src.main --mode hybrid --threads 2 --limit 4
```
*(Batch `mpi`, `openmp`, `sequential`, and `hybrid` execution up to 2P×2T was validated on Linux in `results/linux_validation/benchmark_results.csv`; `mpi 4P`, `hybrid 2×4`, and `hybrid 4×2` remain unexecuted on Linux.)*

### 5.2 Starting the Cloud API Hub & Remote Compute Worker
**Terminal 1 — Start the FastAPI Hub:**
```powershell
$env:HPC_WORKER_MODE = "1"
uv run uvicorn src.api.app:app --host 127.0.0.1 --port 8000 --workers 1
```

**Terminal 2 — Start the Remote Compute Worker Daemon:**
```powershell
uv run python -m src.worker.client --api-url http://127.0.0.1:8000 --poll-interval 2.0 --device cpu
```
*(For the live EC2 hub, point `--api-url` to `http://13.238.195.73`. Note: Phase 1–5 MPI/Hybrid updates have not been deployed to EC2 yet—see Section 8.)*

**Terminal 3 (Optional local dev UI) — Start Vite Dev Server:**
```powershell
npm --prefix frontend run dev
```

### 5.3 Submitting and Monitoring Jobs
You can submit jobs via the **Deblur Image** page in the web UI or directly over HTTP:
```bash
# Submit a Hybrid 2P x 2T job with sharp reference
curl -X POST http://127.0.0.1:8000/api/jobs \
  -F "image=@data/browser_tests/test_blur.png" \
  -F "reference_image=@data/browser_tests/test_sharp.png" \
  -F "mode=hybrid" -F "processes=2" -F "threads=2" \
  -F "device=cpu" -F "scheduler=static"

# Poll status, fetch result JSON, or download restored PNG
curl http://127.0.0.1:8000/api/jobs/<job_id>
curl http://127.0.0.1:8000/api/jobs/<job_id>/result
curl -o restored.png http://127.0.0.1:8000/api/jobs/<job_id>/download

# Inspect API Hub + Worker telemetry and service health
curl http://127.0.0.1:8000/api/system
curl http://127.0.0.1:8000/api/health
```

### 5.4 Running the Reproducible Benchmark Matrix
```powershell
# Reproducible CPU matrix (1 warmup + 3 timed runs across 8 configs, isolated output dir)
uv run python -m src.benchmarking.benchmark --image-limits 4 --no-gpu --warmup-runs 1 --timed-runs 3 --output-dir results/reproducible_n4
```

---

## 6. Automated Testing & Verification Commands

| Check | Command | Observed Result |
| :--- | :--- | :--- |
| **Complete Pytest Suite** | `uv run python -m pytest -v` | **88 passed, 3 skipped, 0 failed** (91 collected; 3 `test_dataset.py` GoPro tests skip when `data/GoPro` is absent) |
| **API & Worker Protocol Suite** | `uv run python -m pytest tests/test_api.py -v` | **28 passed, 0 failed** |
| **Real Multi-Process MS-MPI Suite** | `uv run python -m pytest tests/test_mpi_subprocess.py -v` | **5 passed, 0 failed** (spawns `mpiexec` for `mpi` 2P static, 3P dynamic, `hybrid` 2P×2T, Rank-0 error broadcast, and batch `src.main`) |
| **Live Hub + Worker E2E Suite** | `uv run python -m pytest tests/test_worker_e2e.py -v` | **6 passed, 0 failed** (live `uvicorn` + `HPCWorker` for heartbeat, `sequential`, `openmp`, `mpi` 2P/3P, `hybrid` 2P×2T) |
| **Frontend Lint & Typecheck** | `npm --prefix frontend run lint` and `tsc` | **0 warnings, 0 errors** across 20 files; `tsc` exited 0 |
| **Frontend Production Build** | `npm --prefix frontend run build` | Exited 0 (`frontend/dist/`, relative `/api` URLs via `frontend/.env.production`) |
| **Headless Browser E2E** | `node scripts/e2e_browser_test.mjs` | Passed against local hub + worker (offline notice, dual telemetry cards, OpenMP, MPI 2P, Hybrid 2P×2T, Analytics, History) |

---

## 7. Benchmark Results & Limitations Summary

The verified reproducible CPU benchmark dataset (`results/reproducible_n4/`, recorded 2026-12-01 on Windows 11 CPU-only, 4 synthetic 1280×720 pairs, **1 warmup + 3 timed runs** per configuration) shows:

| Configuration | Workers ($P \times T$) | Median Wall (s) | Mean Wall (s) | Stdev (s) | Throughput (img/s) | Speedup vs. Seq | Efficiency |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `sequential_P1_T1_N4` | $1 \times 1$ | 86.39 | 86.20 | 0.79 | 0.0463 | 1.000× | 100.0% |
| `openmp_P1_T2_N4` | $1 \times 2$ | 85.74 | 86.29 | 1.10 | 0.0467 | 1.008× | 50.4% |
| `openmp_P1_T4_N4` | $1 \times 4$ | 86.65 | 87.06 | 0.90 | 0.0462 | 0.997× | 24.9% |
| `mpi_P2_T1_N4` | $2 \times 1$ | 56.04 | 56.78 | 1.49 | 0.0714 | 1.542× | 77.1% |
| `mpi_P4_T1_N4` | $4 \times 1$ | 39.57 | 39.97 | 0.72 | 0.1011 | 2.183× | 54.6% |
| `hybrid_P2_T2_N4` | $2 \times 2$ | 55.62 | 55.74 | 0.30 | 0.0719 | 1.553× | 38.8% |
| `hybrid_P2_T4_N4` | $2 \times 4$ | 55.83 | 55.99 | 0.67 | 0.0716 | 1.547× | 19.3% |
| `hybrid_P4_T2_N4` | $4 \times 2$ | **39.52** | **39.60** | 0.42 | **0.1012** | **2.186×** | 27.3% |

**Key limitations and observations (see [docs/benchmarking.md](docs/benchmarking.md) for full analysis):**
- **OpenMP-only speedup is bounded by Amdahl's Law:** C++ OpenMP kernels (`deblur_kernels`) accelerate from ~83.6 ms/img (1T) to ~33.6 ms/img (4T), but PyTorch CPU NAFNet inference (~19.4 s/img) dominates >99.5% of runtime.
- **CPU memory-bandwidth saturation:** Scaling from 1 to 4 MPI ranks raises per-image rank inference latency from ~19.4 s to ~29.5 s, yielding 2.18× end-to-end speedup (54.6% efficiency) instead of 4.0×.
- **Single-image MPI startup overhead:** In single-image cloud jobs (`src/worker/mpi_runner.py`), spawning $P$ ranks loads PyTorch + NAFNet in each process (~10s startup), making single-image wall time slower than in-process sequential even when post-barrier compute is faster.
- **Strip-parallel numerical delta:** Horizontal strip decomposition with a 64 px halo produces slight boundary differences vs. full-frame inference (MAE 0.313–0.407 px at 512×512) due to NAFNet's global `LayerNorm2d` / `AdaptiveAvgPool2d` channel attention statistics.
- **Separate historical vs. missing runs:** Earlier exploratory single-run results (`results/`, `warmup_runs=0, timed_runs=1`) included a Windows RTX 3050 GPU run (13.71 s wall, 3.49 s core compute). The Phase 4 reproducible dataset (`results/reproducible_n4/`) is **CPU-only on Windows**; Linux validation (`results/linux_validation/benchmark_results.csv`) only covers partial configurations up to `hybrid` 2P×2T.

---

## 8. AWS Deployment Architecture & Current Validation Status

- **Live EC2 Control Hub (`13.238.195.73`):** Bare-metal Ubuntu host running Nginx (`scripts/nginx-baremetal.conf`) reverse-proxying `/api/`, `/outputs/`, and `/results/` to `systemd` service `cloud-hpc-deblur.service` (`uvicorn src.api.app:app --workers 1`) while serving the React SPA from `/var/www/cloud-hpc-deblur`.
- **Verified AWS OpenMP Workflow (November 25):** Live `/api/jobs` records confirmed cloud job submission, remote worker image/reference download, C++ OpenMP preprocessing + NAFNet inference (1 and 2 threads), PSNR/SSIM evaluation, and restored image upload to EC2.
- **Current Phase 1–5 Status (Local Only — Not Yet Deployed to AWS):**
  - Worker heartbeats (`/api/jobs/worker/heartbeat`), separated `api_hub` / `worker` telemetry (`/api/system`), offline-worker alerts, and multi-rank `mpi` / `hybrid` remote dispatch (`src/worker/mpi_runner.py`) have been validated **locally** via `tests/test_worker_e2e.py`, `tests/test_mpi_subprocess.py`, and headless Edge browser E2E.
  - **EC2 has NOT been updated** with the Phase 1–5 backend, frontend bundle, or worker changes yet. Do not treat the November 25 EC2 logs as evidence of live AWS MPI/Hybrid execution.

---

## 9. Repository Structure

```
Cloud-HPC-Image-Deblurring/
├── README.md
├── PROJECT_SPEC.md
├── pyproject.toml / uv.lock
├── requirements.txt / requirements-linux.txt
├── CMakeLists.txt / deblur_kernels.cp312-win_amd64.pyd
├── configs/                  # default.yaml, benchmark.yaml, model.yaml
├── cpp/                      # C++17 OpenMP image/metric kernels & pybind11 bindings
├── src/
│   ├── main.py               # Batch CLI orchestrator (sequential, openmp, mpi, hybrid)
│   ├── api/                  # Lightweight FastAPI Hub (app, schemas, job_manager, system_info, routes/)
│   ├── worker/               # Remote compute daemon (client.py) & MPI strip runner (mpi_runner.py)
│   ├── mpi/                  # WorkloadDistributor, DynamicScheduler, ResultAggregator
│   ├── inference/            # NAFNet model, checkpoint loader, DeblurInferenceEngine
│   ├── data/                 # GoProDataset + deterministic synthetic pair fallback
│   ├── benchmarking/         # Subprocess benchmark matrix, timers, plots, CSV report
│   └── utils/                # Config & rank-aware logging
├── frontend/                 # React + TypeScript + Vite + Tailwind web dashboard
├── scripts/                  # Check/build/run/EC2 systemd & Nginx scripts, e2e_browser_test.mjs
├── tests/                    # Pytest unit, API, MS-MPI subprocess, and live worker E2E tests
├── results/
│   ├── reproducible_n4/      # Phase 4 verified CPU benchmark CSVs & metadata (1 warmup, 3 timed)
│   ├── linux_validation/     # Partial Linux validation CSVs (up to hybrid 2x2)
│   ├── plots/                # Matplotlib plots from initial Nov 22 9-config run
│   └── archive_preliminary/  # Archived preliminary results
├── outputs/
│   └── browser_evidence/     # Nov 22 UI browser verification screenshots
└── docs/
    ├── architecture.md       # Detailed HPC & Cloud Hub/Worker architecture
    ├── benchmarking.md       # Verified Phase 4 benchmark methodology & analysis
    ├── installation.md       # Windows setup guide
    └── troubleshooting.md    # Common MS-MPI & OpenMP issues
```

---

## 10. References

1. **NAFNet:** Liangyu Chen, Xiaojie Chu, Xiangyu Zhang, Jian Sun. *Simple Baselines for Image Restoration*, ECCV 2022.
2. **GoPro Dataset:** Seungjun Nah, Tae Hyun Kim, Kyoung Mu Lee. *Deep Multi-scale Convolutional Neural Network for Dynamic Scene Deblurring*, CVPR 2017.
3. **Microsoft MPI:** https://github.com/microsoft/Microsoft-MPI
