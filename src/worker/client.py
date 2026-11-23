"""HPC Compute Worker Daemon.

Connects to the Cloud API Hub (EC2), polls for pending image deblurring jobs,
executes the genuine HPC pipeline (NAFNet + OpenMP/MPI/CUDA) on the local compute node,
and posts restored images and micro-benchmark telemetry back to the cloud.
"""

import os
import sys
import time
import math
import json
import argparse
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Dict, Any, Tuple

import cv2
import numpy as np
import requests
import torch

# Ensure project root is on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from src.inference.model_loader import load_nafnet_model
from src.inference.inference_engine import DeblurInferenceEngine
import deblur_kernels


class HPCWorker:
    """Worker daemon executing HPC deblurring tasks dispatched from the Cloud Hub."""

    def __init__(self, api_url: str, poll_interval: float = 2.0, device: str = "cpu"):
        self.api_url = api_url.rstrip("/")
        self.poll_interval = poll_interval
        self.device = device
        self._models: Dict[str, Any] = {}

    def _get_model(self, device: str = "cpu"):
        """Loads and caches the NAFNet model."""
        if device not in self._models:
            checkpoint = "weights/NAFNet-GoPro-width32.pth"
            if not os.path.exists(checkpoint):
                raise FileNotFoundError(f"Model checkpoint not found at: {checkpoint}")
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Loading NAFNet checkpoint ({device.upper()})...")
            self._models[device] = load_nafnet_model(checkpoint, width=32, device=device)
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Model loaded and ready.")
        return self._models[device]

    def poll_for_job(self) -> Optional[Dict[str, Any]]:
        """Polls the Cloud API Hub for a pending job."""
        url = f"{self.api_url}/api/jobs/worker/poll"
        try:
            resp = requests.get(url, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                if data.get("has_job"):
                    return data
        except requests.RequestException as e:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Poll connection error: {e}")
        return None

    def process_job(self, task: Dict[str, Any]):
        """Executes the full HPC compute pipeline for a claimed job."""
        job_id = task["job_id"]
        mode = task.get("mode", "sequential")
        threads = task.get("threads", 1)
        processes = task.get("processes", 1)
        device = task.get("device", "cpu")
        has_reference = task.get("has_reference", False)

        print("\n" + "=" * 65)
        print(f"[{datetime.now().strftime('%H:%M:%S')}] CLAIMED JOB: {job_id}")
        print(f"Mode: {mode.upper()} | Workers: {processes}x{threads} | Device: {device.upper()}")
        print("=" * 65)

        logs = []
        def log(msg: str):
            ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
            entry = f"[{ts}] [Worker] {msg}"
            logs.append(entry)
            print(f"  {entry}")

        t_start = time.perf_counter()

        try:
            # 1. Download input blurry image
            blur_url = f"{self.api_url}{task['input_blur_url']}"
            log(f"Downloading blurry image from cloud hub: {blur_url}")
            resp = requests.get(blur_url, timeout=30)
            resp.raise_for_status()

            blur_buf = np.frombuffer(resp.content, dtype=np.uint8)
            blur_bgr = cv2.imdecode(blur_buf, cv2.IMREAD_COLOR)
            if blur_bgr is None:
                raise ValueError("Could not decode downloaded blurry image.")
            blur_rgb = cv2.cvtColor(blur_bgr, cv2.COLOR_BGR2RGB)
            orig_H, orig_W, C = blur_rgb.shape

            pad_H = int(math.ceil(orig_H / 64.0)) * 64
            pad_W = int(math.ceil(orig_W / 64.0)) * 64

            image_info = {
                "original_height": orig_H,
                "original_width": orig_W,
                "padded_height": pad_H,
                "padded_width": pad_W,
                "channels": C,
            }
            log(f"Image decoded: {orig_W}x{orig_H} (padded to {pad_W}x{pad_H})")

            # 2. Download reference sharp image if present
            sharp_rgb = None
            if has_reference and task.get("reference_sharp_url"):
                ref_url = f"{self.api_url}{task['reference_sharp_url']}"
                log("Downloading reference sharp image...")
                r_resp = requests.get(ref_url, timeout=30)
                if r_resp.status_code == 200:
                    sharp_buf = np.frombuffer(r_resp.content, dtype=np.uint8)
                    sharp_bgr = cv2.imdecode(sharp_buf, cv2.IMREAD_COLOR)
                    if sharp_bgr is not None:
                        sharp_rgb = cv2.cvtColor(sharp_bgr, cv2.COLOR_BGR2RGB)

            # 3. Configure OpenMP threads
            if mode in ["sequential", "mpi"]:
                threads = 1
            os.environ["OMP_NUM_THREADS"] = str(threads)
            deblur_kernels.set_num_threads(threads)
            log(f"Configured OpenMP with {threads} thread(s). Device: {device}.")

            # 4. Acquire model & engine
            model = self._get_model(device=device)
            engine = DeblurInferenceEngine(model, device=device, threads=threads)

            # 5. Execute pipeline
            dummy_sharp = sharp_rgb if sharp_rgb is not None else np.zeros_like(blur_rgb)
            log("Executing C++ OpenMP preprocessing & NAFNet forward pass...")
            deblurred_rgb, timings = engine.process_image(blur_rgb, dummy_sharp, threads=threads)

            # 6. Quality Metrics
            if sharp_rgb is not None:
                psnr_val = round(timings["psnr"], 2)
                ssim_val = round(timings["ssim"], 4)
                quality_metrics = {
                    "reference_available": True,
                    "psnr_db": psnr_val,
                    "ssim": ssim_val,
                    "note": f"Evaluated against reference image on compute worker using C++ OpenMP ({threads} threads).",
                }
                log(f"Metrics evaluated: PSNR = {psnr_val} dB, SSIM = {ssim_val}")
            else:
                quality_metrics = {
                    "reference_available": False,
                    "psnr_db": None,
                    "ssim": None,
                    "note": "Reference image unavailable — PSNR and SSIM cannot be calculated for arbitrary uploaded images.",
                }
                timings["metric_ms"] = 0.0

            t_end = time.perf_counter()
            total_wall_s = round(t_end - t_start, 2)

            timing_breakdown = {
                "preprocessing_ms": round(timings["pre_ms"], 2),
                "inference_ms": round(timings["inf_ms"], 2),
                "postprocessing_ms": round(timings["post_ms"], 2),
                "metric_calculation_ms": round(timings["metric_ms"], 2),
                "total_compute_ms": round(timings["total_ms"], 2),
                "total_wall_time_s": total_wall_s,
            }

            # 7. Encode restored image as PNG bytes
            deblurred_bgr = cv2.cvtColor(deblurred_rgb, cv2.COLOR_RGB2BGR)
            success, encoded_img = cv2.imencode(".png", deblurred_bgr)
            if not success:
                raise ValueError("Could not encode restored image to PNG.")
            restored_bytes = encoded_img.tobytes()

            # 8. Post results back to cloud hub
            complete_url = f"{self.api_url}/api/jobs/worker/{job_id}/complete"
            log(f"Uploading restored image and telemetry to cloud hub ({len(restored_bytes)} bytes)...")

            files = {
                "restored_image": ("restored_deblur.png", restored_bytes, "image/png"),
            }
            data = {
                "quality_metrics": json.dumps(quality_metrics),
                "timing_breakdown": json.dumps(timing_breakdown),
                "logs": json.dumps(logs),
                "image_info": json.dumps(image_info),
            }

            upload_resp = requests.post(complete_url, files=files, data=data, timeout=30)
            upload_resp.raise_for_status()
            print(f"[{datetime.now().strftime('%H:%M:%S')}] JOB {job_id} COMPLETED SUCCESSFULLY IN {total_wall_s}s!")
            print("=" * 65 + "\n")

        except Exception as e:
            err_msg = str(e)
            print(f"[ERROR] Worker execution failed: {err_msg}")
            fail_url = f"{self.api_url}/api/jobs/worker/{job_id}/fail"
            try:
                requests.post(fail_url, data={"error": err_msg}, timeout=10)
            except Exception:
                pass

    def run(self):
        """Main daemon polling loop."""
        print("=" * 65)
        print("   Cloud-HPC Deblurring Distributed Worker Daemon")
        print("=" * 65)
        print(f"Cloud API Hub:    {self.api_url}")
        print(f"Poll Interval:    {self.poll_interval}s")
        print(f"Default Device:   {self.device.upper()}")
        print(f"CUDA Available:   {torch.cuda.is_available()}")
        if torch.cuda.is_available():
            print(f"GPU Hardware:     {torch.cuda.get_device_name(0)}")
        print("=" * 65)
        print("Worker is online and listening for cloud deblurring jobs...")

        while True:
            try:
                task = self.poll_for_job()
                if task:
                    self.process_job(task)
                else:
                    time.sleep(self.poll_interval)
            except KeyboardInterrupt:
                print("\n[WORKER] Daemon stopped by user.")
                break
            except Exception as e:
                print(f"[WORKER] Unexpected error in polling loop: {e}")
                time.sleep(self.poll_interval)


def main():
    parser = argparse.ArgumentParser(description="Cloud-HPC Deblurring Distributed Compute Worker")
    parser.add_argument("--api-url", type=str, default="http://13.238.195.73", help="Base URL of the Cloud API Hub")
    parser.add_argument("--poll-interval", type=float, default=2.0, help="Polling interval in seconds")
    parser.add_argument("--device", type=str, default="cpu", choices=["cpu", "cuda"], help="Inference device")
    args = parser.parse_args()

    worker = HPCWorker(api_url=args.api_url, poll_interval=args.poll_interval, device=args.device)
    worker.run()


if __name__ == "__main__":
    main()
