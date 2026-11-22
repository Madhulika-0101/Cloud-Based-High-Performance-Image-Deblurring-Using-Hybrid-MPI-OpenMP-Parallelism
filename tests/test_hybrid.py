"""
tests/test_hybrid.py
Validates hybrid (MPI + OpenMP) correctness:
 - WorkloadDistributor produces non-overlapping partitions
 - InferenceEngine with thread=1 and thread=4 produces identical results
 - Demonstrates that setting OMP_NUM_THREADS doesn't change the numerical
   output of preprocessing/postprocessing (critical for hybrid correctness)

This test does NOT require mpiexec — it tests the logical hybrid behaviour
in-process using the same components that the MPI worker processes use.
"""
import sys
import os
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

WEIGHTS_PATH = Path("weights/NAFNet-GoPro-width32.pth")


class TestHybridLogic(unittest.TestCase):
    """
    Tests the correctness invariant of the hybrid mode:
    'Partitioning work across MPI ranks and running OpenMP kernels per rank
    must produce the same numerical result as sequential single-process execution.'
    """

    def test_mpi_partition_non_overlap(self):
        """MPI partitions (simulated) must not overlap."""
        from src.mpi.distributor import WorkloadDistributor
        items = [f"image_{i}.png" for i in range(12)]
        indices_seen = []
        for rank in range(4):
            idxs = WorkloadDistributor.get_rank_indices(len(items), rank=rank, world_size=4)
            indices_seen.extend(idxs)
        # No duplicates
        self.assertEqual(len(indices_seen), len(set(indices_seen)),
                         "MPI partition indices contain duplicates")

    def test_mpi_partition_complete_coverage(self):
        """Union of MPI partitions equals the full work list."""
        from src.mpi.distributor import WorkloadDistributor
        total = 17
        combined = []
        for rank in range(4):
            idxs = WorkloadDistributor.get_rank_indices(total, rank=rank, world_size=4)
            combined.extend(idxs)
        self.assertEqual(sorted(combined), list(range(total)),
                         "MPI partition indices don't cover all items")

    @unittest.skipUnless(
        Path("weights/NAFNet-GoPro-width32.pth").exists(),
        "NAFNet weights not found — skipping inference equivalence test"
    )
    def test_openmp_threads_dont_change_inference_output(self):
        """
        Running DeblurInferenceEngine with 1 and 4 threads must yield the same
        output image (max pixel diff = 0 for uint8 output).
        This validates the OpenMP isolation strategy used in hybrid mode.
        """
        from src.data.dataset import GoProDataset
        from src.inference.model_loader import load_nafnet_model
        from src.inference.inference_engine import DeblurInferenceEngine

        # Shared synthetic test image — blur is the input
        blur, sharp, _name = GoProDataset.create_synthetic_pair(H=128, W=128)

        model = load_nafnet_model(str(WEIGHTS_PATH), device="cpu")

        # 1-thread engine
        engine_1t = DeblurInferenceEngine(model, device="cpu", threads=1)
        result_1t, _ = engine_1t.process_image(blur, sharp)

        # 4-thread engine
        engine_4t = DeblurInferenceEngine(model, device="cpu", threads=4)
        result_4t, _ = engine_4t.process_image(blur, sharp)

        diff = np.abs(result_1t.astype(np.int32) - result_4t.astype(np.int32)).max()
        self.assertEqual(diff, 0,
                         f"DeblurInferenceEngine: max pixel diff 1t vs 4t = {diff} (must be 0)")

    @unittest.skipUnless(
        Path("weights/NAFNet-GoPro-width32.pth").exists(),
        "NAFNet weights not found — skipping"
    )
    def test_inference_engine_output_shape(self):
        """DeblurInferenceEngine must return an array with the same H×W×3 shape as the input."""
        from src.data.dataset import GoProDataset
        from src.inference.model_loader import load_nafnet_model
        from src.inference.inference_engine import DeblurInferenceEngine

        blur, sharp, _name = GoProDataset.create_synthetic_pair(H=64, W=96)
        model = load_nafnet_model(str(WEIGHTS_PATH), device="cpu")
        engine = DeblurInferenceEngine(model, device="cpu", threads=1)
        output, _ = engine.process_image(blur, sharp)
        self.assertEqual(output.shape, blur.shape,
                         f"Output shape {output.shape} != input shape {blur.shape}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
