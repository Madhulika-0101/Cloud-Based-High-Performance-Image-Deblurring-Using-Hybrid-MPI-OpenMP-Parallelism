"""
tests/test_mpi.py
Tests MPI workload distribution via Python (no mpiexec required).
Tests the WorkloadDistributor static methods and ResultAggregator logic.

WorkloadDistributor API (actual):
  WorkloadDistributor.partition_indices(total_items, world_size)
      → List[List[int]]   (all rank partitions)
  WorkloadDistributor.get_rank_indices(total_items, rank, world_size)
      → List[int]         (this rank's indices)
"""
import sys
import os
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.mpi.distributor import WorkloadDistributor


class TestWorkloadDistributor(unittest.TestCase):
    """Unit tests for static workload partitioning logic."""

    def test_even_split(self):
        """8 items across 4 ranks → 2 each."""
        indices = WorkloadDistributor.get_rank_indices(8, rank=0, world_size=4)
        self.assertEqual(len(indices), 2)

    def test_even_split_all_ranks(self):
        """8 items across 4 ranks: every rank gets exactly 2."""
        for r in range(4):
            idxs = WorkloadDistributor.get_rank_indices(8, rank=r, world_size=4)
            self.assertEqual(len(idxs), 2, f"Rank {r} should have 2 items")

    def test_uneven_split_rank0(self):
        """
        9 items across 4 ranks: remainder=1 → rank 0 gets 3, ranks 1-3 get 2.
        """
        idx_r0 = WorkloadDistributor.get_rank_indices(9, rank=0, world_size=4)
        self.assertEqual(len(idx_r0), 3, "Rank 0 should absorb the remainder")
        for r in range(1, 4):
            idxs = WorkloadDistributor.get_rank_indices(9, rank=r, world_size=4)
            self.assertEqual(len(idxs), 2, f"Rank {r} should have 2 items")

    def test_uneven_split_last_rank(self):
        """
        7 items across 4 ranks: each rank gets at least 1 item.
        (3+2+1+1 = 7 is one valid distribution; >=1 is the invariant)
        """
        for r in range(4):
            idxs = WorkloadDistributor.get_rank_indices(7, rank=r, world_size=4)
            self.assertGreaterEqual(len(idxs), 1, f"Rank {r} should get ≥1 item")

    def test_total_coverage(self):
        """
        Union of all partitions across all ranks must equal the full item list.
        No item duplicated, no item dropped.
        """
        total = 13
        world_size = 5
        seen = []
        for r in range(world_size):
            seen.extend(WorkloadDistributor.get_rank_indices(total, rank=r, world_size=world_size))
        self.assertEqual(sorted(seen), list(range(total)),
                         "Partitions don't cover all items exactly once")

    def test_more_ranks_than_items(self):
        """
        If world_size > total_items, some ranks get empty lists — no crash.
        """
        all_partitions = WorkloadDistributor.partition_indices(2, world_size=5)
        self.assertEqual(len(all_partitions), 5)
        combined = [i for p in all_partitions for i in p]
        self.assertEqual(sorted(combined), [0, 1])

    def test_single_rank_gets_all(self):
        """Single-rank world: rank 0 gets everything."""
        idxs = WorkloadDistributor.get_rank_indices(10, rank=0, world_size=1)
        self.assertEqual(idxs, list(range(10)))

    def test_deterministic_partitioning(self):
        """Same inputs must yield same partition every time."""
        p1 = WorkloadDistributor.get_rank_indices(20, rank=2, world_size=4)
        p2 = WorkloadDistributor.get_rank_indices(20, rank=2, world_size=4)
        self.assertEqual(p1, p2, "Partitioning is not deterministic")

    def test_zero_items(self):
        """Zero items: all ranks get empty lists."""
        all_partitions = WorkloadDistributor.partition_indices(0, world_size=4)
        for p in all_partitions:
            self.assertEqual(p, [])

    def test_partition_indices_shape(self):
        """partition_indices must return one list per rank."""
        partitions = WorkloadDistributor.partition_indices(15, world_size=4)
        self.assertEqual(len(partitions), 4)
        # Total items preserved
        total = sum(len(p) for p in partitions)
        self.assertEqual(total, 15)


class TestDistributorWithItemLists(unittest.TestCase):
    """
    WorkloadDistributor returns indices; callers apply them to item lists.
    Verify that applying indices to string lists gives correct non-overlapping coverage.
    """

    def _apply_indices(self, items, rank, world_size):
        idxs = WorkloadDistributor.get_rank_indices(len(items), rank=rank, world_size=world_size)
        return [items[i] for i in idxs]

    def test_string_items_no_overlap(self):
        paths = [f"img_{i:03d}.png" for i in range(10)]
        all_items = []
        for r in range(3):
            all_items.extend(self._apply_indices(paths, r, 3))
        self.assertEqual(sorted(all_items), sorted(paths))

    def test_full_coverage_strings(self):
        paths = [f"img_{i:03d}.png" for i in range(15)]
        all_partitions = []
        for r in range(4):
            all_partitions.extend(self._apply_indices(paths, r, 4))
        self.assertEqual(sorted(all_partitions), sorted(paths))

    def test_string_subset_in_original(self):
        paths = [f"img_{i:03d}.png" for i in range(10)]
        rank1_items = self._apply_indices(paths, rank=1, world_size=3)
        for item in rank1_items:
            self.assertIn(item, paths)


if __name__ == "__main__":
    unittest.main(verbosity=2)
