# Benchmarking & Performance Results

This directory contains empirical performance measurements, logs, CSVs, and visualization plots generated across all execution modes:

- `execution_times.csv`: Detailed phase breakdowns (preprocessing, inference, postprocessing, metric computation, MPI communication).
- `benchmark_results.csv`: Aggregated speedup and parallel efficiency across process/thread configurations.
- `per_image_metrics.csv`: PSNR and SSIM scores per image against ground-truth sharp targets.
- `scalability_results.csv`: Strong and weak scaling evaluation data.
- `plots/`: Generated figures illustrating speedup, efficiency, throughput, and communication overhead.
