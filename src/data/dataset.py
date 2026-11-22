import os
import cv2
import numpy as np
from typing import List, Tuple, Optional

class GoProDataset:
    """GoPro Deblurring Dataset Manager.
    Handles discovery of blur/sharp image pairs, lazy loading, and dimension checks.
    """
    def __init__(self, root_dir: str = "data/GoPro", split: str = "test", limit: Optional[int] = None):
        self.root_dir = root_dir
        self.split = split
        self.limit = limit
        self.pairs: List[Tuple[str, str, str]] = [] # (image_id, blur_path, sharp_path)
        self._discover_pairs()

    def _discover_pairs(self):
        split_dir = os.path.join(self.root_dir, self.split)
        discovered = []

        if os.path.exists(split_dir):
            blur_dir = os.path.join(split_dir, "blur")
            sharp_dir = os.path.join(split_dir, "sharp")
            if os.path.exists(blur_dir) and os.path.exists(sharp_dir):
                b_files = sorted(os.listdir(blur_dir))
                s_files = set(os.listdir(sharp_dir))
                for f in b_files:
                    if f in s_files and f.lower().endswith(('.png', '.jpg', '.jpeg')):
                        discovered.append((f, os.path.join(blur_dir, f), os.path.join(sharp_dir, f)))
            else:
                # Hierarchical scene layout: test/GOPRxxxx/blur/...
                subdirs = sorted([d for d in os.listdir(split_dir) if os.path.isdir(os.path.join(split_dir, d))])
                for sd in subdirs:
                    b_path = os.path.join(split_dir, sd, "blur")
                    s_path = os.path.join(split_dir, sd, "sharp")
                    if os.path.exists(b_path) and os.path.exists(s_path):
                        b_files = sorted(os.listdir(b_path))
                        s_files = set(os.listdir(s_path))
                        for f in b_files:
                            if f in s_files and f.lower().endswith(('.png', '.jpg', '.jpeg')):
                                img_id = f"{sd}_{f}"
                                discovered.append((img_id, os.path.join(b_path, f), os.path.join(s_path, f)))

        self.pairs = discovered
        if self.limit is not None and self.limit > 0:
            self.pairs = self.pairs[:self.limit]

    def __len__(self) -> int:
        return len(self.pairs)

    def get_image_ids(self) -> List[str]:
        return [p[0] for p in self.pairs]

    def load_pair(self, index: int) -> Tuple[np.ndarray, np.ndarray, str]:
        """Loads (blur_img, sharp_img, image_id) as uint8 RGB (H, W, 3)."""
        if index < 0 or index >= len(self.pairs):
            raise IndexError(f"Index {index} out of range (total {len(self.pairs)})")

        img_id, b_path, s_path = self.pairs[index]
        b_bgr = cv2.imread(b_path, cv2.IMREAD_COLOR)
        s_bgr = cv2.imread(s_path, cv2.IMREAD_COLOR)

        if b_bgr is None or s_bgr is None:
            raise IOError(f"Failed to read image pair: {b_path} or {s_path}")

        # BGR -> RGB
        b_rgb = cv2.cvtColor(b_bgr, cv2.COLOR_BGR2RGB)
        s_rgb = cv2.cvtColor(s_bgr, cv2.COLOR_BGR2RGB)
        return b_rgb, s_rgb, img_id

    @staticmethod
    def create_synthetic_pair(H: int = 720, W: int = 1280, seed: int = 42) -> Tuple[np.ndarray, np.ndarray, str]:
        """Generates a reproducible synthetic 1280x720 blur/sharp image pair for testing."""
        np.random.seed(seed)
        sharp = np.random.randint(40, 220, (H, W, 3), dtype=np.uint8)
        # Apply synthetic box/motion blur kernel
        kernel_size = 15
        kernel = np.zeros((kernel_size, kernel_size))
        kernel[int((kernel_size - 1) / 2), :] = np.ones(kernel_size)
        kernel = kernel / kernel_size
        blur = cv2.filter2D(sharp, -1, kernel)
        return blur, sharp, f"synthetic_{seed:04d}"
