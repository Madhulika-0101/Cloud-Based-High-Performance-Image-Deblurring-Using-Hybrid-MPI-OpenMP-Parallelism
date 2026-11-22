"""
tests/test_dataset.py
Tests GoProDataset loading and synthetic pair creation.
"""
import sys
import os
import unittest
import tempfile
from pathlib import Path

# Ensure project root is on PYTHONPATH
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
from PIL import Image

from src.data.dataset import GoProDataset


def _make_pair(H=64, W=64):
    """Helper: use GoProDataset.create_synthetic_pair static method."""
    blur, sharp, _name = GoProDataset.create_synthetic_pair(H=H, W=W)
    return blur, sharp


class TestSyntheticPair(unittest.TestCase):
    """GoProDataset.create_synthetic_pair must return a sharp/blur pair with consistent shape."""

    def test_shape_consistency(self):
        blur, sharp = _make_pair(64, 64)
        self.assertEqual(sharp.shape, (64, 64, 3), "Sharp image must be H×W×3")
        self.assertEqual(blur.shape, (64, 64, 3), "Blur image must be H×W×3")

    def test_dtype_uint8(self):
        blur, sharp = _make_pair(32, 32)
        self.assertEqual(sharp.dtype, np.uint8)
        self.assertEqual(blur.dtype, np.uint8)

    def test_blur_differs_from_sharp(self):
        """The blurred version should not be identical to the sharp version."""
        blur, sharp = _make_pair(64, 64)
        self.assertFalse(
            np.array_equal(sharp, blur),
            "Synthetic blur should differ from the sharp original"
        )

    def test_pixel_range(self):
        blur, sharp = _make_pair(48, 48)
        self.assertGreaterEqual(sharp.min(), 0)
        self.assertLessEqual(sharp.max(), 255)
        self.assertGreaterEqual(blur.min(), 0)
        self.assertLessEqual(blur.max(), 255)


class TestGoProDatasetSynthetic(unittest.TestCase):
    """
    GoProDataset with a nonexistent root falls back to empty list (no crash).
    Dataset with real GoPro data reports correct length.
    We test what we can without requiring the dataset download.
    """

    def test_nonexistent_root_no_crash(self):
        """Dataset with a nonexistent root must not raise on construction."""
        try:
            ds = GoProDataset(root_dir="data/GoPro_nonexistent", split="test", limit=5)
            # May be length 0 — that's fine
            self.assertIsInstance(len(ds), int)
        except Exception as e:
            self.fail(f"GoProDataset raised unexpectedly with nonexistent root: {e}")

    def test_limit_respected_when_data_exists(self):
        """If data exists, limit must cap the dataset length."""
        import os
        if not os.path.exists("data/GoPro"):
            self.skipTest("GoPro dataset not present")
        ds = GoProDataset(root_dir="data/GoPro", split="test", limit=3)
        self.assertLessEqual(len(ds), 3)

    def test_create_synthetic_pair_returns_triple(self):
        """create_synthetic_pair static method must return (blur, sharp, name)."""
        result = GoProDataset.create_synthetic_pair(H=32, W=32)
        self.assertEqual(len(result), 3, "create_synthetic_pair must return a 3-tuple")
        blur, sharp, name = result
        self.assertIsInstance(name, str)
        self.assertEqual(blur.shape, (32, 32, 3))
        self.assertEqual(sharp.shape, (32, 32, 3))


class TestGoProDatasetReal(unittest.TestCase):
    """
    If a real GoPro test set is present at data/GoPro, verify pair matching.
    Skipped automatically when the dataset is not available.
    """

    GOPRO_PATH = Path("data/GoPro")

    @classmethod
    def setUpClass(cls):
        if not cls.GOPRO_PATH.exists():
            raise unittest.SkipTest("GoPro dataset not found at data/GoPro — skipping real-data tests")

    def test_pairs_found(self):
        ds = GoProDataset(
            data_root=str(self.GOPRO_PATH),
            split="test",
            limit=None,
            synthetic_fallback=False,
        )
        self.assertGreater(len(ds), 0, "Should find at least one image pair")

    def test_pair_matching(self):
        ds = GoProDataset(
            data_root=str(self.GOPRO_PATH),
            split="test",
            limit=5,
            synthetic_fallback=False,
        )
        for i in range(len(ds)):
            blur, sharp, name = ds[i]
            self.assertEqual(
                blur.shape, sharp.shape,
                f"Blur and sharp shapes must match for pair '{name}'"
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
