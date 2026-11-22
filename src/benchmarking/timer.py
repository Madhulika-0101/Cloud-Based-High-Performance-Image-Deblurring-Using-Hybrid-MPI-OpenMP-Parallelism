import time
from typing import Optional

class PreciseTimer:
    """High-resolution wall-clock timer wrapping time.perf_counter()."""
    def __init__(self):
        self._start_time: Optional[float] = None
        self._end_time: Optional[float] = None

    def start(self):
        self._start_time = time.perf_counter()
        self._end_time = None

    def stop(self) -> float:
        if self._start_time is None:
            raise RuntimeError("Timer was never started!")
        self._end_time = time.perf_counter()
        return self.elapsed_s()

    def elapsed_s(self) -> float:
        if self._start_time is None:
            return 0.0
        current = self._end_time if self._end_time is not None else time.perf_counter()
        return current - self._start_time

    def elapsed_ms(self) -> float:
        return self.elapsed_s() * 1000.0
