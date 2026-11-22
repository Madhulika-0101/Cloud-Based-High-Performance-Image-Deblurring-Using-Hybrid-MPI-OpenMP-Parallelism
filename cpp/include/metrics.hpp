#pragma once

#include <cstddef>

namespace hpc_deblur {

// OpenMP accelerated Peak Signal-to-Noise Ratio (PSNR) calculation
double calculate_psnr(
    const float* __restrict img1,
    const float* __restrict img2,
    size_t total_elements,
    double max_val,
    int threads
);

// OpenMP accelerated Mean Squared Error (MSE) calculation
double calculate_mse(
    const float* __restrict img1,
    const float* __restrict img2,
    size_t total_elements,
    int threads
);

// OpenMP accelerated Structural Similarity Index Measure (SSIM)
double calculate_ssim(
    const float* __restrict img1,
    const float* __restrict img2,
    int H, int W, int C,
    int threads
);

} // namespace hpc_deblur
