#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Phase 7.3.1 — Step 1: Collision-Safe Backups, Disk Checks & Atomic JSON Manifest
#
# Security guarantees:
#   - Validates DEPLOY_TS strictly and rejects unexpected arguments.
#   - Verifies canonical paths and absence of ancestor symlinks via deploy_helper.py.
#   - Checks all collisions and disk space BEFORE mutating the filesystem.
#   - Creates backups via deploy_helper.py safe-backup (dereference=False for nested
#     entries, O_CREAT|O_EXCL|O_NOFOLLOW temp files, atomic no-clobber os.link,
#     SHA-256 digest and deterministic tree fingerprint).
#   - Refuses symlinked DROPIN_FILE or UNIT_FRAG.
#   - Publishes non-executable JSON manifest atomically without clobbering
#     (zero unquoted Python heredoc interpolation).
# ==============================================================================

if [ "$#" -ne 1 ]; then
    echo "Usage: $0 <DEPLOY_TS:YYYYMMDD_HHMMSS>" >&2
    exit 1
fi
DEPLOY_TS="$1"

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
            ROOT|HOME_DIR|APP_DIR|SRC_DIR|API_DIR|WWW_PARENT|WWW_ROOT|BACKUP_ROOT|MANIFEST_DIR|STAGE_BASE|SYSTEMD_DIR|UNIT_NAME|DROPIN_DIR|DROPIN_FILE|\
            DEPLOY_TS|API_PREV_DIR|WWW_PREV_DIR|WWW_NEXT_DIR|STAGE_ROOT|API_STAGE_DIR|WWW_STAGE_DIR|MANIFEST_PATH|API_TAR_BAK|WWW_TAR_BAK|SYSTEMD_BAK_DIR|UNIT_BAK|DROPIN_BAK)
                printf -v "$k" '%s' "$v"
                ;;
            *)
                echo "ERROR: Unexpected key from helper: $k" >&2
                return 1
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
    echo "ERROR: Failed to resolve paths for DEPLOY_TS=$DEPLOY_TS" >&2
    exit 1
fi

# Validate ancestor paths (no unexpected symlinks, API_DIR is real dir)
"$PYTHON_BIN" "$DEPLOY_HELPER" check-paths --deploy-ts "$DEPLOY_TS" >/dev/null

# Collision checks BEFORE creating any backup directory or archive
COLLISION_TARGETS=(
    "$API_TAR_BAK"
    "$WWW_TAR_BAK"
    "$UNIT_BAK"
    "$DROPIN_BAK"
    "$SYSTEMD_BAK_DIR"
    "$MANIFEST_PATH"
    "$API_PREV_DIR"
    "$WWW_PREV_DIR"
    "$WWW_NEXT_DIR"
    "$STAGE_ROOT"
    "${API_DIR}.tar_restore_${DEPLOY_TS}"
    "${WWW_ROOT}.tar_restore_${DEPLOY_TS}"
)
for target in "${COLLISION_TARGETS[@]}"; do
    if [ -e "$target" ] || [ -L "$target" ]; then
        echo "ERROR: Collision detected — destination already exists: $target" >&2
        exit 1
    fi
done

check_disk_space() {
    local target_path="$1"
    local min_kb="$2"
    local label="$3"
    local avail_kb
    avail_kb="$(df -Pk "$target_path" | awk 'NR==2 {print $4}')"
    if [ -z "$avail_kb" ] || [ "$avail_kb" -lt "$min_kb" ]; then
        echo "ERROR: Insufficient disk space on $label ($target_path): avail=${avail_kb:-0}KB < required=${min_kb}KB" >&2
        exit 1
    fi
    echo "Disk check OK [$label]: avail=${avail_kb}KB >= required=${min_kb}KB"
}

API_KB="$(du -sk "$API_DIR" | awk '{print $1}')"
WWW_KB=0
if [ -L "$WWW_ROOT" ] && [ -d "$WWW_ROOT" ]; then
    WWW_KB="$(du -sk "$(readlink -f "$WWW_ROOT")" 2>/dev/null | awk '{print $1}' || echo 0)"
elif [ -d "$WWW_ROOT" ]; then
    WWW_KB="$(du -sk "$WWW_ROOT" | awk '{print $1}')"
fi

REQ_BACKUP_KB=$(( 2 * API_KB + 2 * WWW_KB + 51200 ))
if [ "$REQ_BACKUP_KB" -lt 102400 ]; then REQ_BACKUP_KB=102400; fi
REQ_TMP_KB=$(( API_KB + WWW_KB + 51200 ))
if [ "$REQ_TMP_KB" -lt 102400 ]; then REQ_TMP_KB=102400; fi
REQ_WWW_KB=$(( 2 * WWW_KB + 20480 ))
if [ "$REQ_WWW_KB" -lt 51200 ]; then REQ_WWW_KB=51200; fi

