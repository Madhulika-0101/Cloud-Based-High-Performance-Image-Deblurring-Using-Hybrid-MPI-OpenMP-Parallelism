"""Demonstration script: Submitting a natural image to the HPC Deblurring API."""

import sys
import time
import json
from pathlib import Path
import cv2
import numpy as np

# Ensure project root is in path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient
from src.api.app import app


def create_sample_natural_scene(H=256, W=256):
    """Generates a reproducible 256x256 test image pair with motion blur."""
    from src.data.dataset import GoProDataset
    blur_rgb, sharp_rgb, _ = GoProDataset.create_synthetic_pair(H=H, W=W, seed=100)
    blur_bgr = cv2.cvtColor(blur_rgb, cv2.COLOR_RGB2BGR)
    sharp_bgr = cv2.cvtColor(sharp_rgb, cv2.COLOR_RGB2BGR)
    return blur_bgr, sharp_bgr



def main():
    print("=" * 70)
    print("      LIVE DEMONSTRATION: HPC DEBLURRING FASTAPI BACKEND        ")
    print("=" * 70)

    # 1. Generate sample image
    print("\n[Step 1] Generating 256x256 test image with motion blur...")
    blur_bgr, sharp_bgr = create_sample_natural_scene(256, 256)
    _, blur_encoded = cv2.imencode(".png", blur_bgr)
    _, sharp_encoded = cv2.imencode(".png", sharp_bgr)

    client = TestClient(app)

    # 2. Check API health & telemetry
    print("\n[Step 2] Querying /api/health and /api/system...")
    health_resp = client.get("/api/health")
    print(f"Health Response ({health_resp.status_code}):", json.dumps(health_resp.json(), indent=2))

    # 3. Submit deblurring job with OpenMP 4 threads
    print("\n[Step 3] Submitting image to POST /api/jobs (OpenMP, 4 threads, CPU)...")
    files = {
        "image": ("motion_blur_sample.png", blur_encoded.tobytes(), "image/png"),
        "reference_image": ("sharp_reference.png", sharp_encoded.tobytes(), "image/png"),
    }
    data = {
        "mode": "openmp",
        "processes": 1,
        "threads": 4,
        "device": "cpu",
    }
    submit_resp = client.post("/api/jobs", files=files, data=data)
    print(f"Submit Response ({submit_resp.status_code}):", json.dumps(submit_resp.json(), indent=2))
    job_id = submit_resp.json()["job_id"]

    # 4. Poll status
    print(f"\n[Step 4] Polling status for {job_id}...")
    t0 = time.time()
    while time.time() - t0 < 60:
        status_resp = client.get(f"/api/jobs/{job_id}")
        status_data = status_resp.json()
        print(f"  -> Status: {status_data['status'].upper()} | Stage: {status_data['stage']} | Elapsed: {status_data['elapsed_seconds']}s")
        if status_data["status"] in ["completed", "failed"]:
            break
        time.sleep(0.4)

    # 5. Fetch final results
    print(f"\n[Step 5] Fetching results from GET /api/jobs/{job_id}/result...")
    result_resp = client.get(f"/api/jobs/{job_id}/result")
    result_json = result_resp.json()
    print(json.dumps(result_json, indent=2))

    # 6. Verify and save downloaded output image
    print(f"\n[Step 6] Downloading restored image from /api/jobs/{job_id}/download...")
    dl_resp = client.get(f"/api/jobs/{job_id}/download")
    assert dl_resp.status_code == 200
    demo_out = PROJECT_ROOT / "outputs" / "demo_restored.png"
    with open(demo_out, "wb") as f:
        f.write(dl_resp.content)
    print(f"Successfully saved restored image to: {demo_out} ({len(dl_resp.content)} bytes)")

    print("\n" + "=" * 70)
    print("               DEMONSTRATION COMPLETED SUCCESSFULLY             ")
    print("=" * 70)


if __name__ == "__main__":
    main()
