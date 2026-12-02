#!/usr/bin/env python3
"""
Phase 7.3.6 & 7.3.7 — Live EC2 + Remote Windows HPC Worker E2E Verification Script

Submits controlled jobs against the live EC2 API Hub (`http://13.238.195.73`)
while the Windows Compute Worker (`src.worker.client`) is running locally.

Tests:
  1. Homepage HTML + frontend assets load
  2. /api/health & /api/system (verifies api_hub role + worker online telemetry)
  3. Invalid input handling (corrupt.png rejected cleanly with 4xx)
  4. Sequential (1P x 1T) with reference sharp image
  5. OpenMP (1P x 2T) with reference sharp image
  6. MPI (2P x 1T, static) with reference sharp image
  7. Hybrid MPI-OpenMP (2P x 2T, static) with reference sharp image
  8. Result image download, PNG decoding & dimension match verification
  9. Job history (/api/jobs) verification
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import requests

BASE_URL = "http://13.238.195.73"
REPO_ROOT = Path(__file__).resolve().parents[3]
BLUR_PATH = REPO_ROOT / "data" / "browser_tests" / "test_blur.png"
SHARP_PATH = REPO_ROOT / "data" / "browser_tests" / "test_sharp.png"
CORRUPT_PATH = REPO_ROOT / "data" / "browser_tests" / "corrupt.png"
OUT_JSON = Path(__file__).resolve().parent.parent / "docs" / "live_e2e_raw.json"


def wait_for_worker_online(timeout_s: float = 30.0) -> dict:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        r = requests.get(f"{BASE_URL}/api/system", timeout=10)
        r.raise_for_status()
        data = r.json()
        if (data.get("worker") or {}).get("online"):
            return data
        time.sleep(2.0)
    raise RuntimeError("Worker did not come online within timeout")


def run_job(mode: str, processes: int, threads: int, scheduler: str = "static", device: str = "cpu") -> dict:
    t0 = time.perf_counter()
    with open(BLUR_PATH, "rb") as fb, open(SHARP_PATH, "rb") as fs:
        files = {
            "image": ("test_blur.png", fb, "image/png"),
            "reference_image": ("test_sharp.png", fs, "image/png"),
        }
        form = {
            "mode": mode,
            "processes": str(processes),
            "threads": str(threads),
            "device": device,
            "scheduler": scheduler,
        }
        sub = requests.post(f"{BASE_URL}/api/jobs", files=files, data=form, timeout=30)
    if sub.status_code not in (200, 202):
        raise RuntimeError(f"Job submit failed ({mode}): HTTP {sub.status_code} {sub.text}")
    job_id = sub.json()["job_id"]
    print(f"  Submitted {mode} ({processes}P x {threads}T): job_id={job_id}")

    deadline = time.time() + 240.0
    final_status = None
    while time.time() < deadline:
        st = requests.get(f"{BASE_URL}/api/jobs/{job_id}", timeout=15)
        st.raise_for_status()
        sdata = st.json()
        status = sdata.get("status")
        if status in ("completed", "failed"):
            final_status = sdata
            break
        time.sleep(2.0)

    e2e_s = round(time.perf_counter() - t0, 3)
    if not final_status or final_status.get("status") != "completed":
        raise RuntimeError(f"Job {job_id} ({mode}) did not complete: {final_status}")

    res = requests.get(f"{BASE_URL}/api/jobs/{job_id}/result", timeout=15)
    res.raise_for_status()
    rdata = res.json()

    # Download restored image and verify valid PNG + matching dimensions
    dl_url = f"{BASE_URL}/api/jobs/{job_id}/download"
    dl = requests.get(dl_url, timeout=30)
    dl.raise_for_status()
    arr = np.frombuffer(dl.content, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError(f"Downloaded restored image for {job_id} could not be decoded")

    in_img = cv2.imread(str(BLUR_PATH))
    assert img.shape == in_img.shape, f"Dimension mismatch: out={img.shape} vs in={in_img.shape}"

    summary = {
        "mode": mode,
        "processes": processes,
        "threads": threads,
        "scheduler": scheduler,
        "device": device,
        "job_id": job_id,
        "e2e_client_s": e2e_s,
        "output_shape": list(img.shape),
        "download_bytes": len(dl.content),
        "quality_metrics": rdata.get("quality_metrics"),
        "timing_breakdown": rdata.get("timing_breakdown"),
    }
    qm = summary["quality_metrics"] or {}
    tb = summary["timing_breakdown"] or {}
    print(
        f"  PASSED {mode} ({processes}P x {threads}T): e2e={e2e_s}s, "
        f"PSNR={qm.get('psnr_db')} dB, SSIM={qm.get('ssim')}, "
        f"wall={tb.get('total_wall_time_s')}s, comm={tb.get('mpi_comm_ms')}ms, "
        f"net={tb.get('network_transfer_ms')}ms, rss={tb.get('peak_rss_mb')}MB, shape={img.shape}"
    )
    return summary


def main() -> int:
    results: dict = {"base_url": BASE_URL, "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

    print("=== 1. Homepage & Health Checks ===")
    home = requests.get(f"{BASE_URL}/", timeout=10)
    home.raise_for_status()
    assert "<!doctype html" in home.text.lower() or "<html" in home.text.lower()
    health = requests.get(f"{BASE_URL}/api/health", timeout=10).json()
    assert health.get("status") == "healthy"
    results["homepage_len"] = len(home.text)
    results["health"] = health

    print("=== 2. Waiting for Remote Windows Compute Worker Heartbeat ===")
    sys_online = wait_for_worker_online(timeout_s=45.0)
    results["system_with_worker_online"] = sys_online
    print(
        f"  Worker ONLINE: host={sys_online['worker'].get('hostname')}, "
        f"exec_src={sys_online['hpc'].get('execution_source')}, "
        f"mpi={sys_online['hpc'].get('mpi_supported')}, omp={sys_online['hpc'].get('openmp_supported')}"
    )

    print("=== 3. Invalid Input Test (corrupt.png) ===")
    with open(CORRUPT_PATH, "rb") as fc:
        bad_resp = requests.post(
            f"{BASE_URL}/api/jobs",
            files={"image": ("corrupt.png", fc, "image/png")},
            data={"mode": "sequential", "processes": "1", "threads": "1", "device": "cpu"},
            timeout=15,
        )
    print(f"  corrupt.png response: HTTP {bad_resp.status_code} {bad_resp.text[:160]}")
    assert bad_resp.status_code in (400, 422), f"Expected 400/422 for corrupt.png, got {bad_resp.status_code}"
    results["invalid_input_status"] = bad_resp.status_code

    print("=== 4. Executing Controlled Jobs (Sequential, OpenMP, MPI, Hybrid) ===")
    jobs_out = []
    for mode, procs, threads in [
        ("sequential", 1, 1),
        ("openmp", 1, 2),
        ("mpi", 2, 1),
        ("hybrid", 2, 2),
    ]:
        jobs_out.append(run_job(mode, procs, threads, scheduler="static", device="cpu"))
    results["jobs"] = jobs_out

    print("=== 5. History (/api/jobs) Check ===")
    hist = requests.get(f"{BASE_URL}/api/jobs", timeout=15)
    hist.raise_for_status()
    hdata = hist.json()
    results["history_count"] = len(hdata)
    print(f"  /api/jobs returned {len(hdata)} jobs")

    OUT_JSON.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(f"=== ALL LIVE E2E CHECKS PASSED -> {OUT_JSON} ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
