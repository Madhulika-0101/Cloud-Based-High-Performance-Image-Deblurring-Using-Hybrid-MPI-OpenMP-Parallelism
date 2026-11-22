#include <iostream>
#include <vector>
#include <numeric>
#include <mpi.h>

int main(int argc, char** argv) {
    MPI_Init(&argc, &argv);

    int rank = 0;
    int size = 1;
    MPI_Comm_rank(MPI_COMM_WORLD, &rank);
    MPI_Comm_size(MPI_COMM_WORLD, &size);

    char processor_name[MPI_MAX_PROCESSOR_NAME];
    int name_len = 0;
    MPI_Get_processor_name(processor_name, &name_len);

    if (rank == 0) {
        std::cout << "============================================" << std::endl;
        std::cout << "        MPI Native Proof-of-Concept         " << std::endl;
        std::cout << "============================================" << std::endl;
        std::cout << "[MASTER] Total MPI processes (world size): " << size << std::endl;
    }

    // Barrier synchronization
    MPI_Barrier(MPI_COMM_WORLD);
    std::cout << "[RANK " << rank << "/" << size << "] Active on node: " << processor_name << std::endl;

    // 1. MPI_Bcast demonstration: Broadcast a configuration value from rank 0
    int broadcast_val = 0;
    if (rank == 0) {
        broadcast_val = 42;
        std::cout << "[MASTER] Broadcasting value " << broadcast_val << " to all ranks..." << std::endl;
    }
    MPI_Bcast(&broadcast_val, 1, MPI_INT, 0, MPI_COMM_WORLD);
    if (broadcast_val != 42) {
        std::cerr << "[ERROR] Rank " << rank << " received wrong broadcast value: " << broadcast_val << std::endl;
        MPI_Abort(MPI_COMM_WORLD, 1);
    }

    // 2. MPI_Scatter and MPI_Gather demonstration:
    // Rank 0 creates a list of items (e.g. 8 items), each rank gets (8 / size) items
    const int total_items = 8;
    int items_per_rank = total_items / size;
    std::vector<int> send_buf;
    if (rank == 0) {
        send_buf.resize(total_items);
        for (int i = 0; i < total_items; ++i) {
            send_buf[i] = (i + 1) * 10;
        }
    }

    std::vector<int> recv_buf(items_per_rank);
    MPI_Scatter(send_buf.data(), items_per_rank, MPI_INT,
                recv_buf.data(), items_per_rank, MPI_INT,
                0, MPI_COMM_WORLD);

    // Each rank performs local processing
    int local_sum = 0;
    for (int i = 0; i < items_per_rank; ++i) {
        local_sum += recv_buf[i];
    }
    std::cout << "[RANK " << rank << "] Processed " << items_per_rank 
              << " items, local sum = " << local_sum << std::endl;

    // 3. MPI_Reduce demonstration: Reduce all local sums to global sum on Rank 0
    int global_sum = 0;
    MPI_Reduce(&local_sum, &global_sum, 1, MPI_INT, MPI_SUM, 0, MPI_COMM_WORLD);

    if (rank == 0) {
        int expected_sum = 0;
        for (int i = 0; i < items_per_rank * size; ++i) expected_sum += send_buf[i];
        std::cout << "[MASTER] Global reduced sum: " << global_sum 
                  << " (Expected: " << expected_sum << ")" << std::endl;
        if (global_sum == expected_sum) {
            std::cout << "[PASS] C++ MPI Proof-of-Concept completed successfully." << std::endl;
        } else {
            std::cerr << "[FAIL] Global sum mismatch!" << std::endl;
        }
        std::cout << "============================================" << std::endl;
    }

    MPI_Finalize();
    return 0;
}
