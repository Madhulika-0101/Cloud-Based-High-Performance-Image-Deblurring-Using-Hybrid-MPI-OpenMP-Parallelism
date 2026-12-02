"""HPC Compute Worker Daemon.

Connects to the Cloud API Hub (EC2), polls for pending image deblurring jobs,
executes the genuine HPC pipeline (NAFNet + OpenMP / MPI / Hybrid) on the local
compute node, and posts restored images and micro-benchmark telemetry back to
the cloud.
"""

import os
import sys
import time
import math
import json
import shutil
import socket
import platform
import tempfile
import subprocess
import argparse
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Dict, Any

import cv2
import numpy as np
import psutil
import requests
import torch

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.inference.model_loader import load_nafnet_model
from src.inference.inference_engine import DeblurInferenceEngine

try:
    import deblur_kernels
except ImportError:
    deblur_kernels = None


class HPCWorker:
    """Worker daemon executing HPC deblurring tasks dispatched from the Cloud Hub."""

    def __init__(self, api_url: str, poll_interval: float = 2.0, device: str = "cpu"):
        self.api_url = api_url.rstrip("/")
        self.poll_interval = poll_interval
        self.device = device
        self._checkpoint_path = PROJECT_ROOT / "weights" / "NAFNet-GoPro-width32.pth"
        self._models: Dict[str, Any] = {}
        self._static_caps = self._collect_static_capabilities()

    @staticmethod
    def _detect_cpu_model() -> str:
        cpu_model = platform.processor() or "Unknown CPU"
        if platform.system() == "Windows":
            cpu_model = os.environ.get("PROCESSOR_IDENTIFIER", cpu_model)
        elif os.path.exists("/proc/cpuinfo"):
            try:
                with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
                    for line in f:
                        if "model name" in line:
                            cpu_model = line.split(":", 1)[1].strip()
                            break
            except Exception:
                pass
        return cpu_model

    @staticmethod
    def _find_mpi_launcher() -> Optional[str]:
        if sys.platform == "win32":
            win_msmpi = r"C:\Program Files\Microsoft MPI\Bin\mpiexec.exe"
            if os.path.exists(win_msmpi):
                return win_msmpi
        return shutil.which("mpirun") or shutil.which("mpiexec")

    def _collect_static_capabilities(self) -> Dict[str, Any]:
        mpi_ok = False
        mpi_vendor = "Unavailable"
        launcher = self._find_mpi_launcher()
        try:
            from mpi4py import MPI
            if launcher:
                mpi_ok = True
                mpi_vendor = MPI.Get_library_version()[:60]
            else:
                mpi_vendor = "mpi4py installed, but mpirun/mpiexec launcher missing"
        except Exception as e:
            mpi_vendor = f"Unavailable ({type(e).__name__})"

        cuda_ok = torch.cuda.is_available()
        gpu_vram_mb = None
        cuda_ver = None
        if cuda_ok:
            try:
                gpu_vram_mb = round(torch.cuda.get_device_properties(0).total_memory / (1024**2), 1)
                cuda_ver = torch.version.cuda or "N/A"
            except Exception:
                pass

        cpp_ok = deblur_kernels is not None
        logical_cores = psutil.cpu_count(logical=True) or os.cpu_count() or 1
        physical_cores = psutil.cpu_count(logical=False) or logical_cores

        return {
            "hostname": socket.gethostname(),
            "os_name": f"{platform.system()} {platform.release()}",
            "device_type": "CUDA GPU" if (cuda_ok and self.device == "cuda") else "CPU",
            "cpu_model": self._detect_cpu_model(),
            "cpu_physical_cores": physical_cores,
            "cpu_logical_cores": logical_cores,
            "openmp_supported": cpp_ok,
            "max_openmp_threads": logical_cores,
            "mpi_supported": mpi_ok,
            "mpi_vendor": mpi_vendor,
            "cpp_extension_loaded": cpp_ok,
            "model_checkpoint_available": self._checkpoint_path.exists(),
            "cuda_available": cuda_ok,
            "gpu_name": torch.cuda.get_device_name(0) if cuda_ok else None,
            "gpu_total_vram_mb": gpu_vram_mb,
            "cuda_version": cuda_ver,
        }

    def _build_heartbeat_payload(self) -> Dict[str, Any]:
        mem = psutil.virtual_memory()
        payload = dict(self._static_caps)
        payload.update({
            "cpu_usage_percent": float(psutil.cpu_percent(interval=None)),
            "memory_total_gb": round(mem.total / (1024**3), 2),
            "memory_available_gb": round(mem.available / (1024**3), 2),
            "memory_used_percent": round(mem.percent, 1),
            "model_checkpoint_available": self._checkpoint_path.exists(),
        })
        return payload

    def send_heartbeat(self):
        """Reports worker liveness and HPC capabilities to the Cloud API Hub."""
        url = f"{self.api_url}/api/jobs/worker/heartbeat"
        try:
            requests.post(url, json=self._build_heartbeat_payload(), timeout=5)
        except requests.RequestException:
            pass

    def _get_model(self, device: str = "cpu"):
        """Loads and caches the NAFNet model."""
        if device not in self._models:
            if not self._checkpoint_path.exists():
                raise FileNotFoundError(f"Model checkpoint not found at: {self._checkpoint_path}")
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Loading NAFNet checkpoint ({device.upper()})...")
            self._models[device] = load_nafnet_model(str(self._checkpoint_path), width=32, device=device)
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

    def _run_mpi_subprocess(
        self,
        blur_bytes: bytes,
        sharp_bytes: Optional[bytes],
        mode: str,
        processes: int,
        threads: int,
        device: str,
        scheduler: str,
        log,
    ) -> tuple[bytes, Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
        """Executes genuine multi-process MPI / Hybrid execution via mpirun/mpiexec."""
        launcher = self._find_mpi_launcher()
        if not launcher:
            raise RuntimeError("MPI launcher (mpirun/mpiexec) is not available on this worker.")
        if not self._static_caps.get("mpi_supported"):
            raise RuntimeError(f"MPI runtime is unavailable on worker: {self._static_caps.get('mpi_vendor')}")

        logical_cores = self._static_caps["cpu_logical_cores"]
        if processes > logical_cores:
            raise ValueError(
                f"Requested {processes} MPI processes exceeds worker logical cores ({logical_cores})."
            )
        if processes * threads > logical_cores * 2:
            raise ValueError(
                f"Requested {processes}x{threads}={processes * threads} workers exceeds safe limit ({logical_cores * 2})."
            )

        with tempfile.TemporaryDirectory(prefix="hpc_mpi_job_") as tmpdir:
            tmp = Path(tmpdir)
            in_path = tmp / "input_blur.png"
            out_path = tmp / "restored_deblur.png"
            metrics_path = tmp / "metrics.json"
            ref_path = tmp / "reference_sharp.png"

            in_path.write_bytes(blur_bytes)
            if sharp_bytes is not None:
                ref_path.write_bytes(sharp_bytes)

            cmd = [launcher]
            if sys.platform == "win32":
                cmd.extend(["-wdir", str(PROJECT_ROOT)])
            cmd.extend([
                "-n", str(processes),
                sys.executable, "-m", "src.worker.mpi_runner",
                "--input", str(in_path),
                "--output", str(out_path),
                "--metrics-json", str(metrics_path),
                "--mode", mode,
                "--threads", str(threads),
                "--device", device,
                "--scheduler", scheduler,
                "--checkpoint", str(self._checkpoint_path),
            ])
            if sharp_bytes is not None:
                cmd.extend(["--reference", str(ref_path)])

            env = {**os.environ, "PYTHONPATH": str(PROJECT_ROOT)}
            log(f"Launching genuine MPI execution: {Path(launcher).name} -n {processes} (OpenMP {threads}T/rank, scheduler={scheduler})...")
            proc = subprocess.run(
                cmd,
                cwd=str(PROJECT_ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=300,
            )
            if proc.returncode != 0:
                err_tail = (proc.stderr or proc.stdout or "Unknown MPI error")[-500:]
                raise RuntimeError(f"MPI execution failed (exit {proc.returncode}): {err_tail}")

            if not out_path.exists() or not metrics_path.exists():
                raise RuntimeError("MPI runner completed without producing output image or metrics JSON.")

            restored_bytes = out_path.read_bytes()
            report = json.loads(metrics_path.read_text(encoding="utf-8"))

            log(
                f"MPI finished: {report['mpi_processes']} ranks x {report['openmp_threads']} OpenMP threads "
                f"(scheduler={report['scheduler_effective']}, comm={report['comm_ms']:.1f}ms, "
                f"peak_rss={report['peak_rss_mb']:.0f}MB)."
            )
            if report.get("psnr_db") is not None:
                quality_metrics = {
                    "reference_available": True,
                    "psnr_db": report["psnr_db"],
                    "ssim": report["ssim"],
                    "note": (
                        f"Evaluated via MPI ({report['mpi_processes']}P) + C++ OpenMP ({report['openmp_threads']}T/rank) "
                        f"on {self._static_caps['hostname']}."
                    ),
                }
                log(f"Metrics evaluated: PSNR = {report['psnr_db']} dB, SSIM = {report['ssim']}")
            else:
                quality_metrics = {
                    "reference_available": False,
                    "psnr_db": None,
                    "ssim": None,
                    "note": "Reference image unavailable — PSNR and SSIM cannot be calculated for arbitrary uploaded images.",
                }

            timing_breakdown = {
                "preprocessing_ms": report["preprocessing_ms"],
                "inference_ms": report["inference_ms"],
                "postprocessing_ms": report["postprocessing_ms"],
                "metric_calculation_ms": report["metric_calculation_ms"],
                "total_compute_ms": report["total_compute_ms"],
                "total_wall_time_s": report["total_exec_s"],
                "mpi_comm_ms": report["comm_ms"],
                "peak_rss_mb": report["peak_rss_mb"],
            }
            return restored_bytes, report["image_info"], quality_metrics, timing_breakdown

    def process_job(self, task: Dict[str, Any]):
        """Executes the full HPC compute pipeline for a claimed job."""
        job_id = task["job_id"]
        mode = task.get("mode", "sequential")
        threads = int(task.get("threads", 1))
        processes = int(task.get("processes", 1))
        device = task.get("device", "cpu")
        scheduler = task.get("scheduler", "static")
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
            if deblur_kernels is None:
                raise RuntimeError("Compiled C++ OpenMP extension 'deblur_kernels' is not available on worker.")

            # 1. Download input blurry image
            blur_url = f"{self.api_url}{task['input_blur_url']}"
            log(f"Downloading blurry image from cloud hub: {blur_url}")
            t_dl0 = time.perf_counter()
            resp = requests.get(blur_url, timeout=30)
            resp.raise_for_status()
            blur_bytes = resp.content

            # 2. Download reference sharp image if present
            sharp_bytes = None
            if has_reference and task.get("reference_sharp_url"):
                ref_url = f"{self.api_url}{task['reference_sharp_url']}"
                log("Downloading reference sharp image...")
                r_resp = requests.get(ref_url, timeout=30)
                if r_resp.status_code == 200:
                    sharp_bytes = r_resp.content
            download_ms = (time.perf_counter() - t_dl0) * 1000.0

            # 3. Dispatch according to execution mode
            if mode in ("mpi", "hybrid"):
                if mode == "mpi":
                    threads = 1
                restored_bytes, image_info, quality_metrics, timing_breakdown = self._run_mpi_subprocess(
                    blur_bytes=blur_bytes,
                    sharp_bytes=sharp_bytes,
                    mode=mode,
                    processes=processes,
                    threads=threads,
                    device=device,
                    scheduler=scheduler,
                    log=log,
                )
            else:
                blur_buf = np.frombuffer(blur_bytes, dtype=np.uint8)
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

                sharp_rgb = None
                if sharp_bytes is not None:
                    sharp_buf = np.frombuffer(sharp_bytes, dtype=np.uint8)
                    sharp_bgr = cv2.imdecode(sharp_buf, cv2.IMREAD_COLOR)
                    if sharp_bgr is not None:
                        candidate = cv2.cvtColor(sharp_bgr, cv2.COLOR_BGR2RGB)
                        if candidate.shape == blur_rgb.shape:
                            sharp_rgb = candidate

                if mode == "sequential":
                    threads = 1
                if device == "cpu" and torch.get_num_threads() != 1:
                    torch.set_num_threads(1)
                log(f"Configured C++ OpenMP with {threads} thread(s) (PyTorch threads={torch.get_num_threads()}). Device: {device}.")

                model = self._get_model(device=device)
                engine = DeblurInferenceEngine(model, device=device, threads=threads)

                dummy_sharp = sharp_rgb if sharp_rgb is not None else np.zeros_like(blur_rgb)
                log("Executing C++ OpenMP preprocessing & NAFNet forward pass...")
                deblurred_rgb, timings = engine.process_image(blur_rgb, dummy_sharp, threads=threads)

                if sharp_rgb is not None:
                    psnr_val = round(timings["psnr"], 2)
                    ssim_val = round(timings["ssim"], 4)
                    quality_metrics = {
                        "reference_available": True,
                        "psnr_db": psnr_val,
                        "ssim": ssim_val,
                        "note": f"Evaluated against reference image on {self._static_caps['hostname']} using C++ OpenMP ({threads} threads).",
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

                deblurred_bgr = cv2.cvtColor(deblurred_rgb, cv2.COLOR_RGB2BGR)
                success, encoded_img = cv2.imencode(".png", deblurred_bgr)
                if not success:
                    raise ValueError("Could not encode restored image to PNG.")
                restored_bytes = encoded_img.tobytes()

                timing_breakdown = {
                    "preprocessing_ms": round(timings["pre_ms"], 2),
                    "inference_ms": round(timings["inf_ms"], 2),
                    "postprocessing_ms": round(timings["post_ms"], 2),
                    "metric_calculation_ms": round(timings["metric_ms"], 2),
                    "total_compute_ms": round(timings["total_ms"], 2),
                    "total_wall_time_s": 0.0,
                    "mpi_comm_ms": 0.0,
                    "peak_rss_mb": round(psutil.Process().memory_info().rss / (1024.0 * 1024.0), 1),
                }

            # 4. Post results back to cloud hub
            complete_url = f"{self.api_url}/api/jobs/worker/{job_id}/complete"
            log(f"Uploading restored image and telemetry to cloud hub ({len(restored_bytes)} bytes)...")

            t_ul0 = time.perf_counter()
            files = {
                "restored_image": ("restored_deblur.png", restored_bytes, "image/png"),
            }
            # Include preliminary wall/transfer timings; finalize wall time right before POST
            timing_breakdown["network_transfer_ms"] = round(download_ms, 2)
            timing_breakdown["total_wall_time_s"] = round(time.perf_counter() - t_start, 2)
            data = {
                "quality_metrics": json.dumps(quality_metrics),
                "timing_breakdown": json.dumps(timing_breakdown),
                "logs": json.dumps(logs),
                "image_info": json.dumps(image_info),
            }

            upload_resp = requests.post(complete_url, files=files, data=data, timeout=30)
            upload_resp.raise_for_status()
            upload_ms = (time.perf_counter() - t_ul0) * 1000.0
            total_wall_s = round(time.perf_counter() - t_start, 2)
            print(
                f"[{datetime.now().strftime('%H:%M:%S')}] JOB {job_id} COMPLETED IN {total_wall_s}s "
                f"(upload={upload_ms:.0f}ms)!"
            )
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
        print(f"Worker Host:      {self._static_caps['hostname']} ({self._static_caps['os_name']})")
        print(f"CPU Cores:        {self._static_caps['cpu_physical_cores']}P / {self._static_caps['cpu_logical_cores']}L")
        print(f"C++ OpenMP:       {self._static_caps['openmp_supported']}")
        print(f"MPI Runtime:      {self._static_caps['mpi_supported']} ({self._static_caps['mpi_vendor']})")
        print(f"Poll Interval:    {self.poll_interval}s")
        print(f"Default Device:   {self.device.upper()}")
        print(f"CUDA Available:   {torch.cuda.is_available()}")
        if torch.cuda.is_available():
            print(f"GPU Hardware:     {torch.cuda.get_device_name(0)}")
        print("=" * 65)
        print("Worker is online and listening for cloud deblurring jobs...")
        last_heartbeat = 0.0

        while True:
            try:
                now = time.time()
                if (now - last_heartbeat) >= 8.0:
                    self.send_heartbeat()
                    last_heartbeat = now

                task = self.poll_for_job()
                if task:
                    self.process_job(task)
                    last_heartbeat = 0.0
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
