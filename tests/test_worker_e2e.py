"""Real end-to-end integration tests for the distributed Cloud Hub + HPCWorker protocol.

Starts an actual uvicorn FastAPI hub subprocess (with HPC_WORKER_MODE=1 and an
isolated temporary HPC_OUTPUT_DIR) and an actual HPCWorker daemon subprocess
(src.worker.client), then submits real HTTP jobs for:
  - Sequential (1P x 1T) without reference
  - OpenMP (1P x 2T) with reference
  - MPI (2P x 1T, static) with reference
  - MPI (3P x 1T, dynamic) with reference
  - Hybrid (2P x 2T, static) with reference

Verifies live heartbeat telemetry (/api/system), job polling & dispatch,
input/reference download, multi-process execution, result upload, job completion,
and restored image download (/api/jobs/{id}/download and /outputs/...).
"""

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import pytest
import requests

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

WEIGHTS_PATH = PROJECT_ROOT / "weights" / "NAFNet-GoPro-width32.pth"


def _find_mpi_launcher():
    if sys.platform == "win32":
        win_msmpi = r"C:\Program Files\Microsoft MPI\Bin\mpiexec.exe"
        if os.path.exists(win_msmpi):
            return win_msmpi
    return shutil.which("mpirun") or shutil.which("mpiexec")


MPI_LAUNCHER = _find_mpi_launcher()

pytestmark = [
    pytest.mark.skipif(MPI_LAUNCHER is None, reason="MPI launcher (mpiexec/mpirun) not installed"),
    pytest.mark.skipif(not WEIGHTS_PATH.exists(), reason="NAFNet weights not found"),
]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_http(url: str, timeout_s: float = 20.0):
    deadline = time.time() + timeout_s
    last_err = None
    while time.time() < deadline:
        try:
            r = requests.get(url, timeout=2)
            if r.status_code == 200:
                return r.json()
        except Exception as exc:
            last_err = exc
        time.sleep(0.3)
    raise TimeoutError(f"Server did not become ready at {url}: {last_err}")


def _wait_for_worker_online(base_url: str, timeout_s: float = 20.0):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        r = requests.get(f"{base_url}/api/system", timeout=3)
        if r.status_code == 200:
            data = r.json()
            if data.get("worker", {}).get("online"):
                return data
        time.sleep(0.5)
    raise TimeoutError("Worker heartbeat did not register as online within timeout.")


def _submit_and_wait(
    base_url: str,
    blur_bytes: bytes,
    sharp_bytes: bytes | None,
    mode: str,
    processes: int,
    threads: int,
    scheduler: str = "static",
    timeout_s: float = 120.0,
):
    files = {"image": ("blur.png", blur_bytes, "image/png")}
    if sharp_bytes is not None:
        files["reference_image"] = ("sharp.png", sharp_bytes, "image/png")

    resp = requests.post(
        f"{base_url}/api/jobs",
        files=files,
        data={
            "mode": mode,
            "processes": str(processes),
            "threads": str(threads),
            "device": "cpu",
            "scheduler": scheduler,
        },
        timeout=10,
    )
    assert resp.status_code == 202, f"Submit failed ({resp.status_code}): {resp.text}"
    job_id = resp.json()["job_id"]

    deadline = time.time() + timeout_s
    status_data = None
    while time.time() < deadline:
        sr = requests.get(f"{base_url}/api/jobs/{job_id}", timeout=5)
        assert sr.status_code == 200
        status_data = sr.json()
        if status_data["status"] == "completed":
            break
        if status_data["status"] == "failed":
            pytest.fail(f"Job {job_id} ({mode} P={processes} T={threads}) failed: {status_data.get('error')}")
        time.sleep(0.5)
    else:
        pytest.fail(f"Job {job_id} ({mode} P={processes} T={threads}) timed out. Last status: {status_data}")

    res_r = requests.get(f"{base_url}/api/jobs/{job_id}/result", timeout=5)
    assert res_r.status_code == 200, f"Result fetch failed: {res_r.text}"
    result = res_r.json()

    dl_r = requests.get(f"{base_url}/api/jobs/{job_id}/download", timeout=10)
    assert dl_r.status_code == 200
    assert dl_r.headers["content-type"] == "image/png"
    img = cv2.imdecode(np.frombuffer(dl_r.content, np.uint8), cv2.IMREAD_COLOR)
    assert img is not None

    static_url = f"{base_url}{result['urls']['restored_deblurred']}"
    st_r = requests.get(static_url, timeout=10)
    assert st_r.status_code == 200
    assert st_r.content == dl_r.content

    return status_data, result, cv2.cvtColor(img, cv2.COLOR_BGR2RGB)


