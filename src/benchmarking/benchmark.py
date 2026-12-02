"""
benchmark.py — Full benchmark orchestration for Cloud-HPC Image Deblurring.

This script systematically runs all execution modes (sequential, openmp, mpi, hybrid)
across a matrix of configurations (threads × processes × image-count), collects timing
data via subprocess calls, and produces consolidated CSVs + plots.

HPC Architecture notes:
  - For MPI modes we MUST launch via mpiexec (not Python multiprocessing) so that the
    MS-MPI runtime initialises proper inter-rank communication channels.
  - For OpenMP-only/sequential modes we launch a plain Python subprocess so we don't
    pay the MPI process-spawn overhead.
  - Each configuration is run WARMUP_RUNS times (discarded) then TIMED_RUNS times and
    the median wall-clock time is recorded — this neutralises OS page-cache and JIT
    effects on the first run.
"""

import argparse
import csv
import json
import logging
import os
import statistics
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [BENCHMARK] %(levelname)s — %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("benchmark")

# ---------------------------------------------------------------------------
# Constants / defaults
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parents[2]  # …/Cloud-HPC-Image-Deblurring
PYTHON = sys.executable                             # same interpreter we're running in
MPIEXEC = r"C:\Program Files\Microsoft MPI\Bin\mpiexec.exe"
RESULTS_DIR = PROJECT_ROOT / "results"
PLOTS_DIR = RESULTS_DIR / "plots"

WARMUP_RUNS = 1   # discarded
TIMED_RUNS = 2    # median is taken


# ---------------------------------------------------------------------------
# Configuration matrix
# ---------------------------------------------------------------------------
@dataclass
class BenchmarkConfig:
    mode: str           # sequential | openmp | mpi | hybrid
    num_procs: int      # MPI ranks
    num_threads: int    # OpenMP threads per rank
    image_limit: int    # number of images to process
    device: str = "cpu" # cpu | cuda
    label: str = ""     # human-readable label (auto-filled)

    def __post_init__(self):
        if not self.label:
            dev_tag = f"_{self.device.upper()}" if self.device != "cpu" else ""
            self.label = f"{self.mode}_P{self.num_procs}_T{self.num_threads}_N{self.image_limit}{dev_tag}"


def build_config_matrix(image_limits: List[int], include_gpu: bool = True) -> List[BenchmarkConfig]:
    """
    Returns the Cartesian product of configurations described in
    configs/benchmark.yaml, plus an optional GPU baseline.
    """
    configs: List[BenchmarkConfig] = []
    for n in image_limits:
        # 1. Sequential baseline — single process, single thread (CPU)
        configs.append(BenchmarkConfig("sequential", 1, 1, n, device="cpu"))

        # 2. OpenMP-only — single process, vary threads (2, 4)
        for t in [2, 4]:
            configs.append(BenchmarkConfig("openmp", 1, t, n, device="cpu"))

        # 3. MPI-only — vary ranks (2, 4), single thread
        for p in [2, 4]:
            configs.append(BenchmarkConfig("mpi", p, 1, n, device="cpu"))

        # 4. Hybrid — vary ranks × threads (2×2, 2×4, 4×2)
        for p, t in [(2, 2), (2, 4), (4, 2)]:
            configs.append(BenchmarkConfig("hybrid", p, t, n, device="cpu"))

        # 5. GPU Acceleration (CUDA)
        if include_gpu:
            configs.append(BenchmarkConfig("sequential", 1, 1, n, device="cuda", label=f"gpu_cuda_P1_T1_N{n}"))

    return configs


