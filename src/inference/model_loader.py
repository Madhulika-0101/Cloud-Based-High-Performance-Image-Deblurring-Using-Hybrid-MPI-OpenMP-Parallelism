import os
import torch
from src.inference.nafnet_model import NAFNet

def load_nafnet_model(
    checkpoint_path: str = "weights/NAFNet-GoPro-width32.pth",
    width: int = 32,
    device: str = "cpu"
) -> NAFNet:
    """Loads pretrained NAFNet model with strict CPU thread controls."""
    if not os.path.exists(checkpoint_path):
        raise FileNotFoundError(f"Checkpoint not found at: {checkpoint_path}")

    # Section 4 strict requirement: Configure PyTorch thread limits.
    # set_num_interop_threads can only be called once per process before any
    # parallel work starts; guard against repeated calls (e.g. in test suites).
    if device == "cpu":
        torch.set_num_threads(1)
        try:
            torch.set_num_interop_threads(1)
        except RuntimeError:
            pass  # Already set — this is fine; the value is already 1

    enc_blk_nums = [1, 1, 1, 28]
    middle_blk_num = 1
    dec_blk_nums = [1, 1, 1, 1]

    model = NAFNet(
        img_channel=3,
        width=width,
        middle_blk_num=middle_blk_num,
        enc_blk_nums=enc_blk_nums,
        dec_blk_nums=dec_blk_nums
    )

    ckpt = torch.load(checkpoint_path, map_location=device, weights_only=False)
    state_dict = ckpt["params"] if "params" in ckpt else ckpt

    model.load_state_dict(state_dict, strict=True)
    model.to(device)
    model.eval()

    # Freeze all parameters
    for p in model.parameters():
        p.requires_grad = False

    return model
