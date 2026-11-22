import os
import sys
import time
import argparse
import numpy as np
from typing import List, Dict, Any

from mpi4py import MPI
import cv2

# Project imports
from src.utils.config import load_yaml, merge_configs
from src.utils.logging import setup_logger
from src.data.dataset import GoProDataset
from src.inference.model_loader import load_nafnet_model
from src.inference.inference_engine import DeblurInferenceEngine
from src.mpi.distributor import WorkloadDistributor
from src.mpi.aggregator import ResultAggregator
from src.mpi.scheduler import DynamicScheduler

def parse_args():
    parser = argparse.ArgumentParser(description="Cloud-Based HPC Image Deblurring (MPI + OpenMP)")
    parser.add_argument("--mode", type=str, choices=["sequential", "mpi", "openmp", "hybrid"],
                        default="sequential", help="Execution mode (sequential, mpi, openmp, hybrid)")
    parser.add_argument("--processes", type=int, default=1, help="Expected MPI process count")
    parser.add_argument("--threads", type=int, default=1, help="OpenMP threads per process")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of images to process")
    parser.add_argument("--dataset", type=str, default="data/GoPro", help="Path to GoPro dataset root")
    parser.add_argument("--split", type=str, default="test", help="Dataset split (train, test)")
    parser.add_argument("--checkpoint", type=str, default="weights/NAFNet-GoPro-width32.pth", help="Model weights path")
    parser.add_argument("--device", type=str, default="cpu", choices=["cpu", "cuda"], help="Inference device")
    parser.add_argument("--scheduler", type=str, default="static", choices=["static", "dynamic"], help="Workload scheduler")
    parser.add_argument("--output_dir", type=str, default="results", help="Directory for benchmark CSVs")
    parser.add_argument("--save_images", action="store_true", help="Save restored output images to disk")
    return parser.parse_args()

