# Phase 7.3.7 — Live Cloud-HPC Performance Results

**Date:** 2026-12-02  
**Test Input:** `data/browser_tests/test_blur.png` + `test_sharp.png` (`256×256×3` PNG, `108,712 B` input / `197,280 B` reference)  
**EC2 API Hub:** `t3.small` (`ap-southeast-2`, Sydney, 2 vCPU, 1.86 GiB RAM, `0.1–0.2%` CPU usage, `49 MB` API RAM)  
**Compute Worker:** `<WORKER_HOST>` (Windows 11, AMD 6P / 12L CPU, 23.34 GiB RAM, CPU-only inference, MS-MPI `10.1.12498.52`, C++ OpenMP `deblur_kernels`)

> **Comparison Note:** These live cloud-E2E timings use a single `256×256` test image over India-to-Sydney WAN (~3.7–3.9 s download + ~1.8 s upload). They are **not** directly comparable to the local 4-image `1280×720` batch benchmark in `results/reproducible_n4/` (where Hybrid `4P×2T` achieved `2.186×` speedup: `86.39 s -> 39.52 s`).

---

## 1. Live Cloud-E2E Measurements (`256×256` Single Image, CPU)

| Mode | Ranks × Threads | Preproc (ms) | Inference (ms) | Postproc (ms) | Metrics (ms) | Total Compute (ms) | MPI Comm (ms) | Network DL (ms) | Worker Wall (s) | Client E2E (s) | Peak RSS (MB) | PSNR (dB) | SSIM |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Sequential** | 1P × 1T | 7.98 | 1222.29 | 1.93 | 3.26 | 1235.45 | 0.00 | 3693.14 | 5.53 | 11.745 | 350.8 | 14.09 | 0.1396 |
| **OpenMP** | 1P × 2T | 1.02 | 1144.12 | 1.59 | 2.75 | 1149.49 | 0.00 | 3718.55 | 4.89 | 11.755 | 361.5 | 14.09 | 0.1396 |
| **MPI** | 2P × 1T | 3.07 | 1088.59 | 2.03 | 2.54 | 1099.50 | 6.27 | 3839.23 | 12.34 | 20.418 | 680.9 | 14.08 | 0.1398 |
| **Hybrid** | 2P × 2T | 2.30 | 1045.96 | 1.02 | 1.56 | 1052.70 | 6.47 | 3869.68 | 11.85 | 20.237 | 680.6 | 14.08 | 0.1398 |

---

## 2. Key Performance Observations

1. **Compute Stage Speedup:** Pure compute time decreased monotonically from `1235.45 ms` (Sequential) -> `1149.49 ms` (OpenMP 2T) -> `1099.50 ms` (MPI 2P) -> `1052.70 ms` (Hybrid 2P×2T, fastest compute, C++ preproc `7.98 ms -> 1.02–2.30 ms`).
2. **Single-Image MPI Subprocess Overhead:** For a small `256×256` single image, spawning `mpiexec.exe -n 2` adds ~7.0 s of cold Python + PyTorch import/model-load startup per rank (and ~2× RSS: `351 MB -> 681 MB`), while actual MPI scatter/gather communication is only `6.27–6.47 ms`. As documented in `results/reproducible_n4/`, MPI and Hybrid achieve strong net wall-clock speedups (`1.54×–2.19×`) on multi-image `1280×720` batch workloads where startup is amortized.
3. **WAN Transfer Overhead:** Downloading blurry + reference images (`~306 KB`) and uploading the restored PNG (`~109 KB`) across `ap-southeast-2` accounted for `~5.5–5.7 s` per job (`~3.7–3.9 s` download + `~1.8–1.9 s` upload).
4. **EC2 Hub Resource Efficiency:** Throughout all 4 jobs, EC2 `t3.small` stayed at `0.1–0.2%` CPU, `25.7%` memory (`49 MB` uvicorn RSS), and `19.3%` disk (`22.61 GiB` free), confirming the lightweight API-hub architecture.
