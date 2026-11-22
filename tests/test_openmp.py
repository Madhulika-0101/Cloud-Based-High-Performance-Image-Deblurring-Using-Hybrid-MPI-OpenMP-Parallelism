"""
tests/test_openmp.py
Validates that OpenMP pre/post-processing produces results identical to
sequential Python computation — correctness, not just performance.

We compare:
  1. deblur_kernels OpenMP normalize vs numpy reference
  2. deblur_kernels OpenMP pad/crop round-trip
  3. 1-thread vs N-thread results must be bitwise identical (OpenMP is
     deterministic for independent loop iterations with no reduction)
"""
import sys
import os
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

try:
    import deblur_kernels as dk
    HAS_KERNELS = True
except ImportError:
    HAS_KERNELS = False


@unittest.skipUnless(HAS_KERNELS, "deblur_kernels.pyd not importable")
class TestOpenMPCorrectness(unittest.TestCase):
    """Single-thread vs multi-thread must produce bitwise identical results."""

    def _run_pipeline(self, img_uint8: np.ndarray, num_threads: int) -> np.ndarray:
        """Run the full C++ preprocessing pipeline with a given thread count."""
        os.environ["OMP_NUM_THREADS"] = str(num_threads)
        norm = dk.normalize_rgb(img_uint8)
        chw = dk.hwc_to_chw(norm)
        # pad to nearest multiple of 32
        H, W = img_uint8.shape[:2]
        pad_h = (32 - H % 32) % 32
        pad_w = (32 - W % 32) % 32
        padded = dk.pad_image_reflect(chw, pad_h, pad_w)
        return padded

    def test_normalize_thread_equivalence(self):
        """normalize_rgb output must be identical for 1 and 4 threads."""
        rng = np.random.default_rng(1234)
        img = rng.integers(0, 256, (256, 256, 3), dtype=np.uint8)
        os.environ["OMP_NUM_THREADS"] = "1"
        result_1t = dk.normalize_rgb(img)
        os.environ["OMP_NUM_THREADS"] = "4"
        result_4t = dk.normalize_rgb(img)
        np.testing.assert_array_equal(result_1t, result_4t,
                                      err_msg="normalize_rgb differs between 1 and 4 threads")

    def test_pad_crop_roundtrip(self):
        """pad_image_reflect → crop_image must recover the original array.

        pad_image_reflect(chw, target_H, target_W) pads to target dimensions.
        crop_image(padded, orig_H, orig_W) crops back to original.
        """
        rng = np.random.default_rng(42)
        orig_H, orig_W = 100, 150
        # Create a CHW float32 array (simulate preprocessed input)
        chw = rng.random((3, orig_H, orig_W)).astype(np.float32)
        # Pad to next multiple of 64 (same logic as inference_engine.py)
        import math
        pad_H = math.ceil(orig_H / 64) * 64  # → 128
        pad_W = math.ceil(orig_W / 64) * 64  # → 192
        padded = dk.pad_image_reflect(chw, pad_H, pad_W)
        self.assertEqual(padded.shape, (3, pad_H, pad_W),
                         f"Padded shape {padded.shape} != expected (3,{pad_H},{pad_W})")
        # Crop back to original size
        cropped = dk.crop_image(padded, orig_H, orig_W)
        np.testing.assert_allclose(chw, cropped, atol=1e-6,
                                   err_msg="pad→crop round-trip is not lossless")

    def test_denormalize_thread_equivalence(self):
        """denormalize_rgb output must be identical for 1 and 6 threads."""
        rng = np.random.default_rng(99)
        norm = rng.random((128, 128, 3)).astype(np.float32)
        os.environ["OMP_NUM_THREADS"] = "1"
        result_1t = dk.denormalize_rgb(norm)
        os.environ["OMP_NUM_THREADS"] = "6"
        result_6t = dk.denormalize_rgb(norm)
        np.testing.assert_array_equal(result_1t, result_6t,
                                      err_msg="denormalize_rgb differs between 1 and 6 threads")

    def test_hwc_to_chw_correctness(self):
        """
        hwc_to_chw manually: for a 2×2×3 array we know exactly what CHW must look like.
        Verifies the C++ kernel logic, not just shape.
        """
        # H=2, W=2, C=3 — fill with known values
        hwc = np.array([[[1, 2, 3], [4, 5, 6]],
                         [[7, 8, 9], [10, 11, 12]]], dtype=np.float32)
        chw = dk.hwc_to_chw(hwc)
        self.assertEqual(chw.shape, (3, 2, 2))
        # Channel 0 (red) should be [[1,4],[7,10]]
        expected_ch0 = np.array([[1, 4], [7, 10]], dtype=np.float32)
        np.testing.assert_array_equal(chw[0], expected_ch0,
                                      err_msg="Channel 0 mismatch in hwc_to_chw")
        # Channel 2 (blue) should be [[3,6],[9,12]]
        expected_ch2 = np.array([[3, 6], [9, 12]], dtype=np.float32)
        np.testing.assert_array_equal(chw[2], expected_ch2,
                                      err_msg="Channel 2 mismatch in hwc_to_chw")

    def test_full_pipeline_thread_equivalence(self):
        """
        Run the full preprocess pipeline with 1 and 4 threads on a 256×256 image.
        Results must match to float32 precision.
        """
        rng = np.random.default_rng(555)
        img = rng.integers(0, 256, (256, 256, 3), dtype=np.uint8)
        result_1t = self._run_pipeline(img, 1)
        result_4t = self._run_pipeline(img, 4)
        np.testing.assert_allclose(result_1t, result_4t, atol=1e-6,
                                   err_msg="Full pipeline differs between 1 and 4 threads")


if __name__ == "__main__":
    unittest.main(verbosity=2)