def main():
    comm = MPI.COMM_WORLD
    rank = comm.Get_rank()
    size = comm.Get_size()
    args = parse_args()

    # Enforce OpenMP thread settings based on mode
    threads = args.threads
    if args.mode in ["sequential", "mpi"]:
        threads = 1
    os.environ["OMP_NUM_THREADS"] = str(threads)

    logger = setup_logger("HPC_Deblur", rank=rank)

    if rank == 0:
        logger.info("=" * 65)
        logger.info("   Cloud-Based HPC Image Deblurring Pipeline Initialized")
        logger.info("=" * 65)
        logger.info(f"Mode:               {args.mode.upper()}")
        logger.info(f"MPI World Size:     {size} processes")
        logger.info(f"OpenMP Threads:     {threads} threads / process")
        logger.info(f"Total Worker Units: {size * threads}")
        logger.info(f"Inference Device:   {args.device.upper()}")
        logger.info(f"Workload Scheduler: {args.scheduler.upper()}")
        logger.info(f"Checkpoint:         {args.checkpoint}")
        logger.info("=" * 65)

    # 1. Dataset Discovery
    dataset = GoProDataset(root_dir=args.dataset, split=args.split, limit=args.limit)
    total_dataset_images = len(dataset)

    # If dataset folder has no images, fallback to synthetic test samples for reproducible benchmarks
    use_synthetic = False
    if total_dataset_images == 0:
        use_synthetic = True
        total_images = args.limit if (args.limit is not None and args.limit > 0) else 4
        if rank == 0:
            logger.info(f"[INFO] No images in '{args.dataset}/{args.split}'. Using {total_images} reproducible 1280x720 pairs.")
    else:
        total_images = total_dataset_images
        if rank == 0:
            logger.info(f"[INFO] Discovered {total_images} matching pairs in '{args.dataset}/{args.split}'.")

    # 2. Model Loading (isolated timing)
    t_load_start = time.perf_counter()
    model = load_nafnet_model(checkpoint_path=args.checkpoint, width=32, device=args.device)
    engine = DeblurInferenceEngine(model, device=args.device, threads=threads)
    t_load_end = time.perf_counter()
    logger.info(f"Model loaded in {(t_load_end - t_load_start):.2f} s on rank {rank}.")

    comm.Barrier()

    # 3. Workload Partitioning
    if args.scheduler == "static":
        assigned_indices = WorkloadDistributor.get_rank_indices(total_images, rank, size)
    else:
        # Dynamic scheduling
        if rank == 0:
            DynamicScheduler.master_schedule(comm, total_images, chunk_size=1)
            assigned_indices = []
        else:
            assigned_indices = []
            while True:
                chunk = DynamicScheduler.worker_request_tasks(comm)
                if not chunk:
                    break
                assigned_indices.extend(chunk)

    logger.info(f"Assigned {len(assigned_indices)} images to rank {rank}: {assigned_indices}")

    comm.Barrier()
    rank_start_time = time.perf_counter()

    # 4. Processing Loop
    local_results: List[Dict[str, Any]] = []
    save_dir = os.path.join("outputs", "images", args.mode)
    if args.save_images:
        os.makedirs(save_dir, exist_ok=True)

    for idx in assigned_indices:
        if use_synthetic:
            blur_img, sharp_img, img_id = GoProDataset.create_synthetic_pair(H=720, W=1280, seed=idx + 100)
        else:
            blur_img, sharp_img, img_id = dataset.load_pair(idx)

        deblurred_img, metrics = engine.process_image(blur_img, sharp_img, threads=threads)
        metrics["image_id"] = img_id
        local_results.append(metrics)

        if args.save_images:
            out_path = os.path.join(save_dir, f"{img_id}_deblurred.png")
            cv2.imwrite(out_path, cv2.cvtColor(deblurred_img, cv2.COLOR_RGB2BGR))

        logger.info(f"Processed '{img_id}' (Total: {metrics['total_ms']:.1f}ms | PSNR: {metrics['psnr']:.2f}dB | SSIM: {metrics['ssim']:.4f})")

    rank_end_time = time.perf_counter()
    rank_elapsed = rank_end_time - rank_start_time
    logger.info(f"Rank {rank} completed {len(local_results)} images in {rank_elapsed:.2f} s.")

    # 5. Gather & Aggregation
    all_results = comm.gather(local_results, root=0)
    all_rank_times = comm.gather(rank_elapsed, root=0)

    comm.Barrier()

    if rank == 0:
        aggregator = ResultAggregator(output_dir=args.output_dir)
        summary = aggregator.aggregate_and_report(
            mode=args.mode,
            processes=size,
            threads=threads,
            all_rank_results=all_results,
            rank_times=all_rank_times,
            total_wall_time=max(all_rank_times) if all_rank_times else rank_elapsed,
            device=args.device
        )

        logger.info("\n" + "=" * 65)
        logger.info("                 FINAL BENCHMARK SUMMARY                 ")
        logger.info("=" * 65)
        logger.info(f"Execution Mode:       {summary['mode'].upper()}")
        logger.info(f"Processes x Threads:  {summary['processes']} x {summary['threads']} (Total: {summary['total_workers']} workers)")
        logger.info(f"Processed Images:     {summary['total_images']}")
        logger.info(f"Max Rank Wall Time:   {summary['max_rank_time_s']:.2f} s")
        logger.info(f"Throughput:           {summary['throughput_imgs_per_s']:.3f} images/s")
        logger.info(f"Mean Restoration PSNR:{summary['mean_psnr_db']:.2f} dB")
        logger.info(f"Mean Restoration SSIM:{summary['mean_ssim']:.4f}")
        logger.info(f"Mean Preprocessing:   {summary['mean_pre_ms']:.2f} ms")
        logger.info(f"Mean NAFNet Inference:{summary['mean_inf_ms']:.2f} ms")
        logger.info(f"Mean Postprocessing:  {summary['mean_post_ms']:.2f} ms")
        logger.info(f"Mean Metric Compute:  {summary['mean_metric_ms']:.2f} ms")
        logger.info("=" * 65)
        logger.info(f"Results recorded in '{args.output_dir}/benchmark_results.csv' & '{args.output_dir}/per_image_metrics.csv'.")

if __name__ == "__main__":
    main()
