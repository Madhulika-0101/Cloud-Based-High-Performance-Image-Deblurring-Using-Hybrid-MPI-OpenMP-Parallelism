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

## 5. Performance Metrics & Mathematical Formulas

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

## 6. Directory Structure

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
└── docs/
    ├── architecture.md
    ├── installation.md
    ├── benchmarking.md
    └── troubleshooting.md
```

---

## 7. Setup & Execution Instructions

### 7.1 Environment Check
Verify all toolchains and hardware:
```powershell
python scripts/check_environment.py
```

### 7.2 Running Individual Execution Modes

- **Mode A (Sequential Baseline):**
  ```powershell
  .\scripts\run_sequential.ps1 -Limit 10
  ```

- **Mode B (MPI-Only, 2 Processes):**
  ```powershell
  .\scripts\run_mpi.ps1 -Processes 2 -Limit 10
  ```

- **Mode C (OpenMP-Only, 4 Threads):**
  ```powershell
  .\scripts\run_openmp.ps1 -Threads 4 -Limit 10
  ```

- **Mode D (Hybrid MPI-OpenMP, 2 Processes × 2 Threads):**
  ```powershell
  .\scripts\run_hybrid.ps1 -Processes 2 -Threads 2 -Limit 10
  ```

---

## 8. AWS Cloud Portability

Although developed and validated locally on Windows 11, the core architecture is designed for seamless migration to Linux HPC clusters on AWS (e.g., AWS ParallelCluster, Amazon EC2 `c6i.4xlarge` / `g4dn.xlarge` instances) by adhering to standard C++17, standard OpenMP pragmas, POSIX-compliant MPI primitives, and platform-agnostic Python/CMake structures.

---

## 9. References & Citations

1. **NAFNet:** Liangyu Chen, Xiaojie Chu, Xiangyu Zhang, Jian Sun. *Simple Baselines for Image Restoration*, ECCV 2022.
2. **GoPro Dataset:** Seungjun Nah, Tae Hyun Kim, Kyoung Mu Lee. *Deep Multi-scale Convolutional Neural Network for Dynamic Scene Deblurring*, CVPR 2017.
3. **Microsoft MPI:** https://github.com/microsoft/Microsoft-MPI
