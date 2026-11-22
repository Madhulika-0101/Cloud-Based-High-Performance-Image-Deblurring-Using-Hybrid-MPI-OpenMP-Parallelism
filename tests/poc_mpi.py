"""Python MPI Proof of Concept using mpi4py with MS-MPI.
Validates rank, size, broadcast, scatter, gather, and reduction.
"""

from mpi4py import MPI
import numpy as np

def main():
    comm = MPI.COMM_WORLD
    rank = comm.Get_rank()
    size = comm.Get_size()
    name = MPI.Get_processor_name()

    if rank == 0:
        print("=" * 50)
        print("    Python mpi4py Proof-of-Concept (MS-MPI)   ")
        print("=" * 50)
        print(f"[MASTER] World size: {size} processes.")

    comm.Barrier()
    print(f"[RANK {rank}/{size}] Process active on node: {name}")

    # 1. Broadcast test
    config_data = None
    if rank == 0:
        config_data = {"experiment": "poc_mpi", "batch_size": 4, "device": "cpu"}
        print(f"[MASTER] Broadcasting configuration: {config_data}")
    config_data = comm.bcast(config_data, root=0)
    assert config_data["batch_size"] == 4, f"Rank {rank} failed to receive correct broadcast!"

    # 2. Scatter test (distributing mock image IDs)
    total_items = 12
    items_to_distribute = None
    if rank == 0:
        items_to_distribute = [f"image_{i:04d}.png" for i in range(total_items)]
        print(f"[MASTER] Distributing {total_items} items across {size} ranks...")

    # Determine chunk per rank
    items_per_rank = total_items // size
    # We partition items evenly for this PoC
    scatter_payload = None
    if rank == 0:
        scatter_payload = [items_to_distribute[i * items_per_rank:(i + 1) * items_per_rank] for i in range(size)]

    local_items = comm.scatter(scatter_payload, root=0)
    print(f"[RANK {rank}] Received {len(local_items)} items: {local_items}")

    # 3. Local computation
    local_metric_sum = sum(len(item) for item in local_items)

    # 4. Reduce test (aggregate metric sums)
    global_metric_sum = comm.reduce(local_metric_sum, op=MPI.SUM, root=0)

    # 5. Gather test (collect processed filenames back to rank 0)
    processed_results = [f"{item}_deblurred" for item in local_items]
    gathered_results = comm.gather(processed_results, root=0)

    if rank == 0:
        flattened = [item for sublist in gathered_results for item in sublist]
        print(f"[MASTER] Gathered {len(flattened)} results from all ranks.")
        print(f"[MASTER] Total global metric sum: {global_metric_sum}")
        print("[PASS] Python mpi4py Proof-of-Concept completed successfully!")
        print("=" * 50)

if __name__ == "__main__":
    main()
