"""Diagnostic script: Compare restoration quality on synthetic white noise vs. natural photograph.
"""
import os
import sys

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import cv2
import numpy as np
import torch
import deblur_kernels as dk

from src.data.dataset import GoProDataset
from src.inference.model_loader import load_nafnet_model
from src.inference.inference_engine import DeblurInferenceEngine

def main():
    print("=" * 60)
    print("   Image Quality & Restoration Metric Diagnostic")
    print("=" * 60)

    # Load model
    print("[1] Loading NAFNet-GoPro-width32 on CUDA...")
    model = load_nafnet_model("weights/NAFNet-GoPro-width32.pth", device="cuda")
    engine = DeblurInferenceEngine(model, device="cuda", threads=1)

    # 1. Evaluate synthetic white noise
    blur_noise, sharp_noise, _ = GoProDataset.create_synthetic_pair(720, 1280, seed=100)
    b_f32 = blur_noise.astype(np.float32) / 255.0
    s_f32 = sharp_noise.astype(np.float32) / 255.0

    psnr_in_noise = dk.calculate_psnr(b_f32, s_f32, 1.0)
    ssim_in_noise = dk.calculate_ssim(b_f32, s_f32)
    out_noise, t_noise = engine.process_image(blur_noise, sharp_noise)

    print("\n--- Test A: Current Synthetic White Noise ---")
    print(f"Input Blur vs. Sharp:     PSNR = {psnr_in_noise:.2f} dB | SSIM = {ssim_in_noise:.4f}")
    print(f"Deblurred vs. Sharp:      PSNR = {t_noise['psnr']:.2f} dB | SSIM = {t_noise['ssim']:.4f}")
    print(f"Delta (Quality Gain):     PSNR = {t_noise['psnr'] - psnr_in_noise:+.2f} dB | SSIM = {t_noise['ssim'] - ssim_in_noise:+.4f}")

    # 2. Evaluate natural photograph (Grace Hopper sample)
    hopper_path = r"C:\Users\madhu\Downloads\Cloud-HPC-Image-Deblurring\.venv\Lib\site-packages\matplotlib\mpl-data\sample_data\grace_hopper.jpg"
    if os.path.exists(hopper_path):
        orig = cv2.imread(hopper_path)
        orig = cv2.cvtColor(orig, cv2.COLOR_BGR2RGB)
        orig = cv2.resize(orig, (1280, 720))

        # Apply realistic 15px motion blur
        kernel_size = 15
        kernel = np.zeros((kernel_size, kernel_size))
        kernel[int((kernel_size - 1) / 2), :] = np.ones(kernel_size) / kernel_size
        blur_hopper = cv2.filter2D(orig, -1, kernel)

        hb_f32 = blur_hopper.astype(np.float32) / 255.0
        hs_f32 = orig.astype(np.float32) / 255.0
        psnr_in_hop = dk.calculate_psnr(hb_f32, hs_f32, 1.0)
        ssim_in_hop = dk.calculate_ssim(hb_f32, hs_f32)
        out_hop, t_hop = engine.process_image(blur_hopper, orig)

        print("\n--- Test B: Natural Photograph (Grace Hopper, 1280x720) ---")
        print(f"Input Blur vs. Sharp:     PSNR = {psnr_in_hop:.2f} dB | SSIM = {ssim_in_hop:.4f}")
        print(f"Deblurred vs. Sharp:      PSNR = {t_hop['psnr']:.2f} dB | SSIM = {t_hop['ssim']:.4f}")
        print(f"Delta (Quality Gain):     PSNR = {t_hop['psnr'] - psnr_in_hop:+.2f} dB | SSIM = {t_hop['ssim'] - ssim_in_hop:+.4f}")

    print("\n" + "=" * 60)
    print("Diagnostic Complete.")
    print("=" * 60)

if __name__ == "__main__":
    main()
