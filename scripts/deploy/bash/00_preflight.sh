#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Phase 7.3.1 / 7.3.3 — Step 0: Strictly Read-Only Pre-Flight Inspection on EC2
#
# Security guarantees:
#   - Performs ZERO filesystem mutations (no mkdir, no writes, no restarts).
#   - Can run either alongside `lib/deploy_helper.py` OR standalone via SSH stdin
#     (`ssh ... bash -s < 00_preflight.sh`) without creating any remote files.
#   - Inspects Ubuntu version, CPU/memory/swap, disk space, app/API/frontend
#     layout & permissions, Nginx status/config, systemd unit & drop-ins
#     (including UnsetEnvironment, EnvironmentFiles, DropInPaths), Python/uv,
#     venv heavy packages, existing backups (read-only), and local API endpoints.
# ==============================================================================

if [ "$#" -ne 0 ]; then
    echo "ERROR: 00_preflight.sh takes no positional arguments" >&2
    exit 1
fi

PYTHON_BIN="${PYTHON_BIN:-$(command -v python3 || command -v python || true)}"
if [ -z "$PYTHON_BIN" ]; then
    echo "ERROR: Python 3 interpreter not found" >&2
    exit 1
fi

# Resolve paths either via deploy_helper.py (when present locally or in test mode)
# or strictly pinned read-only production defaults (when piped over SSH stdin).
DEPLOY_HELPER="${DEPLOY_HELPER:-}"
if [ -z "$DEPLOY_HELPER" ] && [ -n "${BASH_SOURCE[0]:-}" ] && [ "${BASH_SOURCE[0]}" != "bash" ]; then
    _CAND="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../lib/deploy_helper.py"
    if [ -f "$_CAND" ] && [ ! -L "$_CAND" ]; then
        DEPLOY_HELPER="$_CAND"
    fi
fi

if [ -n "$DEPLOY_HELPER" ]; then
    if [ ! -f "$DEPLOY_HELPER" ] || [ -L "$DEPLOY_HELPER" ]; then
        echo "ERROR: Invalid DEPLOY_HELPER path: $DEPLOY_HELPER" >&2
        exit 1
    fi
    load_kv_from_helper() {
        local k v
        while IFS= read -r -d '' k && IFS= read -r -d '' v; do
            case "$k" in
                ROOT|HOME_DIR|APP_DIR|SRC_DIR|API_DIR|WWW_PARENT|WWW_ROOT|BACKUP_ROOT|MANIFEST_DIR|STAGE_BASE|SYSTEMD_DIR|UNIT_NAME|DROPIN_DIR|DROPIN_FILE)
                    printf -v "$k" '%s' "$v"
                    ;;
                *)
                    echo "ERROR: Unexpected key from helper: $k" >&2
                    return 1
                    ;;
            esac
        done
    }
    exec 3< <("$PYTHON_BIN" "$DEPLOY_HELPER" resolve-paths)
    HELPER_PID=$!
    load_kv_from_helper <&3
    READ_RC=$?
    exec 3<&-
    wait "$HELPER_PID"
    HELPER_RC=$?
    if [ "$HELPER_RC" -ne 0 ] || [ "$READ_RC" -ne 0 ]; then
        echo "ERROR: Failed to resolve operational paths" >&2
        exit 1
    fi
else
    if [ "${DEPLOY_ALLOW_TEST_ROOT:-0}" = "1" ] || [ -n "${DEPLOY_TEST_ROOT:-}" ]; then
        echo "ERROR: Test root mode requires DEPLOY_HELPER" >&2
        exit 1
    fi
    HOME_DIR="/home/ubuntu"
    APP_DIR="/home/ubuntu/Cloud-HPC-Image-Deblurring"
    API_DIR="/home/ubuntu/Cloud-HPC-Image-Deblurring/src/api"
    WWW_PARENT="/var/www"
    WWW_ROOT="/var/www/cloud-hpc-deblur"
    BACKUP_ROOT="/home/ubuntu/backups"
    STAGE_BASE="/tmp"
    UNIT_NAME="cloud-hpc-deblur.service"
    DROPIN_DIR="/etc/systemd/system/${UNIT_NAME}.d"
fi

echo "=== Host OS, CPU, Memory & Swap (read-only) ==="
if [ -r /etc/os-release ]; then
    grep -E '^(PRETTY_NAME|VERSION_ID)=' /etc/os-release || true
fi
echo "CPUs: $(nproc 2>/dev/null || echo unknown)"
free -h 2>/dev/null || true
echo "User: $(id)"
echo "Python3: $("$PYTHON_BIN" --version 2>&1)"
echo "uv: $(command -v uv >/dev/null 2>&1 && uv --version 2>&1 || echo 'not installed')"

echo "=== Git status (remote, read-only) ==="
if [ -d "${APP_DIR}/.git" ]; then
    git -C "$APP_DIR" rev-parse HEAD
    git -C "$APP_DIR" status -s
else
    echo "NOT_A_GIT_REPO: $APP_DIR (no .git directory)"
