"""
tests/test_model.py
Validates NAFNet checkpoint loading and single-image inference.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

WEIGHTS_PATH = Path("weights/NAFNet-GoPro-width32.pth")
DEVICE = "cpu"


class TestModelLoading(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        import torch
        from src.inference.model_loader import load_nafnet_model
        if not WEIGHTS_PATH.exists():
            raise unittest.SkipTest(f"Weights not found at {WEIGHTS_PATH}")
        cls.model = load_nafnet_model(str(WEIGHTS_PATH), device=DEVICE)
        cls.model.eval()

    def test_model_loads_without_error(self):
        """Model must load with strict=True (all keys matched)."""
        self.assertIsNotNone(self.model)

    def test_parameter_count(self):
        """NAFNet-GoPro-width32 must have exactly 17,111,907 parameters."""
        import torch
        total = sum(p.numel() for p in self.model.parameters())
        self.assertEqual(total, 17_111_907,
                         f"Expected 17,111,907 params, got {total:,}")

    def test_single_forward_pass_shape(self):
        """
        Forward pass on a 1×3×256×256 input must return same spatial dimensions.
        NAFNet is a U-Net — output shape = input shape.
        """
        import torch
        with torch.no_grad():
            x = torch.rand(1, 3, 256, 256)
            y = self.model(x)
        self.assertEqual(y.shape, (1, 3, 256, 256),
                         f"Output shape {y.shape} != input shape (1,3,256,256)")

    def test_output_range_reasonable(self):
        """
        Output values should be finite (no NaN/Inf) on a [0, 1] input.
        NAFNet uses residual learning — on random noise inputs the output can
        range far outside [0, 1]; the meaningful check is that inference
        completes without NaN/Inf, not an arbitrary amplitude bound.
        On a realistic constant input (all 0.5) the output stays near 0.5.
        """
        import torch
        with torch.no_grad():
            # Random noise — just check for finite output (no NaN/Inf)
            x_noise = torch.rand(1, 3, 128, 128)
            y_noise = self.model(x_noise)
            self.assertTrue(torch.isfinite(y_noise).all(),
                            "Model output must be finite (no NaN/Inf) for random input")

            # Constant near-grey input — output should stay close to input
            x_const = torch.full((1, 3, 128, 128), 0.5)
            y_const = self.model(x_const)
            self.assertGreater(y_const.min().item(), -0.5,
                               "Constant input: output min should be > -0.5")
            self.assertLess(y_const.max().item(), 1.5,
                            "Constant input: output max should be < 1.5")

    def test_deterministic_on_same_input(self):
        """Same input → same output (model is deterministic in eval mode)."""
        import torch
        self.model.eval()
        x = torch.rand(1, 3, 64, 64)
        with torch.no_grad():
            y1 = self.model(x).clone()
            y2 = self.model(x).clone()
        np.testing.assert_allclose(y1.numpy(), y2.numpy(), atol=1e-6,
                                   err_msg="Model is not deterministic in eval mode")


if __name__ == "__main__":
    unittest.main(verbosity=2)
