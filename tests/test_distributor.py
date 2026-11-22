import unittest
from src.mpi.distributor import WorkloadDistributor

class TestWorkloadDistributor(unittest.TestCase):
    def test_even_partitioning(self):
        parts = WorkloadDistributor.partition_indices(total_items=12, world_size=4)
        self.assertEqual(len(parts), 4)
        self.assertEqual([len(p) for p in parts], [3, 3, 3, 3])
        # Flatten and check completeness
        flat = [i for p in parts for i in p]
        self.assertEqual(flat, list(range(12)))

    def test_uneven_partitioning_10_into_4(self):
        parts = WorkloadDistributor.partition_indices(total_items=10, world_size=4)
        self.assertEqual(len(parts), 4)
        self.assertEqual([len(p) for p in parts], [3, 3, 2, 2])
        flat = [i for p in parts for i in p]
        self.assertEqual(flat, list(range(10)))

    def test_uneven_partitioning_11_into_3(self):
        parts = WorkloadDistributor.partition_indices(total_items=11, world_size=3)
        self.assertEqual(len(parts), 3)
        self.assertEqual([len(p) for p in parts], [4, 4, 3])
        flat = [i for p in parts for i in p]
        self.assertEqual(flat, list(range(11)))

    def test_more_ranks_than_items(self):
        parts = WorkloadDistributor.partition_indices(total_items=2, world_size=4)
        self.assertEqual(len(parts), 4)
        self.assertEqual([len(p) for p in parts], [1, 1, 0, 0])
        flat = [i for p in parts for i in p]
        self.assertEqual(flat, [0, 1])

    def test_rank_specific_indices(self):
        r0 = WorkloadDistributor.get_rank_indices(total_items=10, rank=0, world_size=4)
        r2 = WorkloadDistributor.get_rank_indices(total_items=10, rank=2, world_size=4)
        self.assertEqual(r0, [0, 1, 2])
        self.assertEqual(r2, [6, 7])

if __name__ == "__main__":
    unittest.main()
