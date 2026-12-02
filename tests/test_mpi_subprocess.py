"""Real multi-process MPI and Hybrid MPI+OpenMP integration tests.

Unlike unit tests in test_mpi.py and test_hybrid.py, every test in this module
spawns an actual multi-rank MPI execution via MS-MPI (mpiexec) or OpenMPI (mpirun).
"""

import csv
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
WEIGHTS_PATH = PROJECT_ROOT / "weights" / "NAFNet-GoPro-width32.pth"
SUBPROC_ENV = {**os.environ, "PYTHONPATH": str(PROJECT_ROOT)}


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


def _build_mpi_cmd(num_procs: int, module: str, extra_args: list[str]) -> list[str]:
    cmd = [MPI_LAUNCHER]
    if sys.platform == "win32":
        cmd.extend(["-wdir", str(PROJECT_ROOT)])
    cmd.extend(["-n", str(num_procs), sys.executable, "-m", module, *extra_args])
    return cmd


def _create_pair(tmp_path: Path, size: int = 256):
    from src.data.dataset import GoProDataset

    blur_rgb, sharp_rgb, _ = GoProDataset.create_synthetic_pair(H=size, W=size, seed=77)
    blur_path = tmp_path / "blur.png"
    sharp_path = tmp_path / "sharp.png"
    cv2.imwrite(str(blur_path), cv2.cvtColor(blur_rgb, cv2.COLOR_RGB2BGR))
    cv2.imwrite(str(sharp_path), cv2.cvtColor(sharp_rgb, cv2.COLOR_RGB2BGR))
    return blur_rgb, sharp_rgb, blur_path, sharp_path


