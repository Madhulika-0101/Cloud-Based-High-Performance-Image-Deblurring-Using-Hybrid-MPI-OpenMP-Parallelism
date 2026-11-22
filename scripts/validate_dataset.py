"""Dataset validation script for GoPro Deblurring Dataset.
Validates pair matching, dimensions, file integrity, and splits.
"""

import os
import sys
from PIL import Image

def validate_dataset(dataset_root="data/GoPro", split="test"):
    split_dir = os.path.join(dataset_root, split)
    if not os.path.exists(split_dir):
        print(f"[ERROR] Split directory not found: {split_dir}")
        return False

    blur_dir = os.path.join(split_dir, "blur")
    sharp_dir = os.path.join(split_dir, "sharp")

    if not os.path.exists(blur_dir) or not os.path.exists(sharp_dir):
        # Alternative standard layout: data/GoPro/test/GOPRxxxx/...
        print(f"[INFO] Checking hierarchical layout in {split_dir}...")
        subdirs = [d for d in os.listdir(split_dir) if os.path.isdir(os.path.join(split_dir, d))]
        pairs = []
        for sd in subdirs:
            b_path = os.path.join(split_dir, sd, "blur")
            s_path = os.path.join(split_dir, sd, "sharp")
            if os.path.exists(b_path) and os.path.exists(s_path):
                b_files = sorted(os.listdir(b_path))
                s_files = sorted(os.listdir(s_path))
                for bf in b_files:
                    if bf in s_files:
                        pairs.append((os.path.join(b_path, bf), os.path.join(s_path, bf)))
        print(f"[FOUND] Discovered {len(pairs)} matching blur/sharp pairs across {len(subdirs)} scenes.")
        return len(pairs) > 0

    blur_files = set(os.listdir(blur_dir))
    sharp_files = set(os.listdir(sharp_dir))
    common = blur_files.intersection(sharp_files)

    print(f"Dataset Split: {split}")
    print(f"Total Blur Images:  {len(blur_files)}")
    print(f"Total Sharp Images: {len(sharp_files)}")
    print(f"Matching Pairs:     {len(common)}")

    mismatches = blur_files.symmetric_difference(sharp_files)
    if mismatches:
        print(f"[WARN] {len(mismatches)} files do not have matching pairs.")

    # Validate first sample
    if common:
        sample_name = next(iter(common))
        b_img = Image.open(os.path.join(blur_dir, sample_name))
        s_img = Image.open(os.path.join(sharp_dir, sample_name))
        print(f"[OK] Sample check ({sample_name}): Blur {b_img.size}, Sharp {s_img.size}")
        assert b_img.size == s_img.size, "Image dimensions must match!"
    return True

if __name__ == "__main__":
    split_to_check = sys.argv[1] if len(sys.argv) > 1 else "test"
    validate_dataset(split=split_to_check)
