"""Benchmark analytics and plot serving routes."""

import os
import re
import json
import csv
from pathlib import Path
from typing import List, Dict, Any
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from src.api.schemas import (
    BenchmarkSummaryResponse,
    BenchmarkConfigRecord,
)

router = APIRouter(prefix="/benchmarks", tags=["Benchmarks"])

RESULTS_DIR = Path("results")


@router.get("", response_model=BenchmarkSummaryResponse)
async def get_benchmark_summary():
    """Returns the official 9-configuration benchmark matrix from results/."""
    csv_path = RESULTS_DIR / "benchmark_results.csv"
    meta_path = RESULTS_DIR / "experiment_metadata.json"

    if not csv_path.exists():
        raise HTTPException(status_code=404, detail="Benchmark results CSV not found.")

    timestamp = "Unknown"
    dataset_name = "GoPro (Synthetic 1280x720 pairs)"
    image_count = 4

    if meta_path.exists():
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
                timestamp = meta.get("timestamp", timestamp)
                dataset_name = meta.get("dataset", dataset_name)
                image_count = meta.get("images_processed", image_count)
        except Exception:
            pass

    raw_rows: List[Dict[str, Any]] = []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            raw_rows.append(row)

    # Find sequential baseline for speedup/efficiency calculation
    seq_time = None
    for row in raw_rows:
        if row.get("mode") == "sequential":
            seq_time = float(row["wall_clock_time_s"])
            break
    if seq_time is None and raw_rows:
        seq_time = float(raw_rows[0]["wall_clock_time_s"])

    records: List[BenchmarkConfigRecord] = []
    for row in raw_rows:
        wall_time = float(row["wall_clock_time_s"])
        workers = int(row["total_workers"])
        speedup = round(seq_time / wall_time, 3) if wall_time > 0 and seq_time else 1.0
        efficiency = round((speedup / workers) * 100.0, 1) if workers > 0 else 100.0

        records.append(
            BenchmarkConfigRecord(
                mode=row["mode"],
                processes=int(row["processes"]),
                threads=int(row["threads"]),
                total_workers=workers,
                device=row["device"],
                total_images=int(row.get("total_images", 4)),
                wall_clock_time_s=round(wall_time, 2),
                max_rank_time_s=round(float(row["max_rank_time_s"]), 2),
                throughput_imgs_per_s=round(float(row["throughput_imgs_per_s"]), 4),
                mean_psnr_db=round(float(row["mean_psnr_db"]), 2),
                mean_ssim=round(float(row["mean_ssim"]), 4),
                mean_pre_ms=round(float(row["mean_pre_ms"]), 2),
                mean_inf_ms=round(float(row["mean_inf_ms"]), 2),
                mean_post_ms=round(float(row["mean_post_ms"]), 2),
                mean_metric_ms=round(float(row["mean_metric_ms"]), 2),
                speedup=speedup,
                parallel_efficiency_percent=efficiency,
            )
        )


    return BenchmarkSummaryResponse(
        timestamp=timestamp,
        dataset_name=dataset_name,
        total_configurations=len(records),
        image_count=image_count,
        configurations=records,
    )


@router.get("/scalability")
async def get_scalability_records():
    """Returns records from results/scalability_results.csv."""
    csv_path = RESULTS_DIR / "scalability_results.csv"
    if not csv_path.exists():
        raise HTTPException(status_code=404, detail="Scalability results CSV not found.")

    records = []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            records.append(row)
    return {"total": len(records), "records": records}


@router.get("/per-image")
async def get_per_image_records():
    """Returns records from results/per_image_metrics.csv."""
    csv_path = RESULTS_DIR / "per_image_metrics.csv"
    if not csv_path.exists():
        raise HTTPException(status_code=404, detail="Per-image metrics CSV not found.")

    records = []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            records.append(row)
    return {"total": len(records), "records": records}


@router.get("/plots/{plot_name}")
async def get_benchmark_plot(plot_name: str):
    """Serves generated benchmark plot PNG files with path traversal guard."""
    if not re.match(r"^[a-zA-Z0-9_\-]+\.png$", plot_name):
        raise HTTPException(status_code=400, detail="Invalid plot filename.")
    plots_dir = (RESULTS_DIR / "plots").resolve()
    plot_file = (plots_dir / plot_name).resolve()
    if not plot_file.is_relative_to(plots_dir) or not plot_file.exists():
        raise HTTPException(status_code=404, detail=f"Plot '{plot_name}' not found.")
    return FileResponse(str(plot_file), media_type="image/png")
