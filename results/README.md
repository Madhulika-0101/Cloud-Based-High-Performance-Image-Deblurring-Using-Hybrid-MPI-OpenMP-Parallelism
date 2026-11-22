# Benchmarking & Performance Results

This directory contains empirical performance measurements, logs, CSVs, and visualization plots generated across all execution modes:

- `execution_times.csv`: End-to-end wall-clock time, median, min, max, throughput, and status per evaluated configuration.
- `scalability_results.csv`: Strong scaling speedup and parallel efficiency computed relative to the single-core CPU sequential baseline.
- `benchmark_results.csv`: Isolated rank execution times, total worker units, device metadata, and phase breakdowns (preprocessing, inference, postprocessing, metric evaluation).
- `per_image_metrics.csv`: Per-image PSNR, SSIM, and phase micro-benchmarks against ground-truth targets.
- `experiment_metadata.json`: Platform specifications, toolchain versions, and execution parameters guaranteeing experiment reproducibility.
- `plots/`: Visualization figures illustrating execution times, speedup scaling, parallel efficiency, throughput, and mode breakdowns.
- `archive_preliminary/`: Archived historical and preliminary benchmarking files (preserved for complete audit trail).
