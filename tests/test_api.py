"""Automated unit and integration test suite for the FastAPI HPC Deblurring API."""

import io
import time
import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from src.api.app import app
from src.data.dataset import GoProDataset


@pytest.fixture(scope="module")
def client():
    """Provides a TestClient instance with initialized lifespan."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def synthetic_images():
    """Generates a reproducible 128x128 synthetic test pair as PNG bytes."""
    blur_rgb, sharp_rgb, _ = GoProDataset.create_synthetic_pair(H=128, W=128, seed=42)
    blur_bgr = cv2.cvtColor(blur_rgb, cv2.COLOR_RGB2BGR)
    sharp_bgr = cv2.cvtColor(sharp_rgb, cv2.COLOR_RGB2BGR)

    _, blur_encoded = cv2.imencode(".png", blur_bgr)
    _, sharp_encoded = cv2.imencode(".png", sharp_bgr)

    return blur_encoded.tobytes(), sharp_encoded.tobytes()


# ==============================================================================
# 1. System, Health & Telemetry Endpoint Tests
# ==============================================================================

class TestAPIEndpoints:
    """Verifies read-only API endpoints for health, telemetry, and benchmark records."""

    def test_root_endpoint(self, client):
        resp = client.get("/")
        assert resp.status_code == 200
        data = resp.json()
        assert "Cloud-Based HPC Image Deblurring API" in data["title"]
        assert data["health_check"] == "/api/health"

    def test_health_endpoint(self, client):
        resp = client.get("/api/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "healthy"
        assert data["version"] == "1.0.0"
        assert "timestamp" in data
        assert isinstance(data["hpc_engine_ready"], bool)

    def test_system_telemetry_endpoint(self, client):
        resp = client.get("/api/system")
        assert resp.status_code == 200
        data = resp.json()
        # CPU checks
        assert data["cpu"]["physical_cores"] >= 1
        assert data["cpu"]["logical_cores"] >= 1
        # Memory checks
        assert data["memory"]["total_gb"] > 0
        assert data["memory"]["available_gb"] > 0
        # HPC checks
        assert data["hpc"]["cpp_extension_loaded"] is True
        assert data["hpc"]["openmp_supported"] is True
        assert data["hpc"]["max_openmp_threads"] >= 1

    def test_benchmarks_summary_endpoint(self, client):
        resp = client.get("/api/benchmarks")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_configurations"] == 9
        assert len(data["configurations"]) == 9
        # Check first config is sequential baseline
        first = data["configurations"][0]
        assert first["mode"] == "sequential"
        assert first["processes"] == 1
        assert first["threads"] == 1
        assert first["speedup"] == 1.0

    def test_benchmarks_scalability_endpoint(self, client):
        resp = client.get("/api/benchmarks/scalability")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] > 0
        assert len(data["records"]) == data["total"]

    def test_benchmarks_per_image_endpoint(self, client):
        resp = client.get("/api/benchmarks/per-image")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] > 0
        assert len(data["records"]) == data["total"]

    def test_benchmarks_plot_serving(self, client):
        resp = client.get("/api/benchmarks/plots/speedup_vs_workers.png")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/png"
        assert len(resp.content) > 1000

    def test_benchmarks_missing_plot(self, client):
        resp = client.get("/api/benchmarks/plots/nonexistent_plot.png")
        assert resp.status_code == 404


# ==============================================================================
# 2. Strict Input & Configuration Validation Tests
# ==============================================================================

class TestAPIValidation:
    """Verifies strict validation of file formats, file sizes, and execution arguments."""

    def test_submit_empty_image(self, client):
        files = {"image": ("empty.png", b"", "image/png")}
        resp = client.post("/api/jobs", files=files, data={"mode": "sequential"})
        assert resp.status_code == 400
        assert "empty" in resp.json()["detail"].lower()

    def test_submit_invalid_file_extension(self, client):
        files = {"image": ("test.txt", b"invalid data", "text/plain")}
        resp = client.post("/api/jobs", files=files, data={"mode": "sequential"})
        assert resp.status_code == 400
        assert "unsupported image extension" in resp.json()["detail"].lower()

    def test_submit_invalid_mode(self, client, synthetic_images):
        blur_bytes, _ = synthetic_images
        files = {"image": ("blur.png", blur_bytes, "image/png")}
        resp = client.post("/api/jobs", files=files, data={"mode": "invalid_mode"})
        assert resp.status_code == 422  # Pydantic enum validation

    def test_submit_excessive_workers(self, client, synthetic_images):
        blur_bytes, _ = synthetic_images
        files = {"image": ("blur.png", blur_bytes, "image/png")}
        resp = client.post(
            "/api/jobs",
            files=files,
            data={"mode": "hybrid", "processes": 256, "threads": 256},
        )
        assert resp.status_code == 400
        assert "excessively exceeds" in resp.json()["detail"].lower()

    def test_get_nonexistent_job(self, client):
        resp = client.get("/api/jobs/job_20260101_120000_ffffff")
        assert resp.status_code == 404

    def test_get_result_for_nonexistent_job(self, client):
        resp = client.get("/api/jobs/job_20260101_120000_ffffff/result")
        assert resp.status_code == 404

    def test_submit_corrupt_image(self, client):
        files = {"image": ("corrupted.png", b"\x89PNG\r\n\x1a\ncorrupt_data_here", "image/png")}
        resp = client.post("/api/jobs", files=files, data={"mode": "sequential"})
        assert resp.status_code == 400
        assert "decoding failed" in resp.json()["detail"].lower()

    def test_submit_undersized_image(self, client):
        # 32x32 is below MIN_IMAGE_DIMENSION (64)
        tiny = np.zeros((32, 32, 3), dtype=np.uint8)
        _, tiny_enc = cv2.imencode(".png", tiny)
        files = {"image": ("tiny.png", tiny_enc.tobytes(), "image/png")}
        resp = client.post("/api/jobs", files=files, data={"mode": "sequential"})
        assert resp.status_code == 400
        assert "below minimum requirement" in resp.json()["detail"].lower()

    def test_submit_mismatched_reference_dimensions(self, client, synthetic_images):
        blur_bytes, _ = synthetic_images  # 128x128
        different_ref = np.zeros((64, 64, 3), dtype=np.uint8)
        _, ref_enc = cv2.imencode(".png", different_ref)
        files = {
            "image": ("blur.png", blur_bytes, "image/png"),
            "reference_image": ("ref.png", ref_enc.tobytes(), "image/png"),
        }
        resp = client.post("/api/jobs", files=files, data={"mode": "sequential"})
        assert resp.status_code == 400
        assert "must match" in resp.json()["detail"].lower()

    def test_plot_path_traversal_rejected(self, client):
        resp = client.get("/api/benchmarks/plots/..%2F..%2Fexperiment_metadata.json")
        assert resp.status_code in [400, 404]

    def test_job_id_path_traversal_rejected(self, client):
        resp = client.get("/api/jobs/..%2F..%2Fsecret")
        assert resp.status_code in [404, 400]


# ==============================================================================
# 3. Concurrency Lock & Multi-Process Safety Tests
# ==============================================================================

class TestAPIConcurrencyGuard:
    """Verifies that the HPC job execution lock enforces strictly 1 active job."""

    def test_concurrency_lock_rejects_second_job(self, client, synthetic_images):
        blur_bytes, _ = synthetic_images
        manager = app.state.job_manager

        # Artificially simulate an active job in the manager
        original_active = manager._active_job_id
        try:
            manager._active_job_id = "simulated_running_job_12345"

            files = {"image": ("blur.png", blur_bytes, "image/png")}
            resp = client.post("/api/jobs", files=files, data={"mode": "sequential"})
            assert resp.status_code == 409
            assert "HPC engine busy" in resp.json()["detail"]
            assert "simulated_running_job_12345" in resp.json()["detail"]
        finally:
            manager._active_job_id = original_active


# ==============================================================================
# 4. Genuine End-to-End Pipeline Execution Tests (NO Mocks)
# ==============================================================================

class TestAPIGenuineEndToEndIntegration:
    """Performs genuine end-to-end execution of DeblurInferenceEngine through the REST API.
    Does NOT use mocks. Executes actual C++ OpenMP kernels and PyTorch NAFNet inference.
    """

    def test_end_to_end_single_image_without_reference(self, client, synthetic_images):
        """Constraint 8 verification: uploaded blurry image WITHOUT reference MUST report
        psnr_db = None, ssim = None, reference_available = False.
        """
        blur_bytes, _ = synthetic_images

        # 1. Submit job
        files = {"image": ("blurry_sample.png", blur_bytes, "image/png")}
        resp = client.post(
            "/api/jobs",
            files=files,
            data={"mode": "sequential", "processes": 1, "threads": 1, "device": "cpu"},
        )
        assert resp.status_code == 202
        submission = resp.json()
        job_id = submission["job_id"]
        assert submission["status"] == "queued"

        # 2. Poll status until completed (timeout 60s)
        max_wait = 60
        t0 = time.time()
        completed = False
        while time.time() - t0 < max_wait:
            status_resp = client.get(f"/api/jobs/{job_id}")
            assert status_resp.status_code == 200
            status_data = status_resp.json()
            if status_data["status"] == "completed":
                completed = True
                break
            elif status_data["status"] == "failed":
                pytest.fail(f"Job failed during execution: {status_data.get('error')}")
            time.sleep(0.5)

        assert completed, f"Job {job_id} timed out before completing."

        # 3. Retrieve results
        result_resp = client.get(f"/api/jobs/{job_id}/result")
        assert result_resp.status_code == 200
        result_data = result_resp.json()

        # Verify quality metrics without reference
        metrics = result_data["quality_metrics"]
        assert metrics["reference_available"] is False
        assert metrics["psnr_db"] is None
        assert metrics["ssim"] is None
        assert "unavailable" in metrics["note"].lower()

        # Verify timing breakdown
        timings = result_data["timing_breakdown"]
        assert timings["preprocessing_ms"] > 0
        assert timings["inference_ms"] > 0
        assert timings["postprocessing_ms"] > 0
        assert timings["total_compute_ms"] > 0
        assert timings["total_wall_time_s"] > 0

        # 4. Verify direct download
        download_resp = client.get(f"/api/jobs/{job_id}/download")
        assert download_resp.status_code == 200
        assert download_resp.headers["content-type"] == "image/png"
        assert len(download_resp.content) > 100

        # Verify downloaded image is valid and matches dimensions
        nparr = np.frombuffer(download_resp.content, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        assert img is not None
        assert img.shape == (128, 128, 3)

    def test_end_to_end_single_image_with_reference(self, client, synthetic_images):
        """Verifies that providing a ground truth reference image computes real PSNR and SSIM
        via the C++ OpenMP kernels.
        """
        blur_bytes, sharp_bytes = synthetic_images

        # 1. Submit job with reference image and OpenMP 2 threads
        files = {
            "image": ("blurry_sample.png", blur_bytes, "image/png"),
            "reference_image": ("sharp_ground_truth.png", sharp_bytes, "image/png"),
        }
        resp = client.post(
            "/api/jobs",
            files=files,
            data={"mode": "openmp", "processes": 1, "threads": 2, "device": "cpu"},
        )
        assert resp.status_code == 202
        submission = resp.json()
        job_id = submission["job_id"]

        # 2. Poll status until completed
        max_wait = 60
        t0 = time.time()
        completed = False
        while time.time() - t0 < max_wait:
            status_resp = client.get(f"/api/jobs/{job_id}")
            assert status_resp.status_code == 200
            status_data = status_resp.json()
            if status_data["status"] == "completed":
                completed = True
                break
            elif status_data["status"] == "failed":
                pytest.fail(f"Job failed during execution: {status_data.get('error')}")
            time.sleep(0.5)

        assert completed, f"Job {job_id} timed out before completing."

        # 3. Retrieve results
        result_resp = client.get(f"/api/jobs/{job_id}/result")
        assert result_resp.status_code == 200
        result_data = result_resp.json()

        # Verify quality metrics WITH reference
        metrics = result_data["quality_metrics"]
        assert metrics["reference_available"] is True
        assert isinstance(metrics["psnr_db"], float)
        assert metrics["psnr_db"] > 0
        assert isinstance(metrics["ssim"], float)
        assert 0.0 <= metrics["ssim"] <= 1.0

        # Verify timing breakdown includes metric calculation
        timings = result_data["timing_breakdown"]
        assert timings["preprocessing_ms"] > 0
        assert timings["inference_ms"] > 0
        assert timings["postprocessing_ms"] > 0
        assert timings["metric_calculation_ms"] > 0
