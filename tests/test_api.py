"""Automated unit and integration test suite for the FastAPI HPC Deblurring API."""

import os
import io
import time
import json
import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.staticfiles import StaticFiles

from src.data.dataset import GoProDataset


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """Provides a TestClient instance using an isolated temporary job-storage directory."""
    tmp_outputs = tmp_path_factory.mktemp("hpc_outputs")
    prev_output_dir = os.environ.get("HPC_OUTPUT_DIR")
    os.environ["HPC_OUTPUT_DIR"] = str(tmp_outputs)

    from src.api.app import app

    # Ensure /outputs static route also points to the isolated temp directory
    for route in app.routes:
        if getattr(route, "name", None) == "outputs":
            route.app = StaticFiles(directory=str(tmp_outputs))

    with TestClient(app) as test_client:
        yield test_client

    if prev_output_dir is None:
        os.environ.pop("HPC_OUTPUT_DIR", None)
    else:
        os.environ["HPC_OUTPUT_DIR"] = prev_output_dir


@pytest.fixture(autouse=True)
def reset_job_manager_state(client):
    """Global autouse fixture: resets job manager active lock, worker telemetry, and drains
    stale jobs before and after every test so tests remain isolated and never touch outputs/jobs/.
    """
    from src.api.dependencies import get_job_manager

    manager = get_job_manager()

    def _reset():
        manager._active_job_id = None
        manager._worker_telemetry = None
        manager._worker_last_seen = None
        manager._worker_last_seen_iso = None
        try:
            manager._cross_process_lock.release(force=True)
        except Exception:
            pass
        for job in list(manager._jobs.values()):
            if job.get("status") in ("queued", "running"):
                job["status"] = "failed"
                job["stage"] = "failed"
                job["error"] = "Drained by test reset fixture"
                manager._persist_job(job)

    _reset()
    yield
    _reset()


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
        from src.api.dependencies import get_job_manager

        blur_bytes, _ = synthetic_images
        manager = get_job_manager()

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


# ==============================================================================
# 5. Worker Dispatch Protocol Tests (Option A Architecture)
# ==============================================================================