# ---------------------------------------------------------------------------
# Subprocess launchers
# ---------------------------------------------------------------------------
def build_command(cfg: BenchmarkConfig, checkpoint: str, dataset: str, output_dir: Path = RESULTS_DIR) -> List[str]:
    """
    Build the exact command list to run one configuration.

    For MPI modes (mpi, hybrid) we prefix with mpiexec.
    For non-MPI modes (sequential, openmp) we run Python directly.
    """
    base_args = [
        "-m", "src.main",
        "--mode", cfg.mode,
        "--threads", str(cfg.num_threads),
        "--limit", str(cfg.image_limit),
        "--checkpoint", checkpoint,
        "--dataset", dataset,
        "--device", cfg.device,
        "--output_dir", str(output_dir),
        # Don't save images during benchmarking — reduces I/O noise
    ]

    if cfg.mode in ("mpi", "hybrid"):
        cmd = [
            MPIEXEC,
            "-wdir", str(PROJECT_ROOT),
            "-n", str(cfg.num_procs),
            PYTHON,
        ] + base_args
    else:
        cmd = [PYTHON] + base_args

    return cmd


def run_once(cmd: List[str], cwd: Path, env: dict) -> Tuple[float, bool, str]:
    """
    Execute *cmd* and return (wall_time_seconds, success, stderr_tail).
    Wall time is measured from just before Popen to process exit.
    """
    t0 = time.perf_counter()
    try:
        result = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=600,   # 10-minute hard limit per run
        )
        elapsed = time.perf_counter() - t0
        success = result.returncode == 0
        stderr_tail = result.stderr[-500:] if result.stderr else ""
        if not success:
            log.warning("Process returned code %d. stderr tail:\n%s", result.returncode, stderr_tail)
        return elapsed, success, stderr_tail
    except subprocess.TimeoutExpired:
        return 600.0, False, "TIMEOUT"
    except Exception as exc:
        return 0.0, False, str(exc)


def run_configuration(cfg: BenchmarkConfig, checkpoint: str, dataset: str,
                      warmup_runs: int = 1, timed_runs: int = 2,
                      output_dir: Path = RESULTS_DIR) -> Dict:
    """
    Run one BenchmarkConfig warmup_runs + timed_runs times, discard warmups,
    and return a dict with timing statistics.
    """
    cmd = build_command(cfg, checkpoint, dataset, output_dir=output_dir)
    env = {**os.environ, "PYTHONPATH": str(PROJECT_ROOT)}

    log.info("=" * 70)
    log.info("CONFIG: %s (Device: %s)", cfg.label, cfg.device.upper())
    log.info("CMD   : %s", " ".join(cmd))
    log.info("=" * 70)

    # --- Warmup runs (discarded) ---
    for w in range(warmup_runs):
        log.info("  Warmup %d/%d …", w + 1, warmup_runs)
        t, ok, err = run_once(cmd, PROJECT_ROOT, env)
        log.info("  Warmup done in %.2f s (ok=%s)", t, ok)

    # --- Timed runs ---
    timed_times: List[float] = []
    all_ok = True
    for r in range(timed_runs):
        log.info("  Timed run %d/%d …", r + 1, timed_runs)
        t, ok, err = run_once(cmd, PROJECT_ROOT, env)
        log.info("  Timed run done in %.2f s (ok=%s)", t, ok)
        if ok:
            timed_times.append(t)
        else:
            all_ok = False

    if not timed_times:
        # All runs failed — record sentinel values
        return {
            **asdict(cfg),
            "mean_wall_s": -1.0,
            "median_wall_s": -1.0,
            "min_wall_s": -1.0,
            "max_wall_s": -1.0,
            "stdev_wall_s": -1.0,
            "throughput_img_per_s": -1.0,
            "status": "FAILED",
        }

    mean_t = statistics.mean(timed_times)
    median_t = statistics.median(timed_times)
    min_t = min(timed_times)
    max_t = max(timed_times)
    stdev_t = statistics.stdev(timed_times) if len(timed_times) > 1 else 0.0
    throughput = cfg.image_limit / median_t if median_t > 0 else 0.0

    return {
        **asdict(cfg),
        "mean_wall_s": round(mean_t, 4),
        "median_wall_s": round(median_t, 4),
        "min_wall_s": round(min_t, 4),
        "max_wall_s": round(max_t, 4),
        "stdev_wall_s": round(stdev_t, 4),
        "throughput_img_per_s": round(throughput, 6),
        "status": "OK" if all_ok else "PARTIAL",
    }