# Check disk space BEFORE creating backup directories
check_disk_space "$HOME_DIR" "$REQ_BACKUP_KB" "backups_parent"
check_disk_space "$STAGE_BASE" "$REQ_TMP_KB" "tmp_staging"
check_disk_space "$WWW_PARENT" "$REQ_WWW_KB" "www_parent"

# Create backup directories with strict 0700 permissions; SYSTEMD_BAK_DIR must be exclusive
mkdir -p -m 700 "$BACKUP_ROOT" "$MANIFEST_DIR"
chmod 700 "$BACKUP_ROOT" "$MANIFEST_DIR"
mkdir -m 700 "$SYSTEMD_BAK_DIR"

parse_json_field() {
    local json_input="$1"
    local field_name="$2"
    "$PYTHON_BIN" -c 'import json, sys; d = json.load(sys.stdin); v = d.get(sys.argv[1], ""); print(v if isinstance(v, str) else str(v), end="")' "$field_name" <<< "$json_input"
}

# Backup API (dereference=False, exclusive temp, verified, atomic no-clobber)
API_BAK_JSON="$("$PYTHON_BIN" "$DEPLOY_HELPER" safe-backup \
    --deploy-ts "$DEPLOY_TS" \
    --src "$API_DIR" \
    --dest "$API_TAR_BAK" \
    --arc-root "api" \
    --require "api/app.py" \
    --require "api/routes/benchmarks.py" \
    --require "api/routes/health.py" \
    --require "api/routes/jobs.py" \
    --require "api/routes/system.py")"
API_TAR_SHA256="$(parse_json_field "$API_BAK_JSON" "archive_sha256")"
API_ORIG_FP="$(parse_json_field "$API_BAK_JSON" "tree_fingerprint")"
echo "Verified API backup: $API_TAR_BAK (sha256=${API_TAR_SHA256})"

# Backup Frontend & capture exact original state
WWW_ORIG_KIND="missing"
WWW_ORIG_TARGET=""
WWW_ORIG_MODE=""
WWW_ORIG_OWNER=""
WWW_TAR_SHA256=""
WWW_ORIG_FP=""

if [ -L "$WWW_ROOT" ]; then
    WWW_ORIG_KIND="symlink"
    WWW_ORIG_TARGET="$(readlink "$WWW_ROOT")"
    if [ -z "$WWW_ORIG_TARGET" ]; then
        echo "ERROR: Empty symlink target for $WWW_ROOT" >&2
        exit 1
    fi
    if [ -d "$WWW_ROOT" ]; then
        WWW_BAK_JSON="$("$PYTHON_BIN" "$DEPLOY_HELPER" safe-backup \
            --deploy-ts "$DEPLOY_TS" \
            --src "$WWW_ROOT" \
            --dest "$WWW_TAR_BAK" \
            --arc-root "cloud-hpc-deblur" \
            --allow-root-symlink)"
        WWW_TAR_SHA256="$(parse_json_field "$WWW_BAK_JSON" "archive_sha256")"
        WWW_ORIG_FP="$(parse_json_field "$WWW_BAK_JSON" "tree_fingerprint")"
        echo "Verified frontend symlink-target backup: $WWW_TAR_BAK (sha256=${WWW_TAR_SHA256})"
    fi
elif [ -d "$WWW_ROOT" ]; then
    WWW_ORIG_KIND="dir"
    WWW_ORIG_MODE="$(stat -c '%a' "$WWW_ROOT")"
    WWW_ORIG_OWNER="$(stat -c '%u:%g' "$WWW_ROOT")"
    WWW_BAK_JSON="$("$PYTHON_BIN" "$DEPLOY_HELPER" safe-backup \
        --deploy-ts "$DEPLOY_TS" \
        --src "$WWW_ROOT" \
        --dest "$WWW_TAR_BAK" \
        --arc-root "cloud-hpc-deblur" \
        --require "cloud-hpc-deblur/index.html")"
    WWW_TAR_SHA256="$(parse_json_field "$WWW_BAK_JSON" "archive_sha256")"
    WWW_ORIG_FP="$(parse_json_field "$WWW_BAK_JSON" "tree_fingerprint")"
    echo "Verified frontend dir backup: $WWW_TAR_BAK (sha256=${WWW_TAR_SHA256})"
elif [ -e "$WWW_ROOT" ]; then
    echo "ERROR: $WWW_ROOT exists but is neither directory nor symlink" >&2
    exit 1