@pytest.fixture(scope="module")
def live_hub_and_worker(tmp_path_factory):
    """Spawns real uvicorn API hub (HPC_WORKER_MODE=1) + HPCWorker daemon."""
    tmp_outputs = tmp_path_factory.mktemp("e2e_worker_outputs")
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"

    hub_env = {
        **os.environ,
        "PYTHONPATH": str(PROJECT_ROOT),
        "HPC_WORKER_MODE": "1",
        "HPC_OUTPUT_DIR": str(tmp_outputs),
    }
    hub_proc = subprocess.Popen(
        [
            sys.executable, "-m", "uvicorn",
            "src.api.app:app",
            "--host", "127.0.0.1",
            "--port", str(port),
            "--workers", "1",
            "--log-level", "warning",
        ],
        cwd=str(PROJECT_ROOT),
        env=hub_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    worker_proc = None
    try:
        _wait_for_http(f"{base_url}/api/health", timeout_s=25.0)

        worker_env = {
            **os.environ,
            "PYTHONPATH": str(PROJECT_ROOT),
        }
        worker_proc = subprocess.Popen(
            [
                sys.executable, "-m", "src.worker.client",
                "--api-url", base_url,
                "--poll-interval", "0.5",
                "--device", "cpu",
            ],
            cwd=str(PROJECT_ROOT),
            env=worker_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        _wait_for_worker_online(base_url, timeout_s=25.0)
        yield base_url
    finally:
        for proc in (worker_proc, hub_proc):
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()


@pytest.fixture(scope="module")
def e2e_images():
    from src.data.dataset import GoProDataset

    blur_rgb, sharp_rgb, _ = GoProDataset.create_synthetic_pair(H=128, W=128, seed=123)
    _, blur_enc = cv2.imencode(".png", cv2.cvtColor(blur_rgb, cv2.COLOR_RGB2BGR))
    _, sharp_enc = cv2.imencode(".png", cv2.cvtColor(sharp_rgb, cv2.COLOR_RGB2BGR))
    return blur_enc.tobytes(), sharp_enc.tobytes(), blur_rgb.shape


class TestLiveWorkerAPIIntegration:
    """End-to-end verification of the updated Cloud Hub + HPCWorker protocol."""

    def test_heartbeat_and_system_telemetry(self, live_hub_and_worker):
        sys_data = requests.get(f"{live_hub_and_worker}/api/system", timeout=5).json()
        assert sys_data["api_hub"]["role"] == "api_hub"
        assert sys_data["worker"]["online"] is True
        assert sys_data["worker"]["status"] == "online"
        assert sys_data["worker"]["openmp_supported"] is True
        assert sys_data["worker"]["mpi_supported"] is True
        assert sys_data["worker"]["cpp_extension_loaded"] is True
        assert sys_data["worker"]["model_checkpoint_available"] is True
        assert sys_data["hpc"]["execution_source"] == "remote_worker"
        assert sys_data["hpc"]["worker_online"] is True

    def test_sequential_without_reference_via_worker(self, live_hub_and_worker, e2e_images):
        blur_bytes, _, expected_shape = e2e_images
        status_data, result, out_rgb = _submit_and_wait(
            live_hub_and_worker, blur_bytes, None, mode="sequential", processes=1, threads=1
        )
        assert out_rgb.shape == expected_shape
        assert result["quality_metrics"]["reference_available"] is False
        assert result["quality_metrics"]["psnr_db"] is None
        assert result["quality_metrics"]["ssim"] is None
        assert result["timing_breakdown"]["network_transfer_ms"] is not None
        assert result["timing_breakdown"]["peak_rss_mb"] > 0
        assert any("[Worker]" in line for line in status_data["logs"])

    def test_openmp_with_reference_via_worker(self, live_hub_and_worker, e2e_images):
        blur_bytes, sharp_bytes, expected_shape = e2e_images
        _, result, out_rgb = _submit_and_wait(
            live_hub_and_worker, blur_bytes, sharp_bytes, mode="openmp", processes=1, threads=2
        )
        assert out_rgb.shape == expected_shape
        assert result["configuration"]["mode"] == "openmp"
        assert result["configuration"]["threads"] == 2
        assert result["quality_metrics"]["reference_available"] is True
        assert result["quality_metrics"]["psnr_db"] > 0
        assert 0.0 <= result["quality_metrics"]["ssim"] <= 1.0
        assert result["timing_breakdown"]["metric_calculation_ms"] > 0

    def test_mpi_static_2_ranks_via_worker(self, live_hub_and_worker, e2e_images):
        blur_bytes, sharp_bytes, expected_shape = e2e_images
        status_data, result, out_rgb = _submit_and_wait(
            live_hub_and_worker, blur_bytes, sharp_bytes, mode="mpi", processes=2, threads=1, scheduler="static"
        )
        assert out_rgb.shape == expected_shape
        assert result["configuration"]["mode"] == "mpi"
        assert result["configuration"]["processes"] == 2
        assert result["configuration"]["threads"] == 1
        assert result["quality_metrics"]["reference_available"] is True
        assert result["quality_metrics"]["psnr_db"] > 0
        assert result["timing_breakdown"]["mpi_comm_ms"] is not None
        assert result["timing_breakdown"]["network_transfer_ms"] is not None
        assert result["timing_breakdown"]["peak_rss_mb"] > 0
        assert any("MPI finished: 2 ranks x 1 OpenMP threads" in line for line in status_data["logs"])

    def test_mpi_dynamic_3_ranks_via_worker(self, live_hub_and_worker, e2e_images):
        blur_bytes, sharp_bytes, expected_shape = e2e_images
        status_data, result, out_rgb = _submit_and_wait(
            live_hub_and_worker, blur_bytes, sharp_bytes, mode="mpi", processes=3, threads=1, scheduler="dynamic"
        )
        assert out_rgb.shape == expected_shape
        assert result["configuration"]["processes"] == 3
        assert result["configuration"]["scheduler"] == "dynamic"
        assert result["quality_metrics"]["reference_available"] is True
        assert any("scheduler=dynamic" in line for line in status_data["logs"])

    def test_hybrid_2x2_via_worker(self, live_hub_and_worker, e2e_images):
        blur_bytes, sharp_bytes, expected_shape = e2e_images
        status_data, result, out_rgb = _submit_and_wait(
            live_hub_and_worker, blur_bytes, sharp_bytes, mode="hybrid", processes=2, threads=2, scheduler="static"
        )
        assert out_rgb.shape == expected_shape
        assert result["configuration"]["mode"] == "hybrid"
        assert result["configuration"]["processes"] == 2
        assert result["configuration"]["threads"] == 2
        assert result["configuration"]["total_workers"] == 4
        assert result["quality_metrics"]["reference_available"] is True
        assert result["quality_metrics"]["psnr_db"] > 0
        assert result["timing_breakdown"]["mpi_comm_ms"] is not None
        assert any("MPI finished: 2 ranks x 2 OpenMP threads" in line for line in status_data["logs"])
