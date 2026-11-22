"""Pretrained NAFNet model verification and downloader script.
Ensures official GoPro checkpoints are present in weights/.
"""

import os
import sys
import urllib.request

WEIGHTS = {
    "NAFNet-GoPro-width32.pth": "https://github.com/megvii-research/NAFNet/releases/download/v1.0.0/NAFNet-GoPro-width32.pth",
    "NAFNet-GoPro-width64.pth": "https://github.com/megvii-research/NAFNet/releases/download/v1.0.0/NAFNet-GoPro-width64.pth"
}

def verify_or_download(weights_dir="weights"):
    os.makedirs(weights_dir, exist_ok=True)
    for filename, url in WEIGHTS.items():
        filepath = os.path.join(weights_dir, filename)
        if os.path.exists(filepath):
            size_mb = os.path.getsize(filepath) / (1024 * 1024)
            print(f"[EXISTS] {filename} found ({size_mb:.2f} MB).")
        else:
            print(f"[DOWNLOADING] {filename} from {url}...")
            urllib.request.urlretrieve(url, filepath)
            print(f"[COMPLETED] {filename} downloaded.")

if __name__ == "__main__":
    verify_or_download()