fi

# Backup systemd unit file (if present as a regular file inside permitted systemd roots)
UNIT_FRAG="$(systemctl show -p FragmentPath --value "$UNIT_NAME")"
UNIT_BAK_RECORDED=""
UNIT_BAK_SHA256=""
if [ -n "$UNIT_FRAG" ]; then
    if [ -L "$UNIT_FRAG" ]; then
        echo "ERROR: Systemd FragmentPath is unexpectedly a symlink: $UNIT_FRAG" >&2
        exit 1
    fi
    if [ -f "$UNIT_FRAG" ]; then
        CANON_UNIT_FRAG="$(readlink -f "$UNIT_FRAG" 2>/dev/null || printf '%s' "$UNIT_FRAG")"
        case "$CANON_UNIT_FRAG" in
            /etc/systemd/system/*|/lib/systemd/system/*|/usr/lib/systemd/system/*|*/etc/systemd/system/*)
                ;;
            *)
                echo "ERROR: Unexpected systemd FragmentPath outside permitted roots: $CANON_UNIT_FRAG" >&2
                exit 1
                ;;
        esac
        install -m 600 -- "$UNIT_FRAG" "$UNIT_BAK"
        UNIT_BAK_RECORDED="$UNIT_BAK"
        UNIT_BAK_SHA256="$("$PYTHON_BIN" "$DEPLOY_HELPER" file-sha256 "$UNIT_BAK")"
    fi
fi

# Inspect and back up existing systemd drop-in (reject symlinks)
DROPIN_DIR_EXISTED="0"
if [ -L "$DROPIN_DIR" ]; then
    echo "ERROR: Systemd drop-in directory is unexpectedly a symlink: $DROPIN_DIR" >&2
    exit 1
elif [ -d "$DROPIN_DIR" ]; then
    DROPIN_DIR_EXISTED="1"
fi

DROPIN_EXISTED="0"
DROPIN_ORIG_MODE="644"
DROPIN_ORIG_UID="0"
DROPIN_ORIG_GID="0"
DROPIN_ORIG_SHA256=""

if [ -L "$DROPIN_FILE" ]; then
    echo "ERROR: Systemd drop-in file is unexpectedly a symlink: $DROPIN_FILE" >&2
    exit 1
elif [ -f "$DROPIN_FILE" ]; then
    DROPIN_EXISTED="1"
    DROPIN_ORIG_MODE="$(stat -c '%a' "$DROPIN_FILE")"
    DROPIN_ORIG_UID="$(stat -c '%u' "$DROPIN_FILE")"
    DROPIN_ORIG_GID="$(stat -c '%g' "$DROPIN_FILE")"
    sudo install -m 600 -o "$(id -u)" -g "$(id -g)" -- "$DROPIN_FILE" "$DROPIN_BAK"
    DROPIN_ORIG_SHA256="$("$PYTHON_BIN" "$DEPLOY_HELPER" file-sha256 "$DROPIN_BAK")"
elif [ -e "$DROPIN_FILE" ]; then
    echo "ERROR: Systemd drop-in path exists as non-regular file: $DROPIN_FILE" >&2
    exit 1
fi

# Atomically publish non-executable JSON manifest without clobbering
INIT_JSON="$("$PYTHON_BIN" "$DEPLOY_HELPER" manifest-init \
    --deploy-ts "$DEPLOY_TS" \
    --www-orig-kind "$WWW_ORIG_KIND" \
    --www-orig-target "$WWW_ORIG_TARGET" \
    --www-orig-mode "$WWW_ORIG_MODE" \
    --www-orig-owner "$WWW_ORIG_OWNER" \
    --api-tar-sha256 "$API_TAR_SHA256" \
    --api-orig-fingerprint "$API_ORIG_FP" \
    --www-tar-sha256 "$WWW_TAR_SHA256" \
    --www-orig-fingerprint "$WWW_ORIG_FP" \
    --unit-bak "$UNIT_BAK_RECORDED" \
    --unit-bak-sha256 "$UNIT_BAK_SHA256" \
    --dropin-dir-existed "$DROPIN_DIR_EXISTED" \
    --dropin-existed "$DROPIN_EXISTED" \
    --dropin-orig-mode "$DROPIN_ORIG_MODE" \
    --dropin-orig-uid "$DROPIN_ORIG_UID" \
    --dropin-orig-gid "$DROPIN_ORIG_GID" \
    --dropin-orig-sha256 "$DROPIN_ORIG_SHA256")"

echo "Manifest initialized securely (0600 JSON, no-clobber, fsynced): $MANIFEST_PATH"
echo "$INIT_JSON"