fi
ls -ld "$APP_DIR" "$API_DIR" 2>/dev/null || true
ls -la "$API_DIR" "${API_DIR}/routes" 2>/dev/null || true

echo "=== Web root & Nginx inspection (read-only) ==="
if [ -L "$WWW_ROOT" ]; then
    echo "WWW_ROOT_KIND=symlink target=$(readlink "$WWW_ROOT") resolved=$(readlink -f "$WWW_ROOT" 2>/dev/null || echo broken)"
elif [ -d "$WWW_ROOT" ]; then
    echo "WWW_ROOT_KIND=dir mode=$(stat -c '%a' "$WWW_ROOT") owner=$(stat -c '%u:%g' "$WWW_ROOT")"
elif [ -e "$WWW_ROOT" ]; then
    echo "WWW_ROOT_KIND=unexpected_file_type" >&2
    exit 1
else
    echo "WWW_ROOT_KIND=missing"
fi
echo "Nginx active: $(systemctl is-active nginx 2>/dev/null || echo unknown)"
if [ -d /etc/nginx/sites-enabled ]; then
    ls -la /etc/nginx/sites-enabled 2>/dev/null || true
    for cfg in /etc/nginx/sites-enabled/*; do
        if [ -r "$cfg" ]; then
            echo "--- Nginx config: $cfg ---"
            cat "$cfg"
        fi
    done
fi

echo "=== Systemd unit & effective configuration (read-only) ==="
systemctl cat "$UNIT_NAME"
systemctl show "$UNIT_NAME" \
    -p LoadState -p UnitFileState -p FragmentPath -p DropInPaths \
    -p Environment -p EnvironmentFiles -p UnsetEnvironment -p PassEnvironment \
    -p ActiveState -p SubState -p MainPID -p MemoryCurrent

ENV_STR="$(systemctl show -p Environment --value "$UNIT_NAME")"
UNSET_STR="$(systemctl show -p UnsetEnvironment --value "$UNIT_NAME")"
DROPIN_PATHS_STR="$(systemctl show -p DropInPaths --value "$UNIT_NAME")"

if [ -n "$DEPLOY_HELPER" ]; then
    "$PYTHON_BIN" "$DEPLOY_HELPER" systemd-inspect-env \
        --env-str "$ENV_STR" \
        --unset-env-str "$UNSET_STR" \
        --dropin-paths-str "$DROPIN_PATHS_STR"
else
    "$PYTHON_BIN" - "$ENV_STR" "$UNSET_STR" "$DROPIN_PATHS_STR" <<'PYEOF'
import os, sys
env_str, unset_str, dropin_paths_str = sys.argv[1:4]
print("Raw Environment property:", repr(env_str))
print("Raw UnsetEnvironment property:", repr(unset_str))
for dp in [p.strip() for p in dropin_paths_str.split() if p.strip()]:
    if os.path.isfile(dp):
        try:
            with open(dp, "r", encoding="utf-8", errors="replace") as f:
                for idx, line in enumerate(f, 1):
                    if "HPC_WORKER_MODE" in line:
                        print(f"Drop-in {dp}:{idx}: {line.rstrip()}")
        except OSError as exc:
            print(f"Drop-in {dp}: unreadable ({exc})")
PYEOF
fi

echo "=== Venv heavy-package check (read-only) ==="
VENV_PY="${APP_DIR}/.venv/bin/python"
if [ -x "$VENV_PY" ]; then
    "$VENV_PY" -c '
import importlib.util
for pkg in ("torch", "mpi4py", "deblur_kernels", "fastapi", "uvicorn", "psutil", "cv2", "numpy", "filelock"):
    print(pkg, "INSTALLED" if importlib.util.find_spec(pkg) else "absent")
'
else
    echo "WARNING: Venv python not found at $VENV_PY" >&2
fi

echo "=== Existing backups & staging directories (read-only) ==="
if [ -e "$BACKUP_ROOT" ] || [ -L "$BACKUP_ROOT" ]; then
    ls -ld "$BACKUP_ROOT"
    ls -la "$BACKUP_ROOT" 2>/dev/null || true
else
    echo "BACKUP_ROOT does not exist yet: $BACKUP_ROOT"
fi
ls -ld "${STAGE_BASE}"/deploy_stage_* 2>/dev/null || echo "No existing deploy_stage_* directories in ${STAGE_BASE}"

echo "=== Local API endpoints (read-only) ==="
if command -v curl >/dev/null 2>&1; then
    echo -n "/api/health: "
    curl -fsS --max-time 5 "http://127.0.0.1:8000/api/health" 2>&1 || echo "(unreachable)"
    echo ""
    echo -n "/api/system: "
    curl -fsS --max-time 5 "http://127.0.0.1:8000/api/system" 2>&1 || echo "(unreachable)"
    echo ""
fi

echo "=== Disk space (KB, read-only) ==="
df -Pk "$HOME_DIR" "$STAGE_BASE" "$WWW_PARENT"
