#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Phase 7.3.1 — Step 2: Safe Staging Directory Preparation
#
# Security guarantees:
#   - Validates manifest via deploy_helper.py (no sourcing).
#   - NEVER runs blind `rm -rf "$STAGE_ROOT"`.
#   - Refuses pre-existing STAGE_ROOT by default.
#   - Only recovers an existing incomplete staging dir when `--recover-incomplete`
#     is explicitly supplied AND ownership marker `.deploy_stage_owner.json`
#     proves it belongs to the exact DEPLOY_TS + OPERATION_ID with all states
#     still NOT_STARTED.
#   - Creates STAGE_ROOT exclusively with mode 0700 and ownership marker (0600).
# ==============================================================================

if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
    echo "Usage: $0 <DEPLOY_TS:YYYYMMDD_HHMMSS> [--recover-incomplete]" >&2
    exit 1
fi

DEPLOY_TS="$1"
RECOVER_FLAG=()
if [ "$#" -eq 2 ]; then
    if [ "$2" != "--recover-incomplete" ]; then
        echo "ERROR: Unknown option: $2" >&2
        exit 1
    fi
    RECOVER_FLAG=("--recover-incomplete")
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
            STAGE_BASE|STAGE_ROOT|MANIFEST_PATH)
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

AVAIL_TMP_KB="$(df -Pk "$STAGE_BASE" | awk 'NR==2 {print $4}')"
if [ -z "$AVAIL_TMP_KB" ] || [ "$AVAIL_TMP_KB" -lt 102400 ]; then
    echo "ERROR: Insufficient staging disk space on $STAGE_BASE: ${AVAIL_TMP_KB:-0}KB < 102400KB" >&2
    exit 1
fi

RES_JSON="$("$PYTHON_BIN" "$DEPLOY_HELPER" stage-prepare --deploy-ts "$DEPLOY_TS" "${RECOVER_FLAG[@]}")"
echo "Staging directory prepared safely: $STAGE_ROOT"
echo "$RES_JSON"
