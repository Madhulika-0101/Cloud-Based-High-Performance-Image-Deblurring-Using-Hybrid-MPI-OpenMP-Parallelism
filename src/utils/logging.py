import sys
import logging
from datetime import datetime

def setup_logger(name: str = "HPC_Deblur", rank: int = 0) -> logging.Logger:
    logger = logging.getLogger(f"{name}_Rank{rank}")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        formatter = logging.Formatter(
            fmt=f"[%(asctime)s] [Rank {rank}] [%(levelname)s] %(message)s",
            datefmt="%H:%M:%S"
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger
