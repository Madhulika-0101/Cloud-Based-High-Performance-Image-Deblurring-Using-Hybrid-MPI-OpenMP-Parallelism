#include <iostream>
#include <vector>
#include <numeric>
#include <omp.h>

int main() {
    std::cout << "============================================" << std::endl;
    std::cout << "   OpenMP Multi-Threading Proof-of-Concept  " << std::endl;
    std::cout << "============================================" << std::endl;

    int max_threads = omp_get_max_threads();
    std::cout << "[INFO] omp_get_max_threads(): " << max_threads << std::endl;

    const int N = 1000000;
    std::vector<double> data(N, 1.0);
    double total_sum = 0.0;

    double t0 = omp_get_wtime();

    #pragma omp parallel
    {
        int tid = omp_get_thread_num();
        int nthreads = omp_get_num_threads();
        #pragma omp single
        {
            std::cout << "[INFO] OpenMP Parallel Region active with " << nthreads << " threads." << std::endl;
        }

        #pragma omp for reduction(+:total_sum) schedule(static)
        for (int i = 0; i < N; ++i) {
            total_sum += data[i] * 2.0;
        }
    }

    double t1 = omp_get_wtime();

    std::cout << "[PASS] Reduction sum: " << total_sum << " (Expected: " << N * 2.0 << ")" << std::endl;
    std::cout << "[TIME] Elapsed time: " << (t1 - t0) * 1000.0 << " ms" << std::endl;
    std::cout << "============================================" << std::endl;

    return (total_sum == N * 2.0) ? 0 : 1;
}
