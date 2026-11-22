# Benchmarking & Performance Metrics Methodology

## 1. Core Formulas

### Speedup
$$S(p) = \frac{T_{\text{sequential}}}{T_{\text{parallel}}(p)}$$
Where $T_{\text{sequential}}$ is the execution time of the single-process, single-thread baseline, and $T_{\text{parallel}}(p)$ is the maximum elapsed rank-local wall-clock time under configuration $p$.

### Parallel Efficiency
$$E(p) = \frac{S(p)}{p} \times 100\%$$
Where $p$ is the total worker count (processes $\times$ threads).

### Throughput
$$\text{Throughput} = \frac{\text{Number of Processed Images}}{T_{\text{wall-clock}}} \quad (\text{images/sec})$$

## 2. Experimental Rigor Rules

- **Identical Workload:** Every test configuration evaluates the exact same list of images.
- **Timing Isolation:** Cold start and model checkpoint loading times are reported separately from the benchmark processing loop.
- **Warm-Up:** At least 1 warm-up run is performed before collecting recorded measurements.
- **Distributed Wall-Clock Timing:** Calculated via `MPI_Reduce(MPI_MAX)` or maximum per-rank elapsed timer, avoiding incorrect averages.
- **No Fabricated Data:** Performance dips due to Amdahl's law or memory bandwidth saturation are reported transparently.