class TestRealMPISubprocess:
    """Actual multi-rank MPI and Hybrid executions via mpiexec/mpirun."""

    def test_mpi_runner_static_2_ranks_matches_sequential(self, tmp_path):
        from src.inference.inference_engine import DeblurInferenceEngine
        from src.inference.model_loader import load_nafnet_model

        blur_rgb, sharp_rgb, blur_path, sharp_path = _create_pair(tmp_path, size=256)
        out_path = tmp_path / "mpi_p2_out.png"
        metrics_path = tmp_path / "mpi_p2_metrics.json"

        model = load_nafnet_model(str(WEIGHTS_PATH), width=32, device="cpu")
        seq_engine = DeblurInferenceEngine(model, device="cpu", threads=1)
        seq_rgb, seq_timings = seq_engine.process_image(blur_rgb, sharp_rgb, threads=1)

        cmd = _build_mpi_cmd(
            2,
            "src.worker.mpi_runner",
            [
                "--input", str(blur_path),
                "--reference", str(sharp_path),
                "--output", str(out_path),
                "--metrics-json", str(metrics_path),
                "--mode", "mpi",
                "--threads", "1",
                "--device", "cpu",
                "--scheduler", "static",
                "--checkpoint", str(WEIGHTS_PATH),
            ],
        )
        res = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=SUBPROC_ENV, capture_output=True, text=True, timeout=120)
        assert res.returncode == 0, f"MPI failed:\n{res.stderr}\n{res.stdout}"
        assert out_path.exists()
        assert metrics_path.exists()

        report = json.loads(metrics_path.read_text(encoding="utf-8"))
        assert report["mpi_processes"] == 2
        assert report["openmp_threads"] == 1
        assert report["total_workers"] == 2
        assert report["scheduler_effective"] == "static"
        assert report["comm_ms"] >= 0.0
        assert report["peak_rss_mb"] > 0.0
        assert report["psnr_db"] is not None and report["psnr_db"] > 0.0
        assert report["ssim"] is not None and 0.0 <= report["ssim"] <= 1.0

        mpi_rgb = cv2.cvtColor(cv2.imread(str(out_path)), cv2.COLOR_BGR2RGB)
        assert mpi_rgb.shape == blur_rgb.shape
        mae = float(np.mean(np.abs(mpi_rgb.astype(np.int32) - seq_rgb.astype(np.int32))))
        assert mae < 2.0, f"MPI strip output diverged from sequential (MAE={mae:.3f})"
        assert abs(report["psnr_db"] - round(float(seq_timings["psnr"]), 2)) < 0.5

    def test_mpi_runner_dynamic_3_ranks(self, tmp_path):
        blur_rgb, _, blur_path, sharp_path = _create_pair(tmp_path, size=256)
        out_path = tmp_path / "mpi_p3_dyn_out.png"
        metrics_path = tmp_path / "mpi_p3_dyn_metrics.json"

        cmd = _build_mpi_cmd(
            3,
            "src.worker.mpi_runner",
            [
                "--input", str(blur_path),
                "--reference", str(sharp_path),
                "--output", str(out_path),
                "--metrics-json", str(metrics_path),
                "--mode", "mpi",
                "--threads", "1",
                "--device", "cpu",
                "--scheduler", "dynamic",
                "--checkpoint", str(WEIGHTS_PATH),
            ],
        )
        res = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=SUBPROC_ENV, capture_output=True, text=True, timeout=120)
        assert res.returncode == 0, f"Dynamic MPI failed:\n{res.stderr}\n{res.stdout}"

        report = json.loads(metrics_path.read_text(encoding="utf-8"))
        assert report["mpi_processes"] == 3
        assert report["scheduler_effective"] == "dynamic"
        assert report["rank_timings"][0]["strips"] == 0
        assert sum(r["strips"] for r in report["rank_timings"]) == 4

        out_rgb = cv2.cvtColor(cv2.imread(str(out_path)), cv2.COLOR_BGR2RGB)
        assert out_rgb.shape == blur_rgb.shape

    def test_hybrid_runner_2_ranks_2_threads_matches_mpi_2_ranks(self, tmp_path):
        _, _, blur_path, sharp_path = _create_pair(tmp_path, size=256)
        mpi_out = tmp_path / "mpi_out.png"
        mpi_metrics = tmp_path / "mpi_metrics.json"
        hyb_out = tmp_path / "hyb_out.png"
        hyb_metrics = tmp_path / "hyb_metrics.json"

        common_tail = [
            "--input", str(blur_path),
            "--reference", str(sharp_path),
            "--device", "cpu",
            "--scheduler", "static",
            "--checkpoint", str(WEIGHTS_PATH),
        ]
        res_mpi = subprocess.run(
            _build_mpi_cmd(2, "src.worker.mpi_runner", ["--output", str(mpi_out), "--metrics-json", str(mpi_metrics), "--mode", "mpi", "--threads", "1", *common_tail]),
            cwd=str(PROJECT_ROOT),
            env=SUBPROC_ENV,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert res_mpi.returncode == 0, f"MPI baseline failed:\n{res_mpi.stderr}"

        res_hyb = subprocess.run(
            _build_mpi_cmd(2, "src.worker.mpi_runner", ["--output", str(hyb_out), "--metrics-json", str(hyb_metrics), "--mode", "hybrid", "--threads", "2", *common_tail]),
            cwd=str(PROJECT_ROOT),
            env=SUBPROC_ENV,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert res_hyb.returncode == 0, f"Hybrid failed:\n{res_hyb.stderr}"

        hyb_report = json.loads(hyb_metrics.read_text(encoding="utf-8"))
        assert hyb_report["mpi_processes"] == 2
        assert hyb_report["openmp_threads"] == 2
        assert hyb_report["total_workers"] == 4

        img_mpi = cv2.imread(str(mpi_out))
        img_hyb = cv2.imread(str(hyb_out))
        assert img_mpi.shape == img_hyb.shape
        assert int(np.max(np.abs(img_mpi.astype(np.int32) - img_hyb.astype(np.int32)))) == 0

    def test_mpi_runner_rank0_missing_input_fails_cleanly_without_hang(self, tmp_path):
        cmd = _build_mpi_cmd(
            2,
            "src.worker.mpi_runner",
            [
                "--input", str(tmp_path / "missing_blur.png"),
                "--output", str(tmp_path / "out.png"),
                "--metrics-json", str(tmp_path / "metrics.json"),
                "--mode", "mpi",
                "--threads", "1",
                "--device", "cpu",
                "--checkpoint", str(WEIGHTS_PATH),
            ],
        )
        res = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=SUBPROC_ENV, capture_output=True, text=True, timeout=30)
        assert res.returncode != 0
        assert "Could not decode input image" in (res.stderr + res.stdout)

    def test_cli_main_mpi_2_ranks_synthetic_batch(self, tmp_path):
        out_dir = tmp_path / "cli_results"
        empty_dataset = tmp_path / "no_gopro_data"
        cmd = _build_mpi_cmd(
            2,
            "src.main",
            [
                "--mode", "mpi",
                "--processes", "2",
                "--threads", "1",
                "--limit", "2",
                "--dataset", str(empty_dataset),
                "--checkpoint", str(WEIGHTS_PATH),
                "--device", "cpu",
                "--output_dir", str(out_dir),
            ],
        )
        res = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=SUBPROC_ENV, capture_output=True, text=True, timeout=180)
        assert res.returncode == 0, f"src.main MPI failed:\n{res.stderr}\n{res.stdout}"

        bench_csv = out_dir / "benchmark_results.csv"
        per_img_csv = out_dir / "per_image_metrics.csv"
        assert bench_csv.exists()
        assert per_img_csv.exists()

        with open(bench_csv, "r", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        assert len(rows) == 1
        assert rows[0]["mode"] == "mpi"
        assert int(rows[0]["processes"]) == 2
        assert int(rows[0]["total_images"]) == 2
