import os
import sys
import json
import csv
import platform
from datetime import datetime
import matplotlib
matplotlib.use("Agg") # Non-interactive backend for headless plotting
import matplotlib.pyplot as plt
import pandas as pd
import numpy as np

def generate_reports(results_dir: str = "results"):
    os.makedirs(results_dir, exist_ok=True)
    plots_dir = os.path.join(results_dir, "plots")
    os.makedirs(plots_dir, exist_ok=True)

    benchmark_csv = os.path.join(results_dir, "benchmark_results.csv")
    if not os.path.exists(benchmark_csv):
        print(f"[WARN] {benchmark_csv} not found. Cannot generate report plots.")
        return

    df = pd.read_csv(benchmark_csv)
    if df.empty:
        print("[WARN] benchmark_results.csv is empty.")
        return

    # Identify sequential baseline
    seq_rows = df[df["mode"].str.lower() == "sequential"]
    if seq_rows.empty:
        t_seq = df.iloc[0]["max_rank_time_s"]
    else:
        t_seq = seq_rows.iloc[0]["max_rank_time_s"]

    # Calculate speedup and efficiency
    df["speedup"] = t_seq / df["max_rank_time_s"]
    df["efficiency_pct"] = (df["speedup"] / df["total_workers"]) * 100.0

    # Label configurations: e.g. "Seq (1x1)", "MPI (2x1)", "OMP (1x4)", "Hybrid (2x2)"
    labels = []
    for _, row in df.iterrows():
        m = row["mode"].capitalize()
        p = row["processes"]
        t = row["threads"]
        labels.append(f"{m}\n({p}p x {t}t)")
    df["config_label"] = labels

    # Save scalability_results.csv
    scalability_csv = os.path.join(results_dir, "scalability_results.csv")
    df.to_csv(scalability_csv, index=False)
    print(f"[OK] Generated {scalability_csv}")

    # Generate Metadata JSON
    metadata = {
        "timestamp": datetime.now().isoformat(),
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
            "processor": platform.processor(),
            "python_version": sys.version
        },
        "hpc_toolchains": {
            "compiler": "MSVC 19.44 (Visual Studio 2022 Community)",
            "openmp": "Native MSVC /openmp",
            "mpi": "Microsoft MPI v10.1.2 (MS-MPI)",
            "mpi4py": "4.1.2",
            "pybind11": "3.1.0"
        },
        "model": {
            "architecture": "NAFNet-GoPro-width32",
            "checkpoint": "weights/NAFNet-GoPro-width32.pth",
            "parameters": 17111907
        },
        "configurations_evaluated": len(df)
    }
    metadata_json = os.path.join(results_dir, "experiment_metadata.json")
    with open(metadata_json, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=4)
    print(f"[OK] Generated {metadata_json}")

    # Style configuration
    plt.style.use("seaborn-v0_8-whitegrid" if "seaborn-v0_8-whitegrid" in plt.style.available else "default")
    plt.rcParams.update({"font.size": 11, "figure.autolayout": True})

    # Plot 1: Execution Time vs. Worker Configuration
    plt.figure(figsize=(9, 5))
    bars = plt.bar(df["config_label"], df["max_rank_time_s"], color="#2b5c8f", edgecolor="black", width=0.55)
    plt.title("Execution Time vs. Parallel Configuration", fontsize=13, fontweight="bold")
    plt.ylabel("Max Rank Wall-Clock Time (seconds)")
    plt.xlabel("Execution Mode (Processes × Threads)")
    for bar in bars:
        h = bar.get_height()
        plt.text(bar.get_x() + bar.get_width()/2., h + 0.3, f"{h:.2f}s", ha="center", va="bottom", fontsize=10)
    p1 = os.path.join(plots_dir, "execution_time_vs_config.png")
    plt.savefig(p1, dpi=300)
    plt.close()

    # Plot 2: Speedup vs. Total Worker Count
    plt.figure(figsize=(8, 5))
    df_sorted = df.sort_values(by="total_workers")
    plt.plot(df_sorted["total_workers"], df_sorted["speedup"], "o-", color="#e05638", linewidth=2.5, markersize=8, label="Empirical Speedup S(p)")
    max_w = df_sorted["total_workers"].max()
    plt.plot([1, max_w], [1, max_w], "--", color="gray", label="Ideal Linear Speedup")
    plt.title("Speedup vs. Total Worker Count", fontsize=13, fontweight="bold")
    plt.xlabel("Total Worker Count (Processes × Threads)")
    plt.ylabel("Speedup S(p) = T_seq / T_par")
    plt.legend()
    p2 = os.path.join(plots_dir, "speedup_vs_workers.png")
    plt.savefig(p2, dpi=300)
    plt.close()

    # Plot 3: Parallel Efficiency vs. Worker Count
    plt.figure(figsize=(8, 5))
    plt.plot(df_sorted["total_workers"], df_sorted["efficiency_pct"], "s-", color="#2a9d8f", linewidth=2.5, markersize=8)
    plt.axhline(100, color="gray", linestyle="--", alpha=0.7)
    plt.title("Parallel Efficiency vs. Worker Count", fontsize=13, fontweight="bold")
    plt.xlabel("Total Worker Count")
    plt.ylabel("Parallel Efficiency E(p) (%)")
    plt.ylim(0, 110)
    p3 = os.path.join(plots_dir, "parallel_efficiency_vs_workers.png")
    plt.savefig(p3, dpi=300)
    plt.close()

    # Plot 4: Throughput vs. Worker Configuration
    plt.figure(figsize=(9, 5))
    bars = plt.bar(df["config_label"], df["throughput_imgs_per_s"], color="#7b2cbf", edgecolor="black", width=0.55)
    plt.title("Processing Throughput Across Configurations", fontsize=13, fontweight="bold")
    plt.ylabel("Throughput (images / second)")
    for bar in bars:
        h = bar.get_height()
        plt.text(bar.get_x() + bar.get_width()/2., h + 0.002, f"{h:.3f}", ha="center", va="bottom", fontsize=10)
    p4 = os.path.join(plots_dir, "throughput_vs_config.png")
    plt.savefig(p4, dpi=300)
    plt.close()

    # Plot 5: Breakdown: Sequential vs MPI vs OpenMP vs Hybrid
    plt.figure(figsize=(10, 5))
    x = np.arange(len(df))
    w = 0.2
    plt.bar(x - 1.5*w, df["mean_pre_ms"], width=w, label="Preprocessing (ms)", color="#457b9d")
    plt.bar(x - 0.5*w, df["mean_inf_ms"] / 100.0, width=w, label="Inference (ms / 100)", color="#e63946")
    plt.bar(x + 0.5*w, df["mean_post_ms"], width=w, label="Postprocessing (ms)", color="#f4a261")
    plt.bar(x + 1.5*w, df["mean_metric_ms"], width=w, label="Metric Eval (ms)", color="#2a9d8f")
    plt.xticks(x, df["config_label"])
    plt.title("Execution Phase Breakdown by Mode", fontsize=13, fontweight="bold")
    plt.ylabel("Time (ms)")
    plt.legend()
    p5 = os.path.join(plots_dir, "mode_comparison_breakdown.png")
    plt.savefig(p5, dpi=300)
    plt.close()

    # Plot 6: Computation vs Communication Time
    plt.figure(figsize=(9, 5))
    comp_time = df["mean_pre_ms"] + df["mean_inf_ms"] + df["mean_post_ms"] + df["mean_metric_ms"]
    total_time = df["max_rank_time_s"] * 1000.0
    comm_time = np.maximum(0.0, total_time - comp_time)

    plt.bar(df["config_label"], comp_time, label="Computation Time", color="#1d3557", width=0.5)
    plt.bar(df["config_label"], comm_time, bottom=comp_time, label="MPI Comm / Sync Overhead", color="#e76f51", width=0.5)
    plt.title("Computation vs. Communication / Synchronization Overhead", fontsize=13, fontweight="bold")
    plt.ylabel("Time (ms)")
    plt.legend()
    p6 = os.path.join(plots_dir, "comp_vs_comm_overhead.png")
    plt.savefig(p6, dpi=300)
    plt.close()

    print(f"[OK] Generated all 6 benchmark visualizations in '{plots_dir}'.")

if __name__ == "__main__":
    generate_reports()
