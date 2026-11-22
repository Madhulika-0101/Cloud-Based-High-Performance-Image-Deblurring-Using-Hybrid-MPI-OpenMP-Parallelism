#include <pybind11/pybind11.h>
#include <pybind11/numpy.h>
#include "image_kernels.hpp"
#include "metrics.hpp"

namespace py = pybind11;

py::array_t<float> py_normalize_rgb(py::array_t<uint8_t> input, int threads = 0) {
    auto buf = input.request();
    if (buf.ndim != 3) {
        throw std::runtime_error("Input array must be 3D (H, W, C)");
    }
    int H = static_cast<int>(buf.shape[0]);
    int W = static_cast<int>(buf.shape[1]);
    int C = static_cast<int>(buf.shape[2]);
    size_t total = H * W * C;

    auto result = py::array_t<float>({H, W, C});
    auto res_buf = result.request();

    hpc_deblur::normalize_rgb_uint8_to_float(
        static_cast<const uint8_t*>(buf.ptr),
        static_cast<float*>(res_buf.ptr),
        total,
        threads
    );
    return result;
}

py::array_t<uint8_t> py_denormalize_rgb(py::array_t<float> input, int threads = 0) {
    auto buf = input.request();
    if (buf.ndim != 3) {
        throw std::runtime_error("Input array must be 3D (H, W, C)");
    }
    int H = static_cast<int>(buf.shape[0]);
    int W = static_cast<int>(buf.shape[1]);
    int C = static_cast<int>(buf.shape[2]);
    size_t total = H * W * C;

    auto result = py::array_t<uint8_t>({H, W, C});
    auto res_buf = result.request();

    hpc_deblur::denormalize_rgb_float_to_uint8(
        static_cast<const float*>(buf.ptr),
        static_cast<uint8_t*>(res_buf.ptr),
        total,
        threads
    );
    return result;
}

py::array_t<float> py_hwc_to_chw(py::array_t<float> input, int threads = 0) {
    auto buf = input.request();
    if (buf.ndim != 3) {
        throw std::runtime_error("Input array must be 3D (H, W, C)");
    }
    int H = static_cast<int>(buf.shape[0]);
    int W = static_cast<int>(buf.shape[1]);
    int C = static_cast<int>(buf.shape[2]);

    auto result = py::array_t<float>({C, H, W});
    auto res_buf = result.request();

    hpc_deblur::hwc_to_chw(
        static_cast<const float*>(buf.ptr),
        static_cast<float*>(res_buf.ptr),
        H, W, C,
        threads
    );
    return result;
}

py::array_t<float> py_chw_to_hwc(py::array_t<float> input, int threads = 0) {
    auto buf = input.request();
    if (buf.ndim != 3) {
        throw std::runtime_error("Input array must be 3D (C, H, W)");
    }
    int C = static_cast<int>(buf.shape[0]);
    int H = static_cast<int>(buf.shape[1]);
    int W = static_cast<int>(buf.shape[2]);

    auto result = py::array_t<float>({H, W, C});
    auto res_buf = result.request();

    hpc_deblur::chw_to_hwc(
        static_cast<const float*>(buf.ptr),
        static_cast<float*>(res_buf.ptr),
        H, W, C,
        threads
    );
    return result;
}

py::array_t<float> py_pad_image_reflect(py::array_t<float> input, int pad_H, int pad_W, int threads = 0) {
    auto buf = input.request();
    if (buf.ndim != 3) {
        throw std::runtime_error("Input array must be 3D (C, H, W)");
    }
    int C = static_cast<int>(buf.shape[0]);
    int H = static_cast<int>(buf.shape[1]);
    int W = static_cast<int>(buf.shape[2]);

    auto result = py::array_t<float>({C, pad_H, pad_W});
    auto res_buf = result.request();

    hpc_deblur::pad_image_reflect(
        static_cast<const float*>(buf.ptr),
        static_cast<float*>(res_buf.ptr),
        H, W, pad_H, pad_W, C,
        threads
    );
    return result;
}

