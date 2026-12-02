import time
import math
import torch
import numpy as np
from typing import Dict, Any, Tuple, Optional
import deblur_kernels
from src.inference.nafnet_model import NAFNet

class DeblurInferenceEngine:
    """High-Performance Image Deblurring Pipeline.
    Integrates C++ OpenMP kernels (preprocessing, postprocessing, metrics) with NAFNet.
    """
    def __init__(self, model: NAFNet, device: str = "cpu", threads: int = 1):
        self.model = model
        self.device = device
        self.threads = threads
        # Do NOT call deblur_kernels.set_num_threads(threads) here: on Linux,
        # omp_set_num_threads() mutates the shared libgomp state and overrides
        # torch.set_num_threads(1). Each kernel receives `active_threads` directly.
        if self.device == "cpu" and torch.get_num_threads() != 1:
            torch.set_num_threads(1)

    def process_image(
        self,
        blur_uint8: np.ndarray,
        sharp_uint8: np.ndarray,
        threads: Optional[int] = None
    ) -> Tuple[np.ndarray, Dict[str, float]]:
        """Processes a single (H, W, 3) image pair and records micro-benchmarks."""
        active_threads = threads if threads is not None else self.threads
        orig_H, orig_W, C = blur_uint8.shape

        if self.device == "cpu" and torch.get_num_threads() != 1:
            torch.set_num_threads(1)

        # Step 1: OpenMP Preprocessing
        t0 = time.perf_counter()
        # 1.1 Normalize uint8 [0, 255] -> float32 [0.0, 1.0]
        norm_hwc = deblur_kernels.normalize_rgb(blur_uint8, active_threads)
        # 1.2 Reorder HWC -> CHW
        norm_chw = deblur_kernels.hwc_to_chw(norm_hwc, active_threads)
        # 1.3 Pad dimensions to multiple of 64
        pad_H = int(math.ceil(orig_H / 64.0)) * 64
        pad_W = int(math.ceil(orig_W / 64.0)) * 64
        pad_chw = deblur_kernels.pad_image_reflect(norm_chw, pad_H, pad_W, active_threads)
        # 1.4 Wrap in PyTorch Tensor (batch size 1)
        inp_tensor = torch.from_numpy(pad_chw).unsqueeze(0).to(self.device)
        t1 = time.perf_counter()
        pre_time = t1 - t0

        # Step 2: Model Inference
        t2 = time.perf_counter()
        with torch.no_grad():
            out_tensor = self.model(inp_tensor)
        out_pad_chw = out_tensor.squeeze(0).cpu().numpy().astype(np.float32)
        t3 = time.perf_counter()
        inf_time = t3 - t2

        # Step 3: OpenMP Postprocessing
        t4 = time.perf_counter()
        # 3.1 Crop padding back to orig_H x orig_W
        crop_chw = deblur_kernels.crop_image(out_pad_chw, orig_H, orig_W, active_threads)
        # 3.2 Reorder CHW -> HWC
        crop_hwc = deblur_kernels.chw_to_hwc(crop_chw, active_threads)
        # 3.3 Denormalize float32 [0, 1] -> uint8 [0, 255]
        deblurred_uint8 = deblur_kernels.denormalize_rgb(crop_hwc, active_threads)
        t5 = time.perf_counter()
        post_time = t5 - t4

        # Step 4: OpenMP Perceptual Metric Evaluation on the actual restored uint8 image
        t6 = time.perf_counter()
        deblurred_hwc = deblur_kernels.normalize_rgb(deblurred_uint8, active_threads)
        deblurred_chw = deblur_kernels.hwc_to_chw(deblurred_hwc, active_threads)
        sharp_hwc = deblur_kernels.normalize_rgb(sharp_uint8, active_threads)
        sharp_chw = deblur_kernels.hwc_to_chw(sharp_hwc, active_threads)

        psnr_val = deblur_kernels.calculate_psnr(deblurred_chw, sharp_chw, 1.0, active_threads)
        ssim_val = deblur_kernels.calculate_ssim(deblurred_chw, sharp_chw, active_threads)
        t7 = time.perf_counter()
        metric_time = t7 - t6

        total_time = pre_time + inf_time + post_time + metric_time

        timings = {
            "pre_ms": pre_time * 1000.0,
            "inf_ms": inf_time * 1000.0,
            "post_ms": post_time * 1000.0,
            "metric_ms": metric_time * 1000.0,
            "total_ms": total_time * 1000.0,
            "psnr": float(psnr_val),
            "ssim": float(ssim_val)
        }

        return deblurred_uint8, timings
