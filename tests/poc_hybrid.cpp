#include <iostream>
#include <vector>
#include <mpi.h>
#include <omp.h>

int main(int argc, char** argv) {
    int provided = 0;
    MPI_Init_thread(&argc, &argv, MPI_THREAD_FUNNELED, &provided);

    int rank = 0;
    int size = 1;
    MPI_Comm_rank(MPI_COMM_WORLD, &rank);
    MPI_Comm_size(MPI_COMM_WORLD, &size);

    if (rank == 0) {
        std::cout << "============================================" << std::endl;
        std::cout << "   Hybrid MPI + OpenMP Proof-of-Concept    " << std::endl;
        std::cout << "============================================" << std::endl;
        std::cout << "[MASTER] Total MPI processes: " << size << std::endl;
        std::cout << "[MASTER] MPI Thread Support Level provided: " << provided 
                  << " (Required FUNNELED=" << MPI_THREAD_FUNNELED << ")" << std::endl;
    }

    MPI_Barrier(MPI_COMM_WORLD);

    int local_threads = omp_get_max_threads();
    long long local_sum = 0;
    const int workload_per_rank = 100000;

    #pragma omp parallel reduction(+:local_sum)
    {
        int tid = omp_get_thread_num();
        int nthreads = omp_get_num_threads();

        // Print thread status from rank 0
        if (rank == 0) {
            #pragma omp critical
            {
                std::cout << "[HYBRID] Rank 0, Thread " << tid << "/" << nthreads << " active." << std::endl;
            }
        }

        #pragma omp for schedule(static)
        for (int i = 0; i < workload_per_rank; ++i) {
            local_sum += 1;
        }
    }

    std::cout << "[RANK " << rank << "] OpenMP threads: " << local_threads 
              << ", Local Workload Computed: " << local_sum << std::endl;

    long long global_sum = 0;
    MPI_Reduce(&local_sum, &global_sum, 1, MPI_LONG_LONG, MPI_SUM, 0, MPI_COMM_WORLD);

    if (rank == 0) {
        long long expected_sum = (long long)workload_per_rank * size;
        std::cout << "[MASTER] Global Hybrid Reduced Sum: " << global_sum 
                  << " (Expected: " << expected_sum << ")" << std::endl;
        if (global_sum == expected_sum) {
            std::cout << "[PASS] Hybrid MPI + OpenMP Proof-of-Concept verified successfully!" << std::endl;
        } else {
            std::cerr << "[FAIL] Hybrid sum mismatch!" << std::endl;
        }
        std::cout << "============================================" << std::endl;
    }

    MPI_Finalize();
    return 0;
}
