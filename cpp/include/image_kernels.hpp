#pragma once

#include <cstdint>
#include <vector>

namespace hpc_deblur {

// Sets OpenMP thread count for native kernels
void set_num_threads(int threads);

// Gets currently configured OpenMP max thread count
int get_num_threads();

// OpenMP parallelized RGB normalization: uint8 [0, 255] -> float [0.0f, 1.0f]
void normalize_rgb_uint8_to_float(
    const uint8_t* __restrict src,
    float* __restrict dst,
    size_t total_elements,
    int threads
);

// OpenMP parallelized RGB denormalization: float [0.0f, 1.0f] -> uint8 [0, 255] with clipping
void denormalize_rgb_float_to_uint8(
    const float* __restrict src,
    uint8_t* __restrict dst,
    size_t total_elements,
    int threads
);

// OpenMP parallelized HWC to CHW tensor reordering
void hwc_to_chw(
    const float* __restrict src,
    float* __restrict dst,
    int H, int W, int C,
    int threads
);

// OpenMP parallelized CHW to HWC tensor reordering
void chw_to_hwc(
    const float* __restrict src,
    float* __restrict dst,
    int H, int W, int C,
    int threads
);

// OpenMP parallelized reflection/replication padding to pad_H x pad_W
void pad_image_reflect(
    const float* __restrict src,
    float* __restrict dst,
    int in_H, int in_W, int out_H, int out_W, int C,
    int threads
);

// OpenMP parallelized cropping from out_H x out_W back to orig_H x orig_W
void crop_image(
    const float* __restrict src,
    float* __restrict dst,
    int in_H, int in_W, int out_H, int out_W, int C,
    int threads
);

} // namespace hpc_deblur