# ---------------------------------------------------------------------------
# CSV writer
# ---------------------------------------------------------------------------
FIELDNAMES = [
    "label", "mode", "device", "num_procs", "num_threads", "image_limit",
    "mean_wall_s", "median_wall_s", "min_wall_s", "max_wall_s",
    "stdev_wall_s", "throughput_img_per_s", "status",
]


def append_result(result: Dict, csv_path: Path):
    """Append one result row to the CSV, writing the header if file is new."""
    write_header = not csv_path.exists()
    with open(csv_path, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES, extrasaction="ignore")
        if write_header:
            writer.writeheader()
        writer.writerow(result)


# ---------------------------------------------------------------------------
# Speedup / efficiency calculation
# ---------------------------------------------------------------------------
def compute_derived_metrics(results: List[Dict]) -> List[Dict]:
    """
    For each result, compute:
      - speedup  = T_sequential_CPU(same N) / T_median
      - efficiency = speedup / (num_procs * num_threads)
    Returns enriched copies (originals unmodified).
    """
    # Build a lookup: image_limit → sequential median time (on CPU)
    seq_time: Dict[int, float] = {}
    for r in results:
        if r["mode"] == "sequential" and r.get("device", "cpu") == "cpu" and r["median_wall_s"] > 0:
            seq_time[r["image_limit"]] = r["median_wall_s"]

    enriched = []
    for r in results:
        d = dict(r)
        n = r["image_limit"]
        t_seq = seq_time.get(n, None)
        if t_seq and r["median_wall_s"] > 0:
            speedup = t_seq / r["median_wall_s"]
            total_par = r["num_procs"] * r["num_threads"]
            efficiency = speedup / total_par if total_par > 0 else 0.0
            d["speedup"] = round(speedup, 4)
            d["parallel_efficiency"] = round(efficiency, 4)
        else:
            d["speedup"] = 1.0
            d["parallel_efficiency"] = 1.0 / (r["num_procs"] * r["num_threads"])
        enriched.append(d)
    return enriched


# ---------------------------------------------------------------------------
# Scalability summary CSV
# ---------------------------------------------------------------------------
def write_scalability_csv(results: List[Dict], path: Path):
    """Write a human-friendly scalability table sorted by mode and config."""
    fields = FIELDNAMES + ["speedup", "parallel_efficiency"]
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for r in sorted(results, key=lambda x: (x["image_limit"], x["mode"], x["num_procs"], x["num_threads"])):
            writer.writerow(r)
    log.info("Scalability CSV written → %s", path)


