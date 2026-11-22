from typing import List, Tuple

class WorkloadDistributor:
    """Handles static domain decomposition and workload distribution across MPI ranks.
    Guarantees balanced, deterministic partitioning for both divisible and uneven image counts.
    """
    @staticmethod
    def partition_indices(total_items: int, world_size: int) -> List[List[int]]:
        """Partitions [0, total_items - 1] across world_size ranks.
        When total_items is not divisible by world_size, the remainder items are 
        distributed sequentially across the lowest ranks (rank 0, 1, ...).
        """
        if world_size <= 0:
            raise ValueError(f"world_size must be positive, got {world_size}")
        if total_items < 0:
            raise ValueError(f"total_items cannot be negative, got {total_items}")

        base_count = total_items // world_size
        remainder = total_items % world_size

        partitions: List[List[int]] = []
        current_idx = 0
        for rank in range(world_size):
            count = base_count + (1 if rank < remainder else 0)
            rank_indices = list(range(current_idx, current_idx + count))
            partitions.append(rank_indices)
            current_idx += count

        assert current_idx == total_items, "Partitioning failed: item count mismatch!"
        return partitions

    @staticmethod
    def get_rank_indices(total_items: int, rank: int, world_size: int) -> List[int]:
        """Returns the specific slice of indices assigned to a given rank."""
        if rank < 0 or rank >= world_size:
            raise ValueError(f"Invalid rank {rank} for world_size {world_size}")
        partitions = WorkloadDistributor.partition_indices(total_items, world_size)
        return partitions[rank]
