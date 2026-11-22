cmake_minimum_required(VERSION 3.20)
project(deblur_kernels LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# Enable OpenMP
find_package(OpenMP REQUIRED)

# Try locating pybind11 via installed package or Python
find_package(pybind11 CONFIG QUIET)
if(NOT pybind11_FOUND)
    execute_process(
        COMMAND python -c "import pybind11; print(pybind11.get_cmake_dir())"
        OUTPUT_VARIABLE PYBIND11_CMAKE_DIR
        OUTPUT_STRIP_TRAILING_WHITESPACE
        ERROR_QUIET
    )
    if(EXISTS "${PYBIND11_CMAKE_DIR}")
        list(APPEND CMAKE_PREFIX_PATH "${PYBIND11_CMAKE_DIR}")
        find_package(pybind11 CONFIG REQUIRED)
    else()
        include(FetchContent)
        FetchContent_Declare(
            pybind11
            GIT_REPOSITORY https://github.com/pybind/pybind11.git
            GIT_TAG v2.13.6
        )
        FetchContent_MakeAvailable(pybind11)
    endif()
endif()

# Include directories
include_directories(
    ${CMAKE_CURRENT_SOURCE_DIR}/cpp/include
)

# pybind11 native extension module
pybind11_add_module(
    deblur_kernels
    cpp/src/image_kernels.cpp
    cpp/src/metrics.cpp
    cpp/bindings/bindings.cpp
)

target_link_libraries(deblur_kernels PRIVATE OpenMP::OpenMP_CXX)

if(MSVC)
    target_compile_options(deblur_kernels PRIVATE /W4 /openmp /O2 /EHsc)
else()
    target_compile_options(deblur_kernels PRIVATE -Wall -Wextra -fopenmp -O3)
endif()
