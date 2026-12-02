# Benchmarking Methodology & Reproducible Empirical Analysis

## 1. Benchmark Methodology & Core Formulas

### 1.1 Timing Scope: Subprocess Wall Time vs. Rank-Local Compute Time
The benchmark suite (`src/benchmarking/benchmark.py` orchestrating `src/main.py`) records two complementary measurements:
1. **End-to-End Subprocess Wall Time (`execution_times.csv`, `scalability_results.csv`):** Measured in `run_once()` from just before launching `python` / `mpiexec` until process exit. Includes Python interpreter startup, PyTorch + NAFNet checkpoint loading (`NAFNet-GoPro-width32.pth`), `comm.Barrier()`, image processing, and MPI gather/teardown.
2. **Post-Barrier Rank Compute Time (`benchmark_results.csv`):** Measured inside `src/main.py` between `comm.Barrier()` (after model loading) and completion of the image processing loop, aggregated across ranks via `max(all_rank_times)`.

### 1.2 Performance Formulas
- **Speedup:**
  $$S(p) = \frac{T_{\text{sequential}}}{T_{\text{parallel}}(p)}$$
  Calculated in `compute_derived_metrics()` using the **median subprocess wall-clock time** of each configuration relative to the CPU `sequential` ($1 \times 1$) median wall time for the same image count $N$.
- **Parallel Efficiency:**
  $$E(p) = \frac{S(p)}{p} \times 100\%, \quad p = P \times T$$
- **Throughput:**
  $$\text{Throughput} = \frac{N_{\text{images}}}{T_{\text{median\_wall}}} \quad (\text{images/sec})$$

