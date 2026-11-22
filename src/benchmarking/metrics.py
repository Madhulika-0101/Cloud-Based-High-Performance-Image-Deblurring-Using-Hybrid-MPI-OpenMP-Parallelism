from typing import Dict, Any, List

def calculate_speedup(t_sequential: float, t_parallel: float) -> float:
    """S(p) = T_seq / T_par."""
    if t_parallel <= 0.0:
        return 0.0
    return float(t_sequential / t_parallel)

def calculate_parallel_efficiency(speedup: float, total_workers: int) -> float:
    """E(p) = (S(p) / p) * 100%."""
    if total_workers <= 0:
        return 0.0
    return float((speedup / total_workers) * 100.0)

def calculate_throughput(num_images: int, wall_time_s: float) -> float:
    """Throughput = Images / Execution Time (img/s)."""
    if wall_time_s <= 0.0:
        return 0.0
    return float(num_images / wall_time_s)
