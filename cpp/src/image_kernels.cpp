#include "image_kernels.hpp"
#include <omp.h>
#include <algorithm>
#include <cmath>

namespace hpc_deblur {

void set_num_threads(int threads) {
    if (threads > 0) {
        omp_set_num_threads(threads);
    }
}

int get_num_threads() {
    return omp_get_max_threads();
}

void normalize_rgb_uint8_to_float(
    const uint8_t* __restrict src,
    float* __restrict dst,
    size_t total_elements,
    int threads
) {
    int active_threads = (threads > 0) ? threads : omp_get_max_threads();
    const float inv255 = 1.0f / 255.0f;

    #pragma omp parallel for num_threads(active_threads) schedule(static)
    for (int64_t i = 0; i < static_cast<int64_t>(total_elements); ++i) {
        dst[i] = static_cast<float>(src[i]) * inv255;
    }
}

void denormalize_rgb_float_to_uint8(
    const float* __restrict src,
    uint8_t* __restrict dst,
    size_t total_elements,
    int threads
) {
    int active_threads = (threads > 0) ? threads : omp_get_max_threads();

    #pragma omp parallel for num_threads(active_threads) schedule(static)
    for (int64_t i = 0; i < static_cast<int64_t>(total_elements); ++i) {
        float val = src[i] * 255.0f + 0.5f;
        val = std::clamp(val, 0.0f, 255.0f);
        dst[i] = static_cast<uint8_t>(val);
    }
}

void hwc_to_chw(
    const float* __restrict src,
    float* __restrict dst,
    int H, int W, int C,
    int threads
) {
    int active_threads = (threads > 0) ? threads : omp_get_max_threads();
    const int spatial = H * W;

    #pragma omp parallel for collapse(2) num_threads(active_threads) schedule(static)
    for (int h = 0; h < H; ++h) {
        for (int w = 0; w < W; ++w) {
            int src_idx = (h * W + w) * C;
            int dst_pixel = h * W + w;
            for (int c = 0; c < C; ++c) {
                dst[c * spatial + dst_pixel] = src[src_idx + c];
            }
        }
    }
}

void chw_to_hwc(
    const float* __restrict src,
    float* __restrict dst,
    int H, int W, int C,
    int threads
) {
    int active_threads = (threads > 0) ? threads : omp_get_max_threads();
    const int spatial = H * W;

    #pragma omp parallel for collapse(2) num_threads(active_threads) schedule(static)
    for (int h = 0; h < H; ++h) {
        for (int w = 0; w < W; ++w) {
            int dst_idx = (h * W + w) * C;
            int src_pixel = h * W + w;
            for (int c = 0; c < C; ++c) {
                dst[dst_idx + c] = src[c * spatial + src_pixel];
            }
        }
    }
}

void pad_image_reflect(
    const float* __restrict src,
    float* __restrict dst,
    int in_H, int in_W, int out_H, int out_W, int C,
    int threads
) {
    int active_threads = (threads > 0) ? threads : omp_get_max_threads();

    #pragma omp parallel for collapse(2) num_threads(active_threads) schedule(static)
    for (int c = 0; c < C; ++c) {
        for (int h = 0; h < out_H; ++h) {
            int src_h = h;
            if (src_h >= in_H) {
                src_h = 2 * in_H - h - 2;
                if (src_h < 0) src_h = 0;
            }

            for (int w = 0; w < out_W; ++w) {
                int src_w = w;
                if (src_w >= in_W) {
                    src_w = 2 * in_W - w - 2;
                    if (src_w < 0) src_w = 0;
                }

                int src_idx = c * (in_H * in_W) + src_h * in_W + src_w;
                int dst_idx = c * (out_H * out_W) + h * out_W + w;
                dst[dst_idx] = src[src_idx];
            }
        }
    }
}

void crop_image(
    const float* __restrict src,
    float* __restrict dst,
    int in_H, int in_W, int out_H, int out_W, int C,
    int threads
) {
    int active_threads = (threads > 0) ? threads : omp_get_max_threads();

    #pragma omp parallel for collapse(2) num_threads(active_threads) schedule(static)
    for (int c = 0; c < C; ++c) {
        for (int h = 0; h < out_H; ++h) {
            for (int w = 0; w < out_W; ++w) {
                int src_idx = c * (in_H * in_W) + h * in_W + w;
                int dst_idx = c * (out_H * out_W) + h * out_W + w;
                dst[dst_idx] = src[src_idx];
            }
        }
    }
}

} // namespace hpc_deblur