py::array_t<float> py_crop_image(py::array_t<float> input, int orig_H, int orig_W, int threads = 0) {
    auto buf = input.request();
    if (buf.ndim != 3) {
        throw std::runtime_error("Input array must be 3D (C, H, W)");
    }
    int C = static_cast<int>(buf.shape[0]);
    int pad_H = static_cast<int>(buf.shape[1]);
    int pad_W = static_cast<int>(buf.shape[2]);

    auto result = py::array_t<float>({C, orig_H, orig_W});
    auto res_buf = result.request();

    hpc_deblur::crop_image(
        static_cast<const float*>(buf.ptr),
        static_cast<float*>(res_buf.ptr),
        pad_H, pad_W, orig_H, orig_W, C,
        threads
    );
    return result;
}

double py_calculate_psnr(py::array_t<float> img1, py::array_t<float> img2, double max_val = 1.0, int threads = 0) {
    auto b1 = img1.request();
    auto b2 = img2.request();
    if (b1.size != b2.size) {
        throw std::runtime_error("Image arrays must have identical total sizes");
    }
    return hpc_deblur::calculate_psnr(
        static_cast<const float*>(b1.ptr),
        static_cast<const float*>(b2.ptr),
        b1.size,
        max_val,
        threads
    );
}

double py_calculate_ssim(py::array_t<float> img1, py::array_t<float> img2, int threads = 0) {
    auto b1 = img1.request();
    auto b2 = img2.request();
    if (b1.ndim != 3 || b2.ndim != 3) {
        throw std::runtime_error("Input arrays must be 3D (C, H, W)");
    }
    int C = static_cast<int>(b1.shape[0]);
    int H = static_cast<int>(b1.shape[1]);
    int W = static_cast<int>(b1.shape[2]);

    return hpc_deblur::calculate_ssim(
        static_cast<const float*>(b1.ptr),
        static_cast<const float*>(b2.ptr),
        H, W, C,
        threads
    );
}

PYBIND11_MODULE(deblur_kernels, m) {
    m.doc() = "High-Performance C++ OpenMP Image Processing and Metric Kernels";

    m.def("set_num_threads", &hpc_deblur::set_num_threads, "Set OpenMP thread count", py::arg("threads"));
    m.def("get_num_threads", &hpc_deblur::get_num_threads, "Get OpenMP max thread count");
    m.def("normalize_rgb", &py_normalize_rgb, "Normalize uint8 RGB to float [0, 1]", py::arg("input"), py::arg("threads") = 0);
    m.def("denormalize_rgb", &py_denormalize_rgb, "Denormalize float [0, 1] to uint8", py::arg("input"), py::arg("threads") = 0);
    m.def("hwc_to_chw", &py_hwc_to_chw, "Reorder tensor HWC to CHW", py::arg("input"), py::arg("threads") = 0);
    m.def("chw_to_hwc", &py_chw_to_hwc, "Reorder tensor CHW to HWC", py::arg("input"), py::arg("threads") = 0);
    m.def("pad_image_reflect", &py_pad_image_reflect, "Pad image reflectively to pad_H x pad_W", py::arg("input"), py::arg("pad_H"), py::arg("pad_W"), py::arg("threads") = 0);
    m.def("crop_image", &py_crop_image, "Crop image from padded dimensions to orig_H x orig_W", py::arg("input"), py::arg("orig_H"), py::arg("orig_W"), py::arg("threads") = 0);
    m.def("calculate_psnr", &py_calculate_psnr, "Calculate PSNR", py::arg("img1"), py::arg("img2"), py::arg("max_val") = 1.0, py::arg("threads") = 0);
    m.def("calculate_ssim", &py_calculate_ssim, "Calculate SSIM", py::arg("img1"), py::arg("img2"), py::arg("threads") = 0);
}
