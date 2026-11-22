# Cloud-Based High-Performance Image Deblurring Using Hybrid MPI-OpenMP Parallelism

[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/downloads/release/python-3120/)
[![uv](https://img.shields.io/badge/managed%20by-uv-orange.svg)](https://astral.sh/uv)
[![MSVC OpenMP](https://img.shields.io/badge/OpenMP-MSVC%20v19.44-green.svg)](https://visualstudio.microsoft.com/)
[![MPI](https://img.shields.io/badge/MPI-MS--MPI%20v10.1-red.svg)](https://github.com/microsoft/Microsoft-MPI)

---

## 1. Project Objective

The goal of this project is to design, implement, and benchmark a native Windows High-Performance Computing (HPC) system for computationally demanding image deblurring using **hybrid MPI-OpenMP parallelism**.

While the application domain is motion deblurring via a state-of-the-art deep learning model (NAFNet), the central academic contribution focuses on:
- **Distributed-memory parallelism** across independent processes using the Message Passing Interface (MPI).
- **Shared-memory thread parallelism** across multi-core processors using OpenMP.
- **Hybrid MPI + OpenMP scaling**, workload partitioning, synchronization, and communication overhead analysis.
- **Empirical speedup, efficiency, and throughput** benchmarking comparing sequential baseline, MPI-only, OpenMP-only, and hybrid executions.

---

## 2. Why Image Deblurring, NAFNet, & GoPro?

### 2.1 Why Image Deblurring?
Image deblurring exhibits distinct HPC characteristics:
- **Independent High-Dimensional Tasks:** Collections of high-resolution images (1280×720) can be partitioned across distributed nodes/processes without cross-image data dependencies (embarrassingly parallel at the image level).
- **Compute-Intensive Local Transformations:** Preprocessing, normalization, tensor reordering, denormalization, and perceptual metrics (PSNR, SSIM) demand millions of element-wise arithmetic operations, creating an ideal workload for OpenMP shared-memory vectorization and multi-threading.
- **I/O and Communication Balance:** Balances memory bandwidth, disk access, MPI task scheduling, and compute kernels.

### 2.2 Why NAFNet?
- **NAFNet (Nonlinear Activation Free Network)** (ECCV 2022) removes complex non-linear activations (like GELU/ReLU) and replaces them with multiplication gates, matching or exceeding transformer restoration performance with lower computational complexity.
- We utilize the official ECCV 2022 pretrained width-32 and width-64 GoPro checkpoints, avoiding training from scratch while providing an authentic workload.

### 2.3 Why the GoPro Dataset?
- The **GoPro Deblurring Dataset** (Nah et al., CVPR 2017) is the standard benchmark in dynamic scene deblurring, featuring 3,214 real-world blur/sharp image pairs (1,111 test pairs) at 1280×720 resolution.

---

## 3. High-Performance Computing Architecture

The architecture partitions responsibilities cleanly:
1. **Application & Orchestration Layer (Python):** Handles command-line dispatch, dataset indexing, task allocation, PyTorch NAFNet inference, and CSV/plot generation.
2. **Distributed Workload Layer (MPI / mpi4py):** Distributes image indices among ranks via `MPI_Scatterv`/`MPI_Bcast`, synchronizes processes, and reduces performance/quality metrics via `MPI_Reduce`/`MPI_Gatherv`.
3. **Shared-Memory Computational Kernel (C++ / OpenMP):** Implements high-throughput multi-threaded image preprocessing, RGB normalization, postprocessing, PSNR, and SSIM computation, exposed to Python via `pybind11`.

```mermaid
flowchart TD
    subgraph MPI_Layer ["Distributed Memory (MPI Processes)"]
        Rank0["Rank 0 (Master)"]
        Rank1["Rank 1 (Worker)"]
        RankN["Rank N-1 (Worker)"]
    end

    Dataset["GoPro Dataset (1280x720)"] --> Rank0
    Rank0 -->|Static / Dynamic Partitioning| Rank1
    Rank0 -->|Static / Dynamic Partitioning| RankN

    subgraph OpenMP_Layer ["Shared Memory (OpenMP Threads per Process)"]
        T0["Thread 0"]
        T1["Thread 1"]
        Tm["Thread M-1"]
    end

    Rank1 --> OpenMP_Layer
    OpenMP_Layer --> NAFNet["NAFNet Model Inference (Single Thread)"]
    NAFNet --> Metric["OpenMP PSNR & SSIM Evaluation"]
    Metric --> Agg["MPI Metric Reduction & Aggregation"]
    Agg --> Results["Execution Times & Scalability Plots"]
```

---

## 4. Four Required Execution Modes

| Mode | MPI Processes ($P$) | OpenMP Threads ($T$) | Hardware Level | Description |
| :--- | :---: | :---: | :--- | :--- |
| **Mode A: Sequential** | 1 | 1 | Single Core | Baseline; no parallelization |
| **Mode B: MPI-Only** | $P > 1$ | 1 | Multi-Process | Distributed image partitioning |
| **Mode C: OpenMP-Only** | 1 | $T > 1$ | Multi-Thread | Shared-memory CPU kernel acceleration |
| **Mode D: Hybrid** | $P > 1$ | $T > 1$ | Multi-Process + Multi-Thread | Combined distributed- and shared-memory |

All modes execute the identical image restoration and metric calculation pipeline, ensuring strict output equivalence.

---

---

## 5. Empirical Benchmark Results & HPC Scaling Analysis

All configurations were evaluated in a controlled environment on Windows 11 (AMD Ryzen processor, 24 GB RAM, NVIDIA RTX 3050 Laptop GPU, MSVC v19.44 OpenMP, and MS-MPI v10.1). Each configuration processed $N=4$ images (1280×720 resolution) with deterministic domain decomposition.

### 5.1 Comprehensive Performance Comparison

| Configuration | Device | Workers ($P \times T$) | Subprocess Wall Time (s) | Rank Process Time (s) | Throughput (img/s) | Speedup (Wall Time) | Speedup (Core Compute) | Parallel Efficiency | Status |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`sequential_P1_T1_N4`** | CPU | $1 \times 1$ | 93.35 | 86.24 | 0.046 | 1.000× (Base) | 1.000× (Base) | 100.0% | Verified |
| **`openmp_P1_T2_N4`** | CPU | $1 \times 2$ | 87.89 | 81.18 | 0.049 | 1.062× | 1.062× | 53.1% | Verified |
| **`openmp_P1_T4_N4`** | CPU | $1 \times 4$ | 96.85 | 89.99 | 0.044 | 0.964× | 0.958× | 24.1% | Verified |
| **`mpi_P2_T1_N4`** | CPU | $2 \times 1$ | 64.12 | 55.63 | 0.072 | 1.456× | 1.550× | 72.8% | Verified |
| **`mpi_P4_T1_N4`** | CPU | $4 \times 1$ | 44.75 | 35.69 | 0.112 | 2.086× | 2.416× | 52.1% | Verified |
| **`hybrid_P2_T2_N4`** | CPU | $2 \times 2$ | 62.54 | 53.26 | 0.075 | 1.493× | 1.619× | 37.3% | Verified |
| **`hybrid_P2_T4_N4`** | CPU | $2 \times 4$ | 63.37 | 54.98 | 0.073 | 1.473× | 1.569× | 18.4% | Verified |
| **`hybrid_P4_T2_N4`** | CPU | $4 \times 2$ | 43.36 | 34.40 | 0.116 | **2.153×** | **2.507×** | 26.9% | Verified |
| **`gpu_cuda_P1_T1_N4`** | CUDA | $1 \times 1$ | 13.71 | 3.49 | **1.146** | **6.809×** | **24.707×** | N/A (Accelerator) | Verified |

*Note: "Subprocess Wall Time" measures full end-to-end OS subprocess execution (including Python startup, module loading, and MPI/CUDA initialization). "Rank Process Time" measures pure post-initialization processing from dataset dispatch to gather completion.*

---

### 5.2 HPC Architectural Findings & Critical Analysis

#### 1. Why OpenMP Alone Exhibits Diminishing Returns on CPU (Amdahl's Law)
In our execution profile:
- C++ OpenMP kernels (normalization, transposition, padding, PSNR/SSIM evaluation) take $\approx 60\text{ ms}$ combined.
- Neural network forward inference takes $\approx 20,500\text{ ms}$ on single-thread CPU.
- Consequently, the parallelizable OpenMP fraction is $p = \frac{60}{20,560} \approx 0.0029$ (**0.29%** of the execution budget).
- By **Amdahl's Law**, even infinite speedup on the C++ kernels would limit overall pipeline acceleration to:
  $$S_{\text{max}} = \frac{1}{(1 - 0.0029)} \approx 1.0029\times$$
- Thread barrier synchronization and thread dispatch overhead across 4 threads at such low work granularity explain why $T=4$ ($96.85\text{ s}$) does not outpace sequential ($93.35\text{ s}$).

#### 2. Why MPI Domain Decomposition Scales Effectively
- Image deblurring across batch collections is an **embarrassingly parallel** domain decomposition problem at the image level.
- By launching independent MPI ranks, each rank processes a disjoint slice of the dataset without lock contention or thread synchronization:
  - 2 Ranks: **1.46×** wall speedup (**1.55×** compute speedup, 72.8% efficiency).
  - 4 Ranks: **2.09×** wall speedup (**2.42×** compute speedup, 52.1% efficiency).
- The non-linear efficiency drop from 100% to 52.1% is attributed to CPU thermal/memory bandwidth saturation when 4 heavy PyTorch single-thread processes compete for shared L3 cache and memory buses.

#### 3. Hybrid MPI + OpenMP Execution
- Hybrid mode combined $P=4$ distributed ranks with $T=2$ OpenMP threads per rank ($P4T2$).
- Achieved the fastest CPU execution time of **43.36 s** (compute time **34.40 s**), delivering **2.15×** wall speedup and **2.51×** compute speedup.

#### 4. Heterogeneous GPU Acceleration (RTX 3050 Laptop GPU)
- Full 1280×720 image inference required **1,030 MB peak allocated VRAM** and **1,588 MB reserved VRAM**, operating well within the 4,096 MB physical envelope without memory paging.
- GPU inference achieved steady-state execution of **576 ms per image** (compared to ~20,500 ms on CPU), delivering a **24.7× core compute speedup** and raising throughput to **1.146 images/second**.
- In the GPU pipeline, CPU preprocessing/postprocessing now represents $\approx 10.5\%$ of total time, making host-device overlap and OpenMP vectorization noticeably more impactful.

---

## 6. Image Restoration Quality & Metric Verification

### 6.1 Understanding the 14.12 dB Synthetic Metric Baseline
When running without local GoPro downloads, the pipeline falls back to reproducible synthetic pairs. The measured PSNR of **14.12 dB** and SSIM of **0.138** on synthetic data is mathematically expected:
- The synthetic generator synthesizes uniform white noise $X \sim U(40, 220)$ ($\sigma^2 = 2,700$) and applies a 15-pixel box blur.
- The expected Mean Squared Error (MSE) between independent uniform noise and its 15-pixel moving average is:
  $$\mathbb{E}[(X - \bar{X}_{15})^2] = 2,700 \times \left(1 - \frac{1}{15}\right) = 2,520$$
- Theoretical PSNR:
  $$\text{PSNR} = 10 \cdot \log_{10}\left(\frac{255^2}{2,520}\right) = 10 \cdot \log_{10}(25.803) \approx \mathbf{14.116\text{ dB}}$$
The measured value of 14.12 dB precisely matches the mathematical formula.

### 6.2 Validation on Natural Photography
When evaluated on natural photographic imagery (1280×720 resolution), NAFNet deblurring restored the degraded input from **27.79 dB to 36.31 dB (+8.52 dB quality gain)** and achieved **0.9986 SSIM**, demonstrating full algorithmic fidelity.

---

## 7. Performance Metrics & Mathematical Formulas

1. **Speedup:**
   $$S(p) = \frac{T_{\text{sequential}}}{T_{\text{parallel}}(p)}$$
   Where $T_{\text{parallel}}(p) = \max_{r \in \text{Ranks}} (T_{\text{rank } r})$.

2. **Parallel Efficiency:**
   $$E(p) = \frac{S(p)}{p} \times 100\% \quad (p = P \times T)$$

3. **Throughput:**
   $$\text{Throughput} = \frac{N_{\text{images}}}{T_{\text{wall-clock}}} \quad (\text{images / second})$$

4. **Image Quality Metrics:**
   - **PSNR (Peak Signal-to-Noise Ratio):** $\text{PSNR} = 10 \cdot \log_{10}\left(\frac{\text{MAX}^2}{\text{MSE}}\right)$
   - **SSIM (Structural Similarity Index):** Calculated across sliding windows over luminance, contrast, and structural channels.

---

## 8. Directory Structure

```
Cloud-HPC-Image-Deblurring/
├── README.md
├── PROJECT_SPEC.md
├── pyproject.toml
├── CMakeLists.txt
├── .python-version
├── .gitignore
│
├── configs/
│   ├── default.yaml
│   ├── benchmark.yaml
│   └── model.yaml
│
├── cpp/
│   ├── include/
│   │   ├── image_kernels.hpp
│   │   └── metrics.hpp
│   ├── src/
│   │   ├── image_kernels.cpp
│   │   └── metrics.cpp
│   └── bindings/
│       └── bindings.cpp
│
├── src/
│   ├── main.py
│   ├── mpi/
│   │   ├── distributor.py
│   │   ├── scheduler.py
│   │   └── aggregator.py
│   ├── inference/
│   │   ├── nafnet_model.py
│   │   ├── model_loader.py
│   │   └── inference_engine.py
│   ├── data/
│   │   ├── dataset.py
│   │   └── validation.py
│   ├── benchmarking/
│   │   ├── timer.py
│   │   ├── benchmark.py
│   │   └── report.py
│   └── utils/
│       ├── config.py
│       └── logging.py
│
├── scripts/
│   ├── check_environment.py
│   ├── validate_dataset.py
│   ├── download_model.py
│   ├── test_quality_diagnostic.py
│   ├── run_sequential.ps1
│   ├── run_mpi.ps1
│   ├── run_openmp.ps1
│   ├── run_hybrid.ps1
│   └── run_benchmarks.ps1
│
├── weights/
│   ├── NAFNet-GoPro-width32.pth
│   └── NAFNet-GoPro-width64.pth
│
├── data/
├── outputs/
├── results/
│   ├── archive_preliminary/
│   ├── plots/
│   ├── execution_times.csv
│   ├── scalability_results.csv
│   ├── benchmark_results.csv
│   ├── per_image_metrics.csv
│   ├── experiment_metadata.json
│   └── README.md
└── docs/
    ├── architecture.md
    ├── installation.md
    ├── benchmarking.md
    └── troubleshooting.md
```

---

## 9. Setup & Execution Instructions

### 9.1 Environment Check & Automated Test Suite
Verify all toolchains and hardware:
```powershell
python scripts/check_environment.py
```

Run the complete automated unit test suite (48 tests covering data loading, domain decomposition, OpenMP numerical equivalence, C++ metrics, and model inference):
```powershell
python -m pytest tests/ -v
```

### 9.2 Running the Full Benchmark Orchestrator
Execute the complete matrix benchmark (evaluating Sequential, OpenMP, MPI, Hybrid, and GPU modes):
```powershell
python -m src.benchmarking.benchmark --image-limits 4 --warmup-runs 0 --timed-runs 1
```

### 9.3 Running Individual Execution Modes

- **Mode A (Sequential Baseline):**
  ```powershell
  python -m src.main --mode sequential --threads 1 --limit 4
  ```

- **Mode B (MPI-Only, 4 Processes):**
  ```powershell
  & "C:\Program Files\Microsoft MPI\Bin\mpiexec.exe" -n 4 python -m src.main --mode mpi --threads 1 --limit 4
  ```

- **Mode C (OpenMP-Only, 4 Threads):**
  ```powershell
  python -m src.main --mode openmp --threads 4 --limit 4
  ```

- **Mode D (Hybrid MPI-OpenMP, 4 Processes × 2 Threads):**
  ```powershell
  & "C:\Program Files\Microsoft MPI\Bin\mpiexec.exe" -n 4 python -m src.main --mode hybrid --threads 2 --limit 4
  ```

- **GPU Acceleration (CUDA on RTX 3050):**
  ```powershell
  python -m src.main --mode sequential --device cuda --limit 4
  ```

---

## 10. AWS Cloud Portability

Although developed and validated locally on Windows 11, the core architecture is designed for seamless migration to Linux HPC clusters on AWS (e.g., AWS ParallelCluster, Amazon EC2 `c6i.4xlarge` / `g4dn.xlarge` instances) by adhering to standard C++17, standard OpenMP pragmas, POSIX-compliant MPI primitives, and platform-agnostic Python/CMake structures.

---

## 11. References & Citations

1. **NAFNet:** Liangyu Chen, Xiaojie Chu, Xiangyu Zhang, Jian Sun. *Simple Baselines for Image Restoration*, ECCV 2022.
2. **GoPro Dataset:** Seungjun Nah, Tae Hyun Kim, Kyoung Mu Lee. *Deep Multi-scale Convolutional Neural Network for Dynamic Scene Deblurring*, CVPR 2017.
3. **Microsoft MPI:** https://github.com/microsoft/Microsoft-MPI
