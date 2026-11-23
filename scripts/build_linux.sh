#!/usr/bin/env bash
# ==============================================================================
# scripts/build_linux.sh
# Automated compilation of C++/OpenMP PyBind11 kernel extension on Linux
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

cd "${PROJECT_ROOT}"

echo "================================================================="
echo "   Building deblur_kernels C++/OpenMP Extension for Linux"
echo "================================================================="
echo "Project root: ${PROJECT_ROOT}"

# 1. Check prerequisites
command -v cmake >/dev/null 2>&1 || {
    echo "[ERROR] cmake not found. Install via: sudo apt install -y cmake" >&2
    exit 1
}

command -v g++ >/dev/null 2>&1 || {
    echo "[ERROR] g++ not found. Install via: sudo apt install -y build-essential" >&2
    exit 1
}

# 2. Determine Python executable
PYTHON="${PYTHON:-python3}"
echo "Using Python: $(${PYTHON} --version)"

# 3. Clean prior build directory
echo "[1/4] Preparing build directory..."
rm -rf build_linux
mkdir -p build_linux

# 4. Run CMake configure with OpenMP
echo "[2/4] Configuring with CMake..."
cmake -B build_linux \
    -DCMAKE_BUILD_TYPE=Release \
    -DPYTHON_EXECUTABLE="$(${PYTHON} -c "import sys; print(sys.executable)")"

# 5. Compile extension
NPROC=$(nproc 2>/dev/null || echo 4)
echo "[3/4] Compiling deblur_kernels with ${NPROC} parallel jobs..."
cmake --build build_linux --config Release -j"${NPROC}"

# 6. Locate and copy the built shared object (.so)
echo "[4/4] Installing shared library to project root..."
SO_FILE=$(find build_linux -name "deblur_kernels*.so" | head -n 1)

if [ -z "${SO_FILE}" ] || [ ! -f "${SO_FILE}" ]; then
    echo "[ERROR] Built shared object 'deblur_kernels*.so' not found!" >&2
    exit 1
fi

cp "${SO_FILE}" "${PROJECT_ROOT}/"
SO_BASENAME="$(basename "${SO_FILE}")"
echo "Copied ${SO_BASENAME} to ${PROJECT_ROOT}/"

# 7. Verification test
echo "================================================================="
echo "Verifying compiled extension..."
${PYTHON} -c "
import deblur_kernels
print('[OK] Successfully imported deblur_kernels module!')
deblur_kernels.set_num_threads(2)
print('[OK] set_num_threads(2) executed successfully!')
"

echo "================================================================="
echo "  Linux C++ Extension Built and Verified Successfully! "
echo "================================================================="
