#include "metrics.hpp"
#include <omp.h>
#include <cmath>
#include <limits>
#include <vector>
#include <algorithm>

namespace hpc_deblur {

double calculate_mse(
    const float* __restrict img1,
    const float* __restrict img2,
    size_t total_elements,
    int threads
) {
    int active_threads = (threads > 0) ? threads : omp_get_max_threads();
    double mse_sum = 0.0;

    #pragma omp parallel for num_threads(active_threads) reduction(+:mse_sum) schedule(static)
    for (int64_t i = 0; i < static_cast<int64_t>(total_elements); ++i) {
        double diff = static_cast<double>(img1[i]) - static_cast<double>(img2[i]);
        mse_sum += diff * diff;
    }

    return mse_sum / static_cast<double>(total_elements);
}

double calculate_psnr(
    const float* __restrict img1,
    const float* __restrict img2,
    size_t total_elements,
    double max_val,
    int threads
) {
    double mse = calculate_mse(img1, img2, total_elements, threads);
    if (mse <= 1e-15) {
        return 100.0; // Perfect match ceiling
    }
    return 10.0 * std::log10((max_val * max_val) / mse);
}

double calculate_ssim(
    const float* __restrict img1,
    const float* __restrict img2,
    int H, int W, int C,
    int threads
) {
    int active_threads = (threads > 0) ? threads : omp_get_max_threads();
    const double C1 = (0.01 * 1.0) * (0.01 * 1.0);
    const double C2 = (0.03 * 1.0) * (0.03 * 1.0);
    const int spatial = H * W;
    if (spatial == 0) return 0.0;

    double total_ssim = 0.0;

    #pragma omp parallel for num_threads(active_threads) reduction(+:total_ssim) schedule(static)
    for (int c = 0; c < C; ++c) {
        const float* p1 = img1 + c * spatial;
        const float* p2 = img2 + c * spatial;

        double sum1 = 0.0, sum2 = 0.0;
        for (int i = 0; i < spatial; ++i) {
            sum1 += p1[i];
            sum2 += p2[i];
        }
        double mu1 = sum1 / spatial;
        double mu2 = sum2 / spatial;

        double var1 = 0.0, var2 = 0.0, covar = 0.0;
        for (int i = 0; i < spatial; ++i) {
            double d1 = p1[i] - mu1;
            double d2 = p2[i] - mu2;
            var1 += d1 * d1;
            var2 += d2 * d2;
            covar += d1 * d2;
        }
        var1 /= (spatial - 1);
        var2 /= (spatial - 1);
        covar /= (spatial - 1);

        double numerator = (2.0 * mu1 * mu2 + C1) * (2.0 * covar + C2);
        double denominator = (mu1 * mu1 + mu2 * mu2 + C1) * (var1 + var2 + C2);
        total_ssim += numerator / denominator;
    }

    return total_ssim / static_cast<double>(C);
}

} // namespace hpc_deblur
