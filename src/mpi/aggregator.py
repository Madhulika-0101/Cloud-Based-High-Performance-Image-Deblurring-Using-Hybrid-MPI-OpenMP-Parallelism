import os
import csv
import json
import numpy as np
from typing import List, Dict, Any, Optional

class ResultAggregator:
    """Collects, aggregates, and saves performance and image-quality measurements."""
    def __init__(self, output_dir: str = "results"):
        self.output_dir = output_dir
        os.makedirs(self.output_dir, exist_ok=True)

    def aggregate_and_report(
        self,
        mode: str,
        processes: int,
        threads: int,
        all_rank_results: List[List[Dict[str, Any]]],
        rank_times: List[float],
        total_wall_time: float,
        device: str = "cpu"
    ) -> Dict[str, Any]:
        """Processes collected rank outputs and calculates final benchmark statistics."""
        flattened_results = [item for rank_res in all_rank_results for item in rank_res]
        total_images = len(flattened_results)

        # Max rank-local time per HPC specification
        max_rank_time = max(rank_times) if rank_times else total_wall_time
        throughput = (total_images / max_rank_time) if max_rank_time > 0 else 0.0

        psnr_values = [r["psnr"] for r in flattened_results if "psnr" in r and not np.isnan(r["psnr"])]
        ssim_values = [r["ssim"] for r in flattened_results if "ssim" in r and not np.isnan(r["ssim"])]

        mean_psnr = float(np.mean(psnr_values)) if psnr_values else 0.0
        mean_ssim = float(np.mean(ssim_values)) if ssim_values else 0.0

        # Mean phase timings
        mean_pre = float(np.mean([r.get("pre_ms", 0.0) for r in flattened_results])) if flattened_results else 0.0
        mean_inf = float(np.mean([r.get("inf_ms", 0.0) for r in flattened_results])) if flattened_results else 0.0
        mean_post = float(np.mean([r.get("post_ms", 0.0) for r in flattened_results])) if flattened_results else 0.0
        mean_metric = float(np.mean([r.get("metric_ms", 0.0) for r in flattened_results])) if flattened_results else 0.0

        summary = {
            "mode": mode,
            "processes": processes,
            "threads": threads,
            "total_workers": processes * threads,
            "device": device,
            "total_images": total_images,
            "wall_clock_time_s": total_wall_time,
            "max_rank_time_s": max_rank_time,
            "throughput_imgs_per_s": throughput,
            "mean_psnr_db": mean_psnr,
            "mean_ssim": mean_ssim,
            "mean_pre_ms": mean_pre,
            "mean_inf_ms": mean_inf,
            "mean_post_ms": mean_post,
            "mean_metric_ms": mean_metric
        }

        # Save per-image metrics CSV
        try:
            per_image_csv = os.path.join(self.output_dir, "per_image_metrics.csv")
            file_exists = os.path.exists(per_image_csv) and os.path.getsize(per_image_csv) > 0
            with open(per_image_csv, "a", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=[
                    "mode", "processes", "threads", "image_id", "psnr", "ssim",
                    "pre_ms", "inf_ms", "post_ms", "metric_ms", "total_ms"
                ])
                if not file_exists:
                    writer.writeheader()
                for r in flattened_results:
                    row = {
                        "mode": mode,
                        "processes": processes,
                        "threads": threads,
                        "image_id": r.get("image_id", "unknown"),
                        "psnr": r.get("psnr", 0.0),
                        "ssim": r.get("ssim", 0.0),
                        "pre_ms": r.get("pre_ms", 0.0),
                        "inf_ms": r.get("inf_ms", 0.0),
                        "post_ms": r.get("post_ms", 0.0),
                        "metric_ms": r.get("metric_ms", 0.0),
                        "total_ms": r.get("total_ms", 0.0),
                    }
                    writer.writerow(row)

            # Append to benchmark_results.csv
            benchmark_csv = os.path.join(self.output_dir, "benchmark_results.csv")
            bench_exists = os.path.exists(benchmark_csv) and os.path.getsize(benchmark_csv) > 0
            with open(benchmark_csv, "a", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=list(summary.keys()))
                if not bench_exists:
                    writer.writeheader()
                writer.writerow(summary)
        except PermissionError as e:
            print(f"[WARN] Could not write to '{self.output_dir}' due to sandbox file permissions: {e}")

        return summary
