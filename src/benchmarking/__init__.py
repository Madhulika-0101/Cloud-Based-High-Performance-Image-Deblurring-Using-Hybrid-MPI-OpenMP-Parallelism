"""Benchmarking infrastructure: timing, metrics, and report generation."""

from .timer import PreciseTimer
from .metrics import calculate_speedup, calculate_parallel_efficiency, calculate_throughput
from .report import generate_reports

__all__ = [
    "PreciseTimer",
    "calculate_speedup",
    "calculate_parallel_efficiency",
    "calculate_throughput",
    "generate_reports",
]
