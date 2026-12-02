"""MPI + OpenMP distributed single-image execution runner for HPCWorker.

Launched via `mpirun -n <processes>` (Linux/WSL2) or `mpiexec -n <processes>` (Windows)
for `mpi` and `hybrid` execution modes. Uses genuine mpi4py collective/point-to-point
communication to partition an image into overlapping horizontal strips (with a 64 px
halo to eliminate U-Net boundary seams), process each strip across MPI ranks using
C++ OpenMP kernels + single-threaded PyTorch NAFNet inference, and stitch the exact
original dimensions back on Rank 0.
"""

import os
import sys
import json
import math
import time
import argparse
from pathlib import Path
from typing import Dict, Any, List, Tuple

import cv2
import numpy as np
import psutil
from mpi4py import MPI

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import deblur_kernels
from src.inference.model_loader import load_nafnet_model
from src.inference.inference_engine import DeblurInferenceEngine
from src.mpi.scheduler import DynamicScheduler


def compute_strip_slices(height: int, num_strips: int, halo: int = 64) -> List[Tuple[int, int, int, int]]:
    """Computes (y0_core, y1_core, y0_halo, y1_halo) slices along image height."""
    num_strips = max(1, min(num_strips, max(1, height // 32)))
    base = height // num_strips
    rem = height % num_strips
    slices: List[Tuple[int, int, int, int]] = []
    y = 0
    for i in range(num_strips):
        h_i = base + (1 if i < rem else 0)
        y0_core = y
        y1_core = y + h_i
        y0_halo = max(0, y0_core - halo)
        y1_halo = min(height, y1_core + halo)
        slices.append((y0_core, y1_core, y0_halo, y1_halo))
        y = y1_core
    return slices


def main():
    parser = argparse.ArgumentParser(description="MPI + OpenMP Single-Image Worker Runner")
    parser.add_argument("--input", required=True, help="Path to blurry input image")
    parser.add_argument("--output", required=True, help="Path to write restored PNG")
    parser.add_argument("--metrics-json", required=True, help="Path to write JSON telemetry")
    parser.add_argument("--reference", default=None, help="Optional path to sharp reference image")
    parser.add_argument("--mode", choices=["mpi", "hybrid"], required=True)
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    parser.add_argument("--scheduler", choices=["static", "dynamic"], default="static")
    parser.add_argument("--checkpoint", default="weights/NAFNet-GoPro-width32.pth")
    args = parser.parse_args()

    comm = MPI.COMM_WORLD
    rank = comm.Get_rank()
    size = comm.Get_size()

    threads = 1 if args.mode == "mpi" else max(1, args.threads)
    checkpoint_path = Path(args.checkpoint)
    if not checkpoint_path.is_absolute() and not checkpoint_path.exists():
        candidate = PROJECT_ROOT / checkpoint_path
        if candidate.exists():
            checkpoint_path = candidate

    # Load NAFNet model on every rank (isolated model-load timer)
    t_load0 = time.perf_counter()
    model = load_nafnet_model(checkpoint_path=str(checkpoint_path), width=32, device=args.device)
    engine = DeblurInferenceEngine(model, device=args.device, threads=threads)
    t_load1 = time.perf_counter()
    model_load_s = t_load1 - t_load0

    comm.Barrier()
    t_exec_start = time.perf_counter()

    orig_H = orig_W = C = 0
    blur_rgb = None
    sharp_rgb = None
    meta = None
    scatter_payload = None
    all_strips: List[Tuple[int, int, int, int]] = []

    if rank == 0:
        try:
            blur_bgr = cv2.imread(args.input)
            if blur_bgr is None:
                raise ValueError(f"Could not decode input image: {args.input}")
            blur_rgb = cv2.cvtColor(blur_bgr, cv2.COLOR_BGR2RGB)
            orig_H, orig_W, C = blur_rgb.shape

            if args.reference and os.path.exists(args.reference):
                sharp_bgr = cv2.imread(args.reference)
                if sharp_bgr is not None:
                    candidate = cv2.cvtColor(sharp_bgr, cv2.COLOR_BGR2RGB)
                    if candidate.shape == blur_rgb.shape:
                        sharp_rgb = candidate

            meta = {"ok": True, "H": orig_H, "W": orig_W, "C": C}

            use_dynamic = args.scheduler == "dynamic" and size >= 3
            strip_count = (size - 1) * 2 if use_dynamic else size
            all_strips = compute_strip_slices(orig_H, strip_count, halo=64)

            if not use_dynamic:
                # Pad payload list to world size if image is too small for `size` strips
                scatter_payload = []
                for r in range(size):
                    if r < len(all_strips):
                        y0c, y1c, y0h, y1h = all_strips[r]
                        scatter_payload.append((y0c, y1c, y0h, y1h, np.ascontiguousarray(blur_rgb[y0h:y1h, :, :])))
                    else:
                        scatter_payload.append(None)
        except Exception as exc:
            meta = {"ok": False, "error": str(exc)}

    t_comm0 = time.perf_counter()
    meta = comm.bcast(meta, root=0)
    if not meta.get("ok"):
        raise RuntimeError(meta.get("error", "Rank 0 failed to load input image."))
    orig_H, orig_W, C = meta["H"], meta["W"], meta["C"]
    use_dynamic = args.scheduler == "dynamic" and size >= 3

    local_outputs: List[Tuple[int, int, int, int, np.ndarray]] = []
    local_pre_ms = 0.0
    local_inf_ms = 0.0
    local_post_ms = 0.0
    local_comm_s = 0.0

    if not use_dynamic:
        task_item = comm.scatter(scatter_payload, root=0)
        local_comm_s += time.perf_counter() - t_comm0

        t_comp0 = time.perf_counter()
        if task_item is not None:
            y0c, y1c, y0h, y1h, tile_rgb = task_item
            dummy_sharp = np.zeros_like(tile_rgb)
            restored_tile, tile_timings = engine.process_image(tile_rgb, dummy_sharp, threads=threads)
            local_pre_ms += tile_timings["pre_ms"]
            local_inf_ms += tile_timings["inf_ms"]
            local_post_ms += tile_timings["post_ms"]
            local_outputs.append((y0c, y1c, y0h, y1h, restored_tile))
        local_compute_s = time.perf_counter() - t_comp0
    else:
        # Dynamic Master-Worker scheduling via point-to-point MPI messages
        if rank == 0:
            active_workers = size - 1
            current_idx = 0
            status = MPI.Status()
            while active_workers > 0:
                _ = comm.recv(source=MPI.ANY_SOURCE, tag=DynamicScheduler.TAG_REQUEST, status=status)
                worker_rank = status.Get_source()
                if current_idx < len(all_strips):
                    y0c, y1c, y0h, y1h = all_strips[current_idx]
                    tile_payload = (y0c, y1c, y0h, y1h, np.ascontiguousarray(blur_rgb[y0h:y1h, :, :]))
                    current_idx += 1
                    comm.send(tile_payload, dest=worker_rank, tag=DynamicScheduler.TAG_TASK)
                else:
                    comm.send(None, dest=worker_rank, tag=DynamicScheduler.TAG_TERMINATE)
                    active_workers -= 1
            local_comm_s += time.perf_counter() - t_comm0
            local_compute_s = 0.0
        else:
            local_comm_s += time.perf_counter() - t_comm0
            t_comp_total = 0.0
            while True:
                t_req0 = time.perf_counter()
                comm.send(None, dest=0, tag=DynamicScheduler.TAG_REQUEST)
                status = MPI.Status()
                tile_payload = comm.recv(source=0, tag=MPI.ANY_TAG, status=status)
                local_comm_s += time.perf_counter() - t_req0
                if status.Get_tag() == DynamicScheduler.TAG_TERMINATE or tile_payload is None:
                    break
                t_c0 = time.perf_counter()
                y0c, y1c, y0h, y1h, tile_rgb = tile_payload
                dummy_sharp = np.zeros_like(tile_rgb)
                restored_tile, tile_timings = engine.process_image(tile_rgb, dummy_sharp, threads=threads)
                local_pre_ms += tile_timings["pre_ms"]
                local_inf_ms += tile_timings["inf_ms"]
                local_post_ms += tile_timings["post_ms"]
                local_outputs.append((y0c, y1c, y0h, y1h, restored_tile))
                t_comp_total += time.perf_counter() - t_c0
            local_compute_s = t_comp_total

    t_gather0 = time.perf_counter()
    gathered_outputs = comm.gather(local_outputs, root=0)
    gathered_timings = comm.gather(
        {
            "rank": rank,
            "strips": len(local_outputs),
            "pre_ms": local_pre_ms,
            "inf_ms": local_inf_ms,
            "post_ms": local_post_ms,
            "compute_s": local_compute_s,
            "rss_mb": psutil.Process().memory_info().rss / (1024.0 * 1024.0),
        },
        root=0,
    )
    max_rank_compute_s = comm.reduce(local_compute_s, op=MPI.MAX, root=0)
    max_model_load_s = comm.reduce(model_load_s, op=MPI.MAX, root=0)
    comm.Barrier()
    gather_comm_s = time.perf_counter() - t_gather0

    if rank == 0:
        # Reconstruct full image from core slices (stripping overlap halos)
        reconstructed = np.zeros((orig_H, orig_W, C), dtype=np.uint8)
        for rank_list in gathered_outputs:
            for y0c, y1c, y0h, y1h, tile in rank_list:
                core_start_in_tile = y0c - y0h
                core_end_in_tile = core_start_in_tile + (y1c - y0c)
                reconstructed[y0c:y1c, :, :] = tile[core_start_in_tile:core_end_in_tile, :, :]

        out_bgr = cv2.cvtColor(reconstructed, cv2.COLOR_RGB2BGR)
        ok = cv2.imwrite(args.output, out_bgr)
        if not ok:
            raise IOError(f"Failed to write MPI reconstructed image to {args.output}")

        # OpenMP quality metric evaluation on reconstructed full frame
        metric_ms = 0.0
        psnr_val = None
        ssim_val = None
        if sharp_rgb is not None:
            t_m0 = time.perf_counter()
            rec_hwc = deblur_kernels.normalize_rgb(reconstructed, threads)
            rec_chw = deblur_kernels.hwc_to_chw(rec_hwc, threads)
            sharp_hwc = deblur_kernels.normalize_rgb(sharp_rgb, threads)
            sharp_chw = deblur_kernels.hwc_to_chw(sharp_hwc, threads)
            psnr_val = round(float(deblur_kernels.calculate_psnr(rec_chw, sharp_chw, 1.0, threads)), 2)
            ssim_val = round(float(deblur_kernels.calculate_ssim(rec_chw, sharp_chw, threads)), 4)
            metric_ms = (time.perf_counter() - t_m0) * 1000.0

        total_exec_s = time.perf_counter() - t_exec_start
        pad_H = int(math.ceil(orig_H / 64.0)) * 64
        pad_W = int(math.ceil(orig_W / 64.0)) * 64

        active_ranks = [t for t in gathered_timings if t["strips"] > 0]
        crit_rank = max(active_ranks, key=lambda t: t["compute_s"]) if active_ranks else gathered_timings[0]
        total_rss_mb = sum(t["rss_mb"] for t in gathered_timings)

        report = {
            "mpi_processes": size,
            "openmp_threads": threads,
            "total_workers": size * threads,
            "mpi_vendor": MPI.Get_library_version()[:60],
            "scheduler_effective": "dynamic" if use_dynamic else "static",
            "model_load_s": round(float(max_model_load_s), 3),
            "preprocessing_ms": round(float(crit_rank["pre_ms"]), 2),
            "inference_ms": round(float(crit_rank["inf_ms"]), 2),
            "postprocessing_ms": round(float(crit_rank["post_ms"]), 2),
            "metric_calculation_ms": round(float(metric_ms), 2),
            "comm_ms": round(float((local_comm_s + gather_comm_s) * 1000.0), 2),
            "total_compute_ms": round(float(max_rank_compute_s * 1000.0 + metric_ms), 2),
            "total_exec_s": round(float(total_exec_s), 3),
            "peak_rss_mb": round(float(total_rss_mb), 1),
            "psnr_db": psnr_val,
            "ssim": ssim_val,
            "image_info": {
                "original_height": orig_H,
                "original_width": orig_W,
                "padded_height": pad_H,
                "padded_width": pad_W,
                "channels": C,
            },
            "rank_timings": gathered_timings,
        }
        with open(args.metrics_json, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)


if __name__ == "__main__":
    main()
