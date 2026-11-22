from mpi4py import MPI
from typing import List, Optional

class DynamicScheduler:
    """Master-Worker Dynamic Task Scheduling pattern using point-to-point MPI communication."""
    TAG_REQUEST = 1
    TAG_TASK = 2
    TAG_TERMINATE = 3

    @staticmethod
    def master_schedule(comm: MPI.Comm, total_tasks: int, chunk_size: int = 1):
        """Master rank (rank 0) assigns chunks of task indices to workers upon demand."""
        size = comm.Get_size()
        active_workers = size - 1
        current_idx = 0

        status = MPI.Status()

        # If only 1 process, no workers to dispatch to
        if active_workers <= 0:
            return

        while active_workers > 0:
            # Wait for request from any worker
            _ = comm.recv(source=MPI.ANY_SOURCE, tag=DynamicScheduler.TAG_REQUEST, status=status)
            worker_rank = status.Get_source()

            if current_idx < total_tasks:
                end_idx = min(current_idx + chunk_size, total_tasks)
                task_chunk = list(range(current_idx, end_idx))
                current_idx = end_idx
                comm.send(task_chunk, dest=worker_rank, tag=DynamicScheduler.TAG_TASK)
            else:
                # No more tasks, terminate worker
                comm.send(None, dest=worker_rank, tag=DynamicScheduler.TAG_TERMINATE)
                active_workers -= 1

    @staticmethod
    def worker_request_tasks(comm: MPI.Comm) -> List[int]:
        """Worker rank requests and receives next task chunk from master (rank 0).
        Returns None or empty list when all tasks are exhausted.
        """
        # Send task request to rank 0
        comm.send(None, dest=0, tag=DynamicScheduler.TAG_REQUEST)
        status = MPI.Status()
        task_chunk = comm.recv(source=0, tag=MPI.ANY_TAG, status=status)
        if status.Get_tag() == DynamicScheduler.TAG_TERMINATE:
            return []
        return task_chunk if task_chunk is not None else []