### 1.3 Experimental Rigor Rules
- **Identical Workload:** Every configuration processes the exact same deterministic set of 4 images (`seed=100..103`).
- **Warmup + Repeated Runs:** At least 1 discarded warmup run followed by 3 timed runs (`--warmup-runs 1 --timed-runs 3`) in `results/reproducible_n4/` to neutralize OS page-cache effects and report median, mean, min, max, and standard deviation.
- **No Fabricated Data:** Deviations from ideal linear scaling (Amdahl's law, memory bandwidth contention, startup overhead, and missing Linux/CUDA configurations) are reported directly from recorded CSV/JSON artifacts.

---

## 2. Verified Reproducible Benchmark Results (`results/reproducible_n4/`)

### 2.1 Test Environment & Parameters
Recorded in [results/reproducible_n4/experiment_metadata.json](../results/reproducible_n4/experiment_metadata.json) (`timestamp: 2026-12-01T14:03:34`):
- **Platform:** Native Windows 11 (x86-64), **CPU-only environment** (`include_gpu: false`, PyTorch CPU, MS-MPI v10.1, MSVC OpenMP). **These are local Windows CPU benchmarks—not GPU benchmarks and not AWS EC2 benchmarks.**
- **Dataset:** 4 deterministic synthetic `1280×720` blur/sharp image pairs (`GoProDataset.create_synthetic_pair(H=720, W=1280, seed=100..103)`), used because `data/GoPro` is not present locally.
- **Model:** `weights/NAFNet-GoPro-width32.pth` (`width=32`, `torch.set_num_threads(1)`).
- **Protocol:** **1 discarded warmup run + 3 timed runs** per configuration (`8/8` configurations succeeded).

### 2.2 End-to-End Subprocess Results (`execution_times.csv` & `scalability_results.csv`)

| Configuration | Mode | $P \times T$ | Median Wall (s) | Mean Wall (s) | Min / Max (s) | Stdev (s) | Throughput (img/s) | Speedup | Parallel Efficiency |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `sequential_P1_T1_N4` | `sequential` | $1 \times 1$ | 86.3867 | 86.2016 | 85.3344 / 86.8837 | 0.7911 | 0.046303 | 1.0000× | 100.00% |
| `openmp_P1_T2_N4` | `openmp` | $1 \times 2$ | 85.7389 | 86.2929 | 85.5772 / 87.5624 | 1.1024 | 0.046653 | 1.0076× | 50.38% |
| `openmp_P1_T4_N4` | `openmp` | $1 \times 4$ | 86.6467 | 87.0574 | 86.4368 / 88.0886 | 0.8992 | 0.046164 | 0.9970× | 24.92% |
| `mpi_P2_T1_N4` | `mpi` | $2 \times 1$ | 56.0385 | 56.7785 | 55.8060 / 58.4909 | 1.4875 | 0.071380 | 1.5416× | 77.08% |
| `mpi_P4_T1_N4` | `mpi` | $4 \times 1$ | 39.5728 | 39.9731 | 39.5464 / 40.8001 | 0.7163 | 0.101080 | 2.1830× | 54.57% |
| `hybrid_P2_T2_N4` | `hybrid` | $2 \times 2$ | 55.6196 | 55.7401 | 55.5219 / 56.0788 | 0.2974 | 0.071917 | 1.5532× | 38.83% |
| `hybrid_P2_T4_N4` | `hybrid` | $2 \times 4$ | 55.8288 | 55.9910 | 55.4209 / 56.7234 | 0.6662 | 0.071648 | 1.5474× | 19.34% |
| `hybrid_P4_T2_N4` | `hybrid` | $4 \times 2$ | **39.5206** | **39.5999** | 39.2226 / 40.0566 | 0.4226 | **0.101213** | **2.1859×** | 27.32% |

### 2.3 Rank-Local Stage Breakdown (`benchmark_results.csv`, 3 Timed Runs)
Averaging across the 3 timed runs (excluding the warmup run) from [results/reproducible_n4/benchmark_results.csv](../results/reproducible_n4/benchmark_results.csv):

| Mode | $P \times T$ | Median Post-Barrier Rank Wall (s) | Mean Preproc (ms/img) | Mean NAFNet Inf (ms/img) | Mean Postproc (ms/img) | Mean Metric (ms/img) | Total C++ Kernels (ms/img) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `sequential` | $1 \times 1$ | 78.33 | 21.69 | 19,355.4 | 25.50 | 36.40 | 83.59 |
| `openmp` | $1 \times 2$ | 77.39 | 14.35 | 19,355.2 | 17.24 | 24.61 | 56.20 |
| `openmp` | $1 \times 4$ | 78.74 | 9.35 | 19,612.2 | 10.00 | 14.30 | 33.65 |
| `mpi` | $2 \times 1$ | 46.58 | 24.75 | 23,449.8 | 26.73 | 35.62 | 87.10 |
| `mpi` | $4 \times 1$ | 29.64 | 26.69 | 29,483.0 | 28.09 | 40.97 | 95.75 |
| `hybrid` | $2 \times 2$ | 46.22 | 17.14 | 22,975.9 | 17.42 | 26.39 | 60.95 |
| `hybrid` | $2 \times 4$ | 46.26 | 12.25 | 23,018.9 | 12.38 | 18.15 | 42.78 |
| `hybrid` | $4 \times 2$ | **29.60** | 25.71 | 29,045.2 | 18.91 | 26.01 | 70.63 |

All 32 rows in `results/reproducible_n4/benchmark_results.csv` recorded identical restoration quality on the 4 synthetic `1280×720` pairs: **`mean_psnr_db = 14.10 dB`**, **`mean_ssim = 0.1380`**.

---

## 3. Architectural & Performance Analysis

### 3.1 MPI Process Startup vs. Post-Barrier Inference Timing
Comparing `execution_times.csv` (subprocess wall time) against `benchmark_results.csv` (post-barrier rank compute time) reveals two distinct overheads:
- **Process/Model Initialization Overhead:** Subprocess wall time exceeds post-barrier rank compute time by **~7.9–9.9 seconds** across all modes (`86.39 s` vs. `78.33 s` sequential; `39.57 s` vs. `29.64 s` MPI 4P). Launching Python, importing PyTorch, and loading `NAFNet-GoPro-width32.pth` on each rank adds ~9–10 seconds of fixed startup cost for $N=4$ images.
- **Post-Barrier Compute Speedup vs. End-to-End Speedup:** Because startup cost is mostly fixed while compute shrinks with $P$, post-barrier rank compute scales from `78.33 s` ($1 \times 1$) to `29.60 s` ($4 \times 2$, **2.65× compute speedup**), whereas end-to-end subprocess speedup is **2.186×** (`86.39 s` → `39.52 s`).
- **Memory-Bandwidth Contention Across Ranks:** Per-image NAFNet inference on a single rank rises from **19.36 s** ($P=1$) to **23.45 s** ($P=2$) and **29.48 s** ($P=4$) as concurrent PyTorch processes compete for shared L3 cache and DRAM bandwidth.

### 3.2 Why OpenMP Alone Did Not Produce a Meaningful End-to-End Speedup
The C++ OpenMP extension (`deblur_kernels`) scales well on the memory-bound image kernels themselves—total per-image C++ kernel time (`pre_ms + post_ms + metric_ms`) drops from **83.59 ms** ($T=1$) to **56.20 ms** ($T=2$, 1.49×) and **33.65 ms** ($T=4$, 2.48×).

However, single-threaded PyTorch NAFNet CPU inference takes **~19,355 ms/img**, so the OpenMP-accelerated fraction is only:
$$p = \frac{83.59}{19,355.4 + 83.59} \approx 0.0043 \quad (0.43\%)$$
By **Amdahl's Law**, the theoretical maximum speedup from accelerating only the 0.43% C++ kernel fraction is:
$$S_{\max} = \frac{1}{(1 - 0.0043)} \approx 1.0043\times$$
Consequently, `openmp_P1_T2_N4` (`85.74 s`, `1.008×`) and `openmp_P1_T4_N4` (`86.65 s`, `0.997×`) stay within run-to-run CPU variance of the sequential baseline (`86.39 s`).

### 3.3 Why Single-Image MPI Startup Overhead Can Dominate
When processing a **single image** through the Cloud Worker (`src/worker/mpi_runner.py`), spawning $P$ fresh MPI processes requires loading PyTorch and NAFNet weights on every rank (~10s). During Phase 2 MS-MPI validation on a `512×512` natural image pair (`grace_hopper.jpg` with 15 px motion blur):
- **In-process Sequential:** `5.80 s` total wall time (`5,767.5 ms` inference).
- **MPI 2P / 4P Static:** `15.61 s` / `16.47 s` wall time (`4.320 s` / `4.421 s` post-barrier MPI execution; `812.2 MB` / `1,631.7 MB` aggregate peak RSS).
- **Hybrid 2P×2T / 2P×4T Static:** `15.02 s` / `14.92 s` wall time (`4.366 s` / `4.195 s` post-barrier MPI execution).

Even though post-barrier strip-parallel compute (`4.20–4.42 s`) is faster than sequential (`5.80 s`), cold-starting $P$ Python/PyTorch MPI processes dominates single-image wall latency. Batch workloads (`src/main.py` with larger $N$) amortize this startup cost effectively, whereas single-image MPI is primarily useful when demonstrating distributed strip partitioning or when an image's inference cost greatly exceeds ~10 seconds.

### 3.4 Numerical Differences Between Strip-Parallel and Full-Frame Inference
In `src/worker/mpi_runner.py`, each rank runs NAFNet on a horizontal strip extended with a **64 px overlap halo** (`compute_strip_slices(..., halo=64)`), and Rank 0 crops the core strip before stitching. Although the 64 px halo prevents visible seam discontinuities at strip boundaries, outputs differ slightly from full-frame inference:
- **Observed Phase 2 `512×512` comparison vs. full-frame sequential (`29.29 dB` PSNR, `0.9929` SSIM):**
  - 2 strips (`mpi` 2P, `hybrid` 2P×2T, `hybrid` 2P×4T): `MAE = 0.313 px`, `MaxDiff = 12 px`, `PSNR = 29.28 dB`, `SSIM = 0.9929`.
  - 4 strips (`mpi` 4P static, `mpi` 3P dynamic with 4 strips): `MAE = 0.407 px`, `MaxDiff = 26 px`, `PSNR = 29.23 dB`, `SSIM = 0.9928`.
  - OpenMP thread count invariance: `hybrid` 2P×2T and 2P×4T matched `mpi` 2P×1T with `0 px` difference.
- **Root Cause:** NAFNet blocks use `LayerNorm2d` (spatial normalization across each tensor's `H×W`) and `AdaptiveAvgPool2d(1)` channel attention (global spatial average per strip), so global statistics differ slightly per strip compared to the full frame.

---

## 4. Historical vs. Missing Benchmark Artifacts

1. **Earlier Exploratory Windows Run (`results/`, Nov 22):** Ran with `warmup_runs = 0, timed_runs = 1` (`stdev_wall_s = 0.0`) across 9 configurations including one local **NVIDIA RTX 3050 Laptop GPU** run (`gpu_cuda_P1_T1_N4`: `13.71 s` subprocess wall time, `3.49 s` post-barrier compute, `6.809×` wall speedup). The 5 visualization PNGs in [results/plots/](../results/plots/) were generated from this initial Nov 22 dataset, not from `results/reproducible_n4/`.
2. **Incomplete Linux Validation (`results/linux_validation/benchmark_results.csv`):** Contains partial CPU runs on Linux up to `hybrid` 2P×2T ($N=2$: `28.40 s` vs. `74.75–76.17 s` sequential), and is **missing** `mpi` 4P, `hybrid` 2×4, and `hybrid` 4×2.
3. **Missing Configurations in `results/reproducible_n4/`:** The Phase 4 reproducible suite was executed on a **CPU-only Windows 11 host** where `torch.cuda.is_available() == False` and `wsl --list --verbose` failed (`Wsl/E_ACCESSDENIED`). Therefore, reproducible multi-run CUDA and full Linux benchmark matrices remain unexecuted in this environment.