class TestWorkerDispatchProtocol:
    """Verifies that the API hub correctly negotiates tasks with remote compute workers."""

    @pytest.fixture(autouse=True)
    def clean_worker_queue(self):
        """Ensures the job manager queue and active job state are clear before each test."""
        from src.api.routes.jobs import get_job_manager
        manager = get_job_manager()
        manager._active_job_id = None
        # Drain any lingering queued jobs from prior runs for test isolation
        for job in list(manager._jobs.values()):
            if job.get("status") == "queued":
                job["status"] = "failed"
                job["stage"] = "failed"
                job["error"] = "Drained for test isolation"
                manager._persist_job(job)
        yield
        manager._active_job_id = None

    def test_worker_poll_empty(self, client):
        """Worker poll returns has_job=False when no jobs are queued."""
        resp = client.get("/api/jobs/worker/poll")
        assert resp.status_code == 200
        data = resp.json()
        assert data.get("has_job") is False

    def test_worker_poll_claim_and_complete(self, client, synthetic_images, monkeypatch):
        """Tests end-to-end worker lifecycle: poll/claim, complete submission, and verification."""
        monkeypatch.setenv("HPC_WORKER_MODE", "1")
        blur_bytes, sharp_bytes = synthetic_images

        # 1. Submit a job (in worker mode, it stays queued for remote worker)
        files = {
            "image": ("blurry_sample.png", blur_bytes, "image/png"),
            "reference_image": ("sharp_ground_truth.png", sharp_bytes, "image/png"),
        }
        resp = client.post(
            "/api/jobs",
            files=files,
            data={"mode": "openmp", "processes": 1, "threads": 4, "device": "cpu"},
        )
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]

        # 2. Worker polls and claims the job
        poll_resp = client.get("/api/jobs/worker/poll")
        assert poll_resp.status_code == 200
        poll_data = poll_resp.json()
        assert poll_data.get("has_job") is True
        assert poll_data["job_id"] == job_id
        assert poll_data["mode"] == "openmp"
        assert poll_data["threads"] == 4
        assert poll_data["has_reference"] is True
        assert "input_blur_url" in poll_data

        # 3. Verify job status transitioned to running and preprocessing
        status_resp = client.get(f"/api/jobs/{job_id}")
        assert status_resp.status_code == 200
        status_data = status_resp.json()
        assert status_data["status"] == "running"
        assert status_data["stage"] == "preprocessing"

        # 4. A second poll immediately returns has_job=False
        second_poll = client.get("/api/jobs/worker/poll")
        assert second_poll.status_code == 200
        assert second_poll.json().get("has_job") is False

        # 5. Worker completes the job
        restored_dummy = blur_bytes  # Use valid image bytes
        complete_payload = {
            "quality_metrics": json.dumps({
                "reference_available": True,
                "psnr_db": 31.45,
                "ssim": 0.9234,
                "note": "Evaluated on remote worker node",
            }),
            "timing_breakdown": json.dumps({
                "preprocessing_ms": 12.3,
                "inference_ms": 150.4,
                "postprocessing_ms": 8.1,
                "metric_calculation_ms": 5.2,
                "total_compute_ms": 176.0,
                "total_wall_time_s": 0.25,
            }),
            "logs": json.dumps(["[Worker] Model executed successfully."]),
            "image_info": json.dumps({
                "original_height": 128,
                "original_width": 128,
                "padded_height": 128,
                "padded_width": 128,
                "channels": 3,
            }),
        }
        complete_files = {
            "restored_image": ("restored_deblur.png", restored_dummy, "image/png"),
        }
        comp_resp = client.post(
            f"/api/jobs/worker/{job_id}/complete",
            data=complete_payload,
            files=complete_files,
        )
        assert comp_resp.status_code == 200
        assert comp_resp.json()["status"] == "ok"

        # 6. Verify job is now completed with full results
        result_resp = client.get(f"/api/jobs/{job_id}/result")
        assert result_resp.status_code == 200
        result = result_resp.json()
        assert result["status"] == "completed"
        assert result["quality_metrics"]["psnr_db"] == 31.45
        assert result["timing_breakdown"]["total_wall_time_s"] == 0.25

    def test_worker_fail_reporting(self, client, synthetic_images, monkeypatch):
        """Worker can report execution failure and record error message."""
        monkeypatch.setenv("HPC_WORKER_MODE", "1")
        blur_bytes, _ = synthetic_images

        # Submit job
        files = {"image": ("blurry_sample.png", blur_bytes, "image/png")}
        resp = client.post("/api/jobs", files=files, data={"mode": "sequential"})
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]

        # Worker claims job
        client.get("/api/jobs/worker/poll")

        # Worker reports failure
        fail_resp = client.post(
            f"/api/jobs/worker/{job_id}/fail",
            data={"error": "Worker out of memory during NAFNet forward pass."},
        )
        assert fail_resp.status_code == 200

        # Check job status is failed
        status_resp = client.get(f"/api/jobs/{job_id}")
        assert status_resp.status_code == 200
        assert status_resp.json()["status"] == "failed"
        assert "out of memory" in status_resp.json()["error"]

    def test_persisted_queued_jobs_preserved_on_restart(self, client, synthetic_images, monkeypatch):
        """Queued jobs are preserved (not marked failed) when job manager restarts."""
        from src.api.job_manager import HPCJobManager
        from src.api.routes.jobs import get_job_manager

        monkeypatch.setenv("HPC_WORKER_MODE", "1")
        blur_bytes, _ = synthetic_images

        files = {"image": ("blurry_sample.png", blur_bytes, "image/png")}
        resp = client.post("/api/jobs", files=files, data={"mode": "sequential"})
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]

        # Simulate job manager restart by creating a new instance on the same directory
        manager = get_job_manager()
        new_manager = HPCJobManager(base_output_dir=str(manager.base_output_dir))
        reloaded_job = new_manager.get_job(job_id)
        assert reloaded_job is not None
        assert reloaded_job["status"] == "queued"

    def test_worker_heartbeat_updates_system_telemetry(self, client):
        """Worker heartbeat populates live HPC capabilities and explanatory notes in /api/system."""
        hb_payload = {
            "hostname": "wsl2-ryzen-node",
            "openmp_supported": True,
            "max_openmp_threads": 16,
            "mpi_supported": False,
            "mpi_vendor": "Unavailable",
            "cpp_extension_loaded": True,
            "model_checkpoint_available": True,
            "cuda_available": False,
            "gpu_name": None,
        }
        hb_resp = client.post("/api/jobs/worker/heartbeat", json=hb_payload)
        assert hb_resp.status_code == 200
        assert hb_resp.json()["status"] == "ok"

        sys_resp = client.get("/api/system")
        assert sys_resp.status_code == 200
        hpc = sys_resp.json()["hpc"]
        assert hpc["worker_online"] is True
        assert hpc["worker_hostname"] == "wsl2-ryzen-node"
        assert hpc["openmp_supported"] is True
        assert hpc["max_openmp_threads"] == 16
        assert hpc["cpp_extension_loaded"] is True
        assert hpc["model_checkpoint_available"] is True
        assert "worker" in hpc["mpi_note"].lower()

    def test_worker_heartbeat_reset_between_tests(self, client):
        """Worker telemetry and heartbeat state are cleared between tests."""
        sys_resp = client.get("/api/system")
        assert sys_resp.status_code == 200
        data = sys_resp.json()
        assert data["worker"]["online"] is False
        assert data["worker"]["last_heartbeat_at"] is None
        assert data["hpc"]["worker_online"] is False
        assert data["hpc"]["worker_hostname"] is None

