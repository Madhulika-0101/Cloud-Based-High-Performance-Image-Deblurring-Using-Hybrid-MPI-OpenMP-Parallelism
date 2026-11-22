"""
tests/test_metrics.py
Validates PSNR and SSIM computations from the C++ deblur_kernels extension
against known reference values.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

try:
    import deblur_kernels as dk
    HAS_KERNELS = True
except ImportError:
    HAS_KERNELS = False


@unittest.skipUnless(HAS_KERNELS, "deblur_kernels.pyd not importable — skipping C++ metric tests")
class TestPSNR(unittest.TestCase):
    """
    PSNR validation against numpy reference.
    PSNR = 10 * log10(MAX^2 / MSE)  where MAX = 255 for uint8 images.
    For identical images MSE=0, PSNR → ∞ (conventionally set to 100 dB).
    """

    def _np_psnr(self, img1_f32, img2_f32, max_val=1.0):
        """Reference numpy PSNR on float32 [0,1] arrays."""
        mse = np.mean((img1_f32.astype(np.float64) - img2_f32.astype(np.float64)) ** 2)
        if mse == 0:
            return 100.0
        return 10.0 * np.log10(max_val ** 2 / mse)

    @staticmethod
    def _to_f32(img_uint8):
        """Convert uint8 HWC image to float32 [0,1] as expected by calculate_psnr."""
        return img_uint8.astype(np.float32) / 255.0

    def test_identical_images_high_psnr(self):
        """Identical images → PSNR ≥ 99 dB."""
        img = np.random.randint(0, 256, (64, 64, 3), dtype=np.uint8)
        img_f = self._to_f32(img)
        psnr = dk.calculate_psnr(img_f, img_f)
        self.assertGreaterEqual(psnr, 99.0, "PSNR of identical images should be very high (≥99 dB)")

    def test_known_offset(self):
        """
        Image with constant +1 offset: in float32 [0,1] space
        MSE = (1/255)^2, PSNR = 10*log10(1 / (1/255)^2) = 48.13 dB.
        Allow ±0.5 dB tolerance.

        Note: dk.calculate_psnr expects float32 [0,1] inputs with max_val=1.0.
        """
        base = np.full((64, 64, 3), 100, dtype=np.uint8)
        shifted = np.clip(base.astype(np.int32) + 1, 0, 255).astype(np.uint8)
        base_f = self._to_f32(base)
        shifted_f = self._to_f32(shifted)
        psnr = dk.calculate_psnr(base_f, shifted_f)
        expected = self._np_psnr(base_f, shifted_f, max_val=1.0)
        self.assertAlmostEqual(psnr, expected, delta=0.5,
                               msg=f"PSNR mismatch: got {psnr:.2f}, expected {expected:.2f}")

    def test_zero_vs_white(self):
        """Black vs white in float32: MSE=1, PSNR = 10*log10(1/1) = 0 dB."""
        black = np.zeros((32, 32, 3), dtype=np.float32)
        white = np.ones((32, 32, 3), dtype=np.float32)
        psnr = dk.calculate_psnr(black, white)
        self.assertAlmostEqual(psnr, 0.0, delta=0.5,
                               msg=f"PSNR(black,white) should be ~0 dB, got {psnr:.2f}")

    def test_matches_numpy_reference(self):
        """Random pair: C++ result must match numpy within 0.2 dB (float32 inputs)."""
        rng = np.random.default_rng(42)
        a_u8 = rng.integers(0, 256, (128, 128, 3), dtype=np.uint8)
        b_u8 = rng.integers(0, 256, (128, 128, 3), dtype=np.uint8)
        a_f = self._to_f32(a_u8)
        b_f = self._to_f32(b_u8)
        psnr_cpp = dk.calculate_psnr(a_f, b_f)
        psnr_np = self._np_psnr(a_f, b_f, max_val=1.0)
        self.assertAlmostEqual(psnr_cpp, psnr_np, delta=0.2,
                               msg=f"C++ PSNR {psnr_cpp:.4f} vs numpy {psnr_np:.4f}")


@unittest.skipUnless(HAS_KERNELS, "deblur_kernels.pyd not importable — skipping C++ metric tests")
class TestSSIM(unittest.TestCase):
    """
    SSIM validation.
    - Identical images → SSIM = 1.0
    - Orthogonal images → SSIM close to 0 (or negative)
    """

    def test_identical_images_ssim_one(self):
        img = np.random.randint(0, 256, (64, 64, 3), dtype=np.uint8)
        ssim = dk.calculate_ssim(img, img)
        self.assertAlmostEqual(ssim, 1.0, delta=0.02,
                               msg=f"SSIM of identical images should be ~1.0, got {ssim:.4f}")

    def test_ssim_range(self):
        """SSIM must always be in [-1, 1]."""
        rng = np.random.default_rng(99)
        a = rng.integers(0, 256, (64, 64, 3), dtype=np.uint8)
        b = rng.integers(0, 256, (64, 64, 3), dtype=np.uint8)
        ssim = dk.calculate_ssim(a, b)
        self.assertGreaterEqual(ssim, -1.0)
        self.assertLessEqual(ssim, 1.0)

    def test_different_images_lower_ssim(self):
        """Random noise vs constant should have lower SSIM than identical pair."""
        rng = np.random.default_rng(7)
        base = np.full((64, 64, 3), 128, dtype=np.uint8)
        noise = rng.integers(0, 256, (64, 64, 3), dtype=np.uint8)
        ssim_same = dk.calculate_ssim(base, base)
        ssim_diff = dk.calculate_ssim(base, noise)
        self.assertGreater(ssim_same, ssim_diff,
                           "SSIM(identical) must be greater than SSIM(different)")


@unittest.skipUnless(HAS_KERNELS, "deblur_kernels.pyd not importable — skipping C++ metric tests")
class TestKernelOps(unittest.TestCase):
    """Basic sanity checks for normalize / denormalize / hwc_chw round-trip."""

    def test_normalize_range(self):
        """Normalized output must be in [0, 1]."""
        img = np.random.randint(0, 256, (64, 64, 3), dtype=np.uint8)
        norm = dk.normalize_rgb(img)
        self.assertGreaterEqual(norm.min(), 0.0)
        self.assertLessEqual(norm.max(), 1.0 + 1e-6)

    def test_normalize_denormalize_roundtrip(self):
        """normalize → denormalize must recover original within 1 count (uint8 rounding)."""
        img = np.random.randint(0, 256, (64, 64, 3), dtype=np.uint8)
        norm = dk.normalize_rgb(img)
        recovered = dk.denormalize_rgb(norm)
        diff = np.abs(img.astype(np.int32) - recovered.astype(np.int32))
        self.assertLessEqual(diff.max(), 1,
                             f"Round-trip max error = {diff.max()} (expected ≤ 1)")

    def test_hwc_chw_roundtrip(self):
        """hwc_to_chw → chw_to_hwc must be identity."""
        img = np.random.rand(64, 64, 3).astype(np.float32)
        chw = dk.hwc_to_chw(img)
        hwc = dk.chw_to_hwc(chw)
        np.testing.assert_allclose(img, hwc, atol=1e-6,
                                   err_msg="HWC↔CHW round-trip is not lossless")


if __name__ == "__main__":
    unittest.main(verbosity=2)