# ---------------------------------------------------------------------------
# Minimal plot generator (matplotlib — if available)
# ---------------------------------------------------------------------------
def generate_plots(results: List[Dict], plots_dir: Path):
    """Generate key performance plots from benchmark results."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np
    except ImportError:
        log.warning("matplotlib not available — skipping plot generation")
        return

    plots_dir.mkdir(parents=True, exist_ok=True)

    # Filter to successful results only
    ok = [r for r in results if r["status"] in ("OK", "PARTIAL") and r["median_wall_s"] > 0]

    if not ok:
        log.warning("No successful results to plot")
        return

    # --- 1. Execution time vs configuration (bar chart) ---
    fig, ax = plt.subplots(figsize=(14, 6))
    labels = [r["label"] for r in ok]
    times = [r["median_wall_s"] for r in ok]
    colors = {"sequential": "#2196F3", "openmp": "#4CAF50", "mpi": "#FF9800", "hybrid": "#9C27B0", "cuda": "#E91E63", "gpu": "#E91E63"}
    bar_colors = ["#E91E63" if r.get("device") == "cuda" else colors.get(r["mode"], "#607D8B") for r in ok]
    bars = ax.bar(range(len(labels)), times, color=bar_colors, edgecolor="black", linewidth=0.5)
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=7)
    ax.set_ylabel("Median Wall Time (s)")
    ax.set_title("Execution Time per Configuration\n(lower = better)")
    ax.grid(axis="y", alpha=0.4)
    # Legend
    from matplotlib.patches import Patch
    legend_elements = [
        Patch(facecolor="#2196F3", label="sequential (CPU)"),
        Patch(facecolor="#4CAF50", label="openmp (CPU)"),
        Patch(facecolor="#FF9800", label="mpi (CPU)"),
        Patch(facecolor="#9C27B0", label="hybrid (CPU)"),
        Patch(facecolor="#E91E63", label="gpu (CUDA)"),
    ]
    ax.legend(handles=legend_elements, loc="upper right")
    plt.tight_layout()
    out = plots_dir / "execution_time_vs_config.png"
    fig.savefig(out, dpi=150)
    plt.close(fig)
    log.info("Plot saved: %s", out)

    # --- 2. Speedup vs number of CPU workers (line chart per N) ---
    image_limits = sorted(set(r["image_limit"] for r in ok))
    fig, ax = plt.subplots(figsize=(10, 6))
    for n in image_limits:
        # Focus on CPU configurations for Amdahl's law scaling
        subset = [r for r in ok if r["image_limit"] == n and r["speedup"] is not None and r.get("device", "cpu") == "cpu"]
        if not subset:
            continue
        # x = total parallelism (procs * threads), y = speedup
        points = sorted(set((r["num_procs"] * r["num_threads"], r["speedup"]) for r in subset))
        if points:
            xs, ys = zip(*points)
            ax.plot(xs, ys, marker="o", label=f"N={n} (CPU)")
    # Ideal speedup reference line
    cpu_results = [r for r in ok if r.get("device", "cpu") == "cpu"]
    if cpu_results:
        max_par = max((r["num_procs"] * r["num_threads"]) for r in cpu_results)
        ideal_x = list(range(1, max_par + 2))
        ax.plot(ideal_x, ideal_x, "k--", linewidth=1, label="Ideal (linear)")
    ax.set_xlabel("Total CPU Parallelism (Procs × Threads)")
    ax.set_ylabel("Speedup over Sequential CPU")
    ax.set_title("Strong Scaling: CPU Speedup vs Parallelism")
    ax.legend()
    ax.grid(alpha=0.4)
    plt.tight_layout()
    out = plots_dir / "speedup_vs_workers.png"
    fig.savefig(out, dpi=150)
    plt.close(fig)
    log.info("Plot saved: %s", out)

    # --- 3. Parallel efficiency (CPU) ---
    fig, ax = plt.subplots(figsize=(10, 6))
    for n in image_limits:
        subset = [r for r in ok if r["image_limit"] == n and r.get("parallel_efficiency") is not None and r.get("device", "cpu") == "cpu"]
        if not subset:
            continue
        points = sorted(set((r["num_procs"] * r["num_threads"], r["parallel_efficiency"]) for r in subset))
        if points:
            xs, ys = zip(*points)
            ax.plot(xs, ys, marker="s", label=f"N={n} (CPU)")
    ax.axhline(1.0, color="k", linestyle="--", linewidth=1, label="Ideal (100%)")
    ax.set_xlabel("Total CPU Parallelism")
    ax.set_ylabel("Parallel Efficiency (Speedup / Parallelism)")
    ax.set_title("Parallel Efficiency")
    ax.set_ylim(0, 1.5)
    ax.legend()
    ax.grid(alpha=0.4)
    plt.tight_layout()
    out = plots_dir / "parallel_efficiency_vs_workers.png"
    fig.savefig(out, dpi=150)
    plt.close(fig)
    log.info("Plot saved: %s", out)

    # --- 4. Throughput comparison ---
    fig, ax = plt.subplots(figsize=(14, 6))
    labels = [r["label"] for r in ok]
    tps = [r["throughput_img_per_s"] for r in ok]
    bar_colors = [colors.get(r["mode"], "#607D8B") for r in ok]
    ax.bar(range(len(labels)), tps, color=bar_colors, edgecolor="black", linewidth=0.5)
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=7)
    ax.set_ylabel("Throughput (images/second)")
    ax.set_title("Throughput per Configuration\n(higher = better)")
    ax.grid(axis="y", alpha=0.4)
    ax.legend(handles=legend_elements, loc="upper left")
    plt.tight_layout()
    out = plots_dir / "throughput_vs_config.png"
    fig.savefig(out, dpi=150)
    plt.close(fig)
    log.info("Plot saved: %s", out)

    # --- 5. Mode comparison (box plot / grouped bar for each N) ---
    mode_order = ["sequential", "openmp", "mpi", "hybrid"]
    n_target = max(image_limits)  # use largest N for the breakdown chart
    subset = [r for r in ok if r["image_limit"] == n_target]
    mode_times = {m: [r["median_wall_s"] for r in subset if r["mode"] == m] for m in mode_order}
    fig, ax = plt.subplots(figsize=(10, 6))
    for i, m in enumerate(mode_order):
        vals = mode_times[m]
        if vals:
            ax.bar(
                [i + j * 0.2 for j in range(len(vals))],
                vals,
                width=0.18,
                color=colors[m],
                label=m if i == 0 or True else "",
                edgecolor="black",
                linewidth=0.5,
            )
    ax.set_title(f"Mode Comparison (N={n_target} images)")
    ax.set_ylabel("Median Wall Time (s)")
    ax.set_xticks([])
    legend_elements2 = [Patch(facecolor=colors[m], label=m) for m in mode_order]
    ax.legend(handles=legend_elements2)
    ax.grid(axis="y", alpha=0.4)
    plt.tight_layout()
    out = plots_dir / "mode_comparison_breakdown.png"
    fig.savefig(out, dpi=150)
    plt.close(fig)
    log.info("Plot saved: %s", out)

    log.info("All plots written to %s", plots_dir)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(
        description="Run the full HPC benchmark suite for image deblurring."
    )
    parser.add_argument(
        "--image-limits", nargs="+", type=int, default=[4, 8],
        help="Image counts to benchmark (default: 4 8). "
             "Use larger values (e.g. 16 50) with the full GoPro dataset."
    )
    parser.add_argument(
        "--checkpoint",
        default=str(PROJECT_ROOT / "weights" / "NAFNet-GoPro-width32.pth"),
        help="Path to NAFNet checkpoint (.pth).",
    )
    parser.add_argument(
        "--dataset",
        default=str(PROJECT_ROOT / "data" / "GoPro"),
        help="Path to GoPro dataset root.",
    )
    parser.add_argument(
        "--modes", nargs="+",
        choices=["sequential", "openmp", "mpi", "hybrid"],
        default=["sequential", "openmp", "mpi", "hybrid"],
        help="Which modes to benchmark.",
    )
    parser.add_argument(
        "--warmup-runs", type=int, default=1,
        help="Number of discarded warmup runs per configuration (default: 1).",
    )
    parser.add_argument(
        "--timed-runs", type=int, default=2,
        help="Number of timed runs to measure median wall time (default: 2).",
    )
    parser.add_argument(
        "--no-gpu", dest="include_gpu", action="store_false", default=True,
        help="Exclude GPU (CUDA) configuration from the benchmark matrix.",
    )
    parser.add_argument(
        "--output-dir", default=str(RESULTS_DIR),
        help="Directory to write results CSVs and plots.",
    )
    parser.add_argument(
        "--skip-plots", action="store_true",
        help="Skip generating matplotlib plots (useful for headless runs).",
    )
    args = parser.parse_args()

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    plots_dir = out_dir / "plots"
    plots_dir.mkdir(parents=True, exist_ok=True)

    csv_path = out_dir / "execution_times.csv"
    scalability_path = out_dir / "scalability_results.csv"

    # --- Build config matrix ---
    all_configs = build_config_matrix(args.image_limits, include_gpu=args.include_gpu)
    # Filter by requested modes (GPU configs have mode='sequential' with device='cuda')
    configs = [c for c in all_configs if c.mode in args.modes]

    log.info("Benchmark suite starting.")
    log.info("  Configurations : %d", len(configs))
    log.info("  Image limits   : %s", args.image_limits)
    log.info("  Modes          : %s", args.modes)
    log.info("  Include GPU    : %s", args.include_gpu)
    log.info("  Checkpoint     : %s", args.checkpoint)
    log.info("  Dataset        : %s", args.dataset)
    log.info("  Results dir    : %s", out_dir)
    log.info("  Warmup / Timed : %d / %d runs each", args.warmup_runs, args.timed_runs)
    log.info("")

    # --- Run all configurations ---
    all_results: List[Dict] = []
    total = len(configs)
    for idx, cfg in enumerate(configs, 1):
        log.info("[%d/%d] Running: %s", idx, total, cfg.label)
        result = run_configuration(cfg, args.checkpoint, args.dataset,
                                   warmup_runs=args.warmup_runs, timed_runs=args.timed_runs,
                                   output_dir=out_dir)
        all_results.append(result)
        append_result(result, csv_path)
        log.info(
            "  → median=%.2fs  throughput=%.4f img/s  status=%s",
            result["median_wall_s"], result["throughput_img_per_s"], result["status"]
        )

    # --- Compute derived metrics (speedup, efficiency) ---
    enriched = compute_derived_metrics(all_results)
    write_scalability_csv(enriched, scalability_path)

    # --- Write metadata ---
    meta = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "image_limits": args.image_limits,
        "modes": args.modes,
        "include_gpu": args.include_gpu,
        "total_configs": total,
        "successful": sum(1 for r in all_results if r["status"] in ("OK", "PARTIAL")),
        "failed": sum(1 for r in all_results if r["status"] == "FAILED"),
        "warmup_runs": args.warmup_runs,
        "timed_runs": args.timed_runs,
        "checkpoint": args.checkpoint,
        "dataset": args.dataset,
    }
    meta_path = out_dir / "experiment_metadata.json"
    with open(meta_path, "w") as f:
        json.dump(meta, f, indent=2)
    log.info("Metadata written → %s", meta_path)

    # --- Generate plots ---
    if not args.skip_plots:
        generate_plots(enriched, plots_dir)

    # --- Summary ---
    log.info("")
    log.info("=" * 70)
    log.info("BENCHMARK COMPLETE")
    log.info("  Execution times CSV  : %s", csv_path)
    log.info("  Scalability CSV      : %s", scalability_path)
    log.info("  Metadata JSON        : %s", meta_path)
    log.info("  Plots directory      : %s", plots_dir)
    log.info("=" * 70)

    # Print a quick ASCII table
    print("\n" + "=" * 80)
    print(f"{'Label':<45} {'MedianT':>8} {'Speedup':>8} {'Effic':>7} {'Status':>8}")
    print("-" * 80)
    for r in sorted(enriched, key=lambda x: (x["image_limit"], x["mode"], x["num_procs"], x["num_threads"])):
        print(
            f"{r['label']:<45} "
            f"{r['median_wall_s']:>8.2f} "
            f"{r.get('speedup', 1.0):>8.3f} "
            f"{r.get('parallel_efficiency', 0.0):>7.3f} "
            f"{r['status']:>8}"
        )
    print("=" * 80)


if __name__ == "__main__":
    main()
