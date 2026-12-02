#!/usr/bin/env bash
set -euo pipefail

# Phase 7.3.2 — Native Ubuntu 24.04 Linux Validation Runner
# Copies phase7_3_1 code into a fresh ext4 /tmp directory (never mutating Windows
# files) and executes:
#   1. bash -n across all 6 Bash scripts
#   2. python3 -m py_compile lib/deploy_helper.py
#   3. tests/test_security_unit.py (native POSIX O_NOFOLLOW, 0600/0700, symlinks)
#   4. tests/test_native_linux.py (real ext4 kernel security & full Bash E2E)

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
WORK_DIR="$(mktemp -d /tmp/phase732_linux_val_XXXXXX)"
trap 'rm -rf -- "$WORK_DIR"' EXIT

cp -r "${SRC_DIR}/lib" "${SRC_DIR}/bash" "${SRC_DIR}/tests" "$WORK_DIR/"
chmod +x "${WORK_DIR}"/bash/*.sh

echo "=== Host Info ==="
uname -a
grep -E '^(PRETTY_NAME|VERSION_ID)=' /etc/os-release || true
python3 --version
if command -v shellcheck >/dev/null 2>&1; then
    echo "shellcheck: $(shellcheck --version | head -n 2 | tr '\n' ' ')"
    shellcheck "${WORK_DIR}"/bash/*.sh
else
    echo "shellcheck: NOT INSTALLED (NOT RUN)"
fi

echo "=== Syntax checks (native Ubuntu bash -n & py_compile) ==="
python3 -m py_compile "${WORK_DIR}/lib/deploy_helper.py"
for s in "${WORK_DIR}"/bash/*.sh; do
    bash -n "$s"
    echo "bash -n OK: $(basename "$s")"
done

echo "=== Running test_security_unit.py on native Ubuntu 24.04 ==="
python3 "${WORK_DIR}/tests/test_security_unit.py"

echo "=== Running test_native_linux.py on native Ubuntu 24.04 ==="
python3 "${WORK_DIR}/tests/test_native_linux.py"

echo "=== ALL NATIVE LINUX VALIDATION SUITES PASSED ==="
