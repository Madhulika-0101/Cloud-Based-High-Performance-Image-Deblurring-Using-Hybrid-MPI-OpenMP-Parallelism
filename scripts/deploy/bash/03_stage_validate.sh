#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Phase 7.3.1 — Step 3: Pre-Extraction Archive Audit & Staged Artifact Validation
#
# Security guarantees:
#   - Validates manifest and staging ownership marker BEFORE touching archives.
#   - Audits every tar member BEFORE writing any file (rejects absolute paths,
#     `..`, symlinks, hardlinks, FIFOs, devices, duplicates, unexpected roots,
#     and archive bombs).
#   - Extracts safely member-by-member using O_CREAT|O_EXCL|O_NOFOLLOW.
#   - Validates all 11 required API files, Python compilation (py_compile),
#     AST check rejecting unguarded heavy imports (torch/mpi4py/deblur_kernels/
#     src.inference), frontend index.html, JS bundle markers, and absence of
#     hardcoded localhost/127.0.0.1:8000.
#   - Records STAGED_API_SHA256 and STAGED_DIST_SHA256 in the manifest BEFORE
#     removing uploaded tarballs (never deletes archives before validation passes).
# ==============================================================================

if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
    echo "Usage: $0 <DEPLOY_TS:YYYYMMDD_HHMMSS> [--keep-archives]" >&2
    exit 1
fi

DEPLOY_TS="$1"
KEEP_FLAG=()
if [ "$#" -eq 2 ]; then
    if [ "$2" != "--keep-archives" ]; then
        echo "ERROR: Unknown option: $2" >&2
        exit 1
    fi
    KEEP_FLAG=("--keep-archives")
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_HELPER="${DEPLOY_HELPER:-${SCRIPT_DIR}/../lib/deploy_helper.py}"
PYTHON_BIN="${PYTHON_BIN:-$(command -v python3 || command -v python || true)}"

if [ -z "$PYTHON_BIN" ]; then
    echo "ERROR: Python 3 interpreter not found" >&2
    exit 1
fi
if [ ! -f "$DEPLOY_HELPER" ] || [ -L "$DEPLOY_HELPER" ]; then
    echo "ERROR: Valid deploy helper not found: $DEPLOY_HELPER" >&2
    exit 1
fi

"$PYTHON_BIN" "$DEPLOY_HELPER" validate-ts "$DEPLOY_TS" >/dev/null

load_kv_from_helper() {
    local k v
    while IFS= read -r -d '' k && IFS= read -r -d '' v; do
        case "$k" in
            STAGE_ROOT|API_STAGE_DIR|WWW_STAGE_DIR)
                printf -v "$k" '%s' "$v"
                ;;
            *)
                ;;
        esac
    done
}

exec 3< <("$PYTHON_BIN" "$DEPLOY_HELPER" resolve-paths --deploy-ts "$DEPLOY_TS")
HELPER_PID=$!
load_kv_from_helper <&3
READ_RC=$?
exec 3<&-
wait "$HELPER_PID"
HELPER_RC=$?
if [ "$HELPER_RC" -ne 0 ] || [ "$READ_RC" -ne 0 ]; then
    echo "ERROR: Failed to resolve staging paths" >&2
    exit 1
fi

VAL_JSON="$("$PYTHON_BIN" "$DEPLOY_HELPER" stage-validate --deploy-ts "$DEPLOY_TS" "${KEEP_FLAG[@]}")"

# Apply clean non-world-writable permissions on validated staged directories
chmod -R u+rwX,go+rX,go-w -- "$API_STAGE_DIR" "$WWW_STAGE_DIR"

echo "Staging validated successfully at ${STAGE_ROOT}"
echo "$VAL_JSON"
