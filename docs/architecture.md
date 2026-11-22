# System Architecture & HPC Design

## 1. High-Level Architecture

The system implements a hybrid distributed- and shared-memory high-performance computing pipeline tailored for image deblurring:

- **MPI (Distributed Memory):** Manages process topology, task partitioning, image index distribution (static or dynamic work-stealing), and synchronization/metric reduction across independent processes.
- **OpenMP (Shared Memory):** Accelerates CPU-intensive preprocessing (float normalization, padding, channel ordering), postprocessing (denormalization, clipping, format conversion), and image quality calculations (PSNR and SSIM) across CPU threads within each process.
- **Inference Engine:** Executes the pretrained NAFNet neural network checkpoint with strictly controlled thread counts (`torch.set_num_threads(1)`) to avoid thread contention and oversubscription.

```mermaid
flowchart TD
    Dataset[GoPro Deblurring Dataset] --> MPI_Dist[MPI Master Rank 0: Workload Distribution]
    MPI_Dist -->|MPI_Scatter / MPI_Bcast| Rank0[MPI Rank 0]
    MPI_Dist -->|MPI_Scatter / MPI_Bcast| Rank1[MPI Rank 1]
    MPI_Dist -->|MPI_Scatter / MPI_Bcast| RankN[MPI Rank N-1]

    subgraph Process [Each MPI Process]
        Load[Load Assigned Images] --> OMP_Pre[OpenMP Parallel Preprocessing]
        OMP_Pre --> NAFNet[NAFNet Pretrained Inference]
        NAFNet --> OMP_Post[OpenMP Parallel Postprocessing]
        OMP_Post --> OMP_Metric[OpenMP PSNR / SSIM Calculation]
    end

    Rank0 --> Process
    Rank1 --> Process
    RankN --> Process

    Process --> MPI_Gather[MPI_Gather / MPI_Reduce to Rank 0]
    MPI_Gather --> Report[Aggregated CSVs & Performance Report]
```

## 2. Four Execution Modes

1. **Sequential (Baseline):** 1 process × 1 OpenMP thread.
2. **MPI-only:** $P$ processes × 1 OpenMP thread.
3. **OpenMP-only:** 1 process × $T$ OpenMP threads.
4. **Hybrid MPI+OpenMP:** $P$ processes × $T$ OpenMP threads per process.

## 3. Communication vs. Computation Breakdown

The pipeline explicitly instruments:
- $T_{\text{comm}}$: MPI broadcast, scattering, gathering, and reduction barriers.
- $T_{\text{comp}}$: Preprocessing, model inference, postprocessing, and evaluation.
Total distributed execution time is determined by $\max_{r} (T_{\text{total}, r})$ across all MPI ranks $r$.
