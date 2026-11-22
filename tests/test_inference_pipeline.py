"""Test script for Phase 3 (Image Kernels) and Phase 4 (NAFNet Model Integration).
Validates image loading, preprocessing, model inference, postprocessing, and OpenMP equivalence.
"""

import os
import sys

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import psutil
import numpy as np
import torch
import deblur_kernels

from src.data.dataset import GoProDataset
from src.inference.model_loader import load_nafnet_model
from src.inference.inference_engine import DeblurInferenceEngine

def test_inference_pipeline():
    print("=" * 65)
    print("      Testing Phase 3 & Phase 4: Full Inference Pipeline        ")
    print("=" * 65)

    # 1. Dataset sample
    dataset = GoProDataset(root_dir="data/GoPro", split="test", limit=1)
    if len(dataset) > 0:
        blur, sharp, img_id = dataset.load_pair(0)
        print(f"[DATA] Loaded real GoPro test pair '{img_id}' (Shape: {blur.shape})")
    else:
        blur, sharp, img_id = GoProDataset.create_synthetic_pair(H=720, W=1280, seed=100)
        print(f"[DATA] Created synthetic test pair '{img_id}' (Shape: {blur.shape})")

    assert blur.shape == (720, 1280, 3)
    assert sharp.shape == (720, 1280, 3)

    # 2. Model Loading (CPU with 1 thread per spec)
    print("[MODEL] Loading pretrained NAFNet-GoPro-width32 checkpoint...")
    mem_before = psutil.Process().memory_info().rss / (1024 * 1024)
    model = load_nafnet_model(checkpoint_path="weights/NAFNet-GoPro-width32.pth", device="cpu")
    mem_after = psutil.Process().memory_info().rss / (1024 * 1024)
    print(f"[MODEL] Loaded successfully. RAM usage: {mem_after:.1f} MB (Delta: +{mem_after - mem_before:.1f} MB)")

    # 3. Sequential Execution (1 OpenMP thread)
    print("\n--- Executing Sequential Pipeline (1 OpenMP Thread) ---")
    engine_seq = DeblurInferenceEngine(model, device="cpu", threads=1)
    out_seq, timings_seq = engine_seq.process_image(blur, sharp, threads=1)
    print(f"  Pre-processing:   {timings_seq['pre_ms']:.2f} ms")
    print(f"  Model Inference:  {timings_seq['inf_ms']:.2f} ms")
    print(f"  Post-processing:  {timings_seq['post_ms']:.2f} ms")
    print(f"  Metric Eval:      {timings_seq['metric_ms']:.2f} ms")
    print(f"  Total Time:       {timings_seq['total_ms']:.2f} ms")
    print(f"  Deblurred PSNR:   {timings_seq['psnr']:.2f} dB")
    print(f"  Deblurred SSIM:   {timings_seq['ssim']:.4f}")

    # 4. Multi-Threaded Execution (4 OpenMP threads)
    print("\n--- Executing OpenMP Parallel Pipeline (4 OpenMP Threads) ---")
    engine_par = DeblurInferenceEngine(model, device="cpu", threads=4)
    out_par, timings_par = engine_par.process_image(blur, sharp, threads=4)
    print(f"  Pre-processing:   {timings_par['pre_ms']:.2f} ms")
    print(f"  Model Inference:  {timings_par['inf_ms']:.2f} ms")
    print(f"  Post-processing:  {timings_par['post_ms']:.2f} ms")
    print(f"  Metric Eval:      {timings_par['metric_ms']:.2f} ms")
    print(f"  Total Time:       {timings_par['total_ms']:.2f} ms")
    print(f"  Deblurred PSNR:   {timings_par['psnr']:.2f} dB")
    print(f"  Deblurred SSIM:   {timings_par['ssim']:.4f}")

    # 5. Numerical Equivalence Verification
    print("\n--- Numerical Consistency Verification ---")
    max_diff = np.max(np.abs(out_seq.astype(int) - out_par.astype(int)))
    print(f"  Maximum pixel difference (1-thread vs 4-thread): {max_diff}")
    assert max_diff == 0, "Sequential and OpenMP parallel outputs must be strictly identical!"
    assert out_seq.shape == blur.shape, "Output dimensions must match input dimensions!"
    print("  [PASS] Sequential and Parallel outputs are numerically identical.")

    # 6. Kernel Speedup Verification
    kernel_seq_time = timings_seq['pre_ms'] + timings_seq['post_ms'] + timings_seq['metric_ms']
    kernel_par_time = timings_par['pre_ms'] + timings_par['post_ms'] + timings_par['metric_ms']
    speedup = kernel_seq_time / kernel_par_time
    print(f"  C++ OpenMP Kernels: Sequential {kernel_seq_time:.2f} ms vs 4-Thread {kernel_par_time:.2f} ms (Speedup: {speedup:.2f}x)")

    print("\n" + "=" * 65)
    print("  [ALL TESTS PASSED] Phase 3 & Phase 4 verified successfully!   ")
    print("=" * 65)

if __name__ == "__main__":
    test_inference_pipeline()
