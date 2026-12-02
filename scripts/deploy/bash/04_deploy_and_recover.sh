#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Phase 7.3.1 — Step 4: Hardened Transactional Deployment with Controlled Recovery
#
# Security & reliability properties:
#   - Validates manifest via deploy_helper.py (zero `source`, zero `eval`).
#   - Verifies staging ownership marker, staging fingerprints, live API original
#     fingerprint, backup archive SHA-256s, and drop-in pre-conditions BEFORE
#     performing any privileged or destructive operation.
#   - Never rewrites administrator drop-ins with `shlex`; appends a delimited
#     override block to verbatim original bytes or creates a minimal managed file.
#   - Persists state transitions and ownership/fingerprint metadata durably
#     (fsynced atomic JSON manifest updates) BEFORE each mutation.
#   - Delegates all failure/signal recovery to `05_rollback.sh` (single audited
#     reconciliation engine).
#   - Explicitly marks final status as DEPLOYED_UNVERIFIED (never claims full
#     verification until external post-deployment checks succeed).
#
# Unavoidable non-atomic windows (documented honestly in DEPLOYMENT_WORKFLOW.md):
#   1. Brief (~ms) gap between `mv API_DIR API_PREV_DIR` and `mv API_STAGE_DIR API_DIR`.
#   2. Window (~1-3s) where new API is live before frontend switch completes.
#   3. For real-dir WWW_ROOT, sub-ms gap between `mv WWW_ROOT WWW_PREV_DIR` and
#      `mv WWW_NEXT_DIR WWW_ROOT` (symlink WWW_ROOT uses atomic `mv -Tf`).
#   4. SIGKILL / OOM / host power loss cannot be caught by shell traps; recovery
#      in those cases is performed by running `05_rollback.sh <DEPLOY_TS>`.
# ==============================================================================

if [ "$#" -ne 1 ]; then
    echo "Usage: $0 <DEPLOY_TS:YYYYMMDD_HHMMSS>" >&2
    exit 1
fi
DEPLOY_TS="$1"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_HELPER="${DEPLOY_HELPER:-${SCRIPT_DIR}/../lib/deploy_helper.py}"
ROLLBACK_SCRIPT="${SCRIPT_DIR}/05_rollback.sh"
PYTHON_BIN="${PYTHON_BIN:-$(command -v python3 || command -v python || true)}"
API_LOCAL_BASE="${API_LOCAL_BASE:-http://127.0.0.1:8000}"

if [ -z "$PYTHON_BIN" ]; then
    echo "ERROR: Python 3 interpreter not found" >&2
    exit 1
fi
if [ ! -f "$DEPLOY_HELPER" ] || [ -L "$DEPLOY_HELPER" ]; then
    echo "ERROR: Valid deploy helper not found: $DEPLOY_HELPER" >&2
    exit 1
fi
if [ ! -f "$ROLLBACK_SCRIPT" ] || [ -L "$ROLLBACK_SCRIPT" ]; then
    echo "ERROR: Rollback script not found: $ROLLBACK_SCRIPT" >&2
    exit 1
fi

"$PYTHON_BIN" "$DEPLOY_HELPER" validate-ts "$DEPLOY_TS" >/dev/null

RECOVERY_ACTIVE=0

load_manifest_vars() {
    local k v helper_pid read_rc helper_rc
    exec 3< <("$PYTHON_BIN" "$DEPLOY_HELPER" manifest-export-nul --deploy-ts "$DEPLOY_TS")
    helper_pid=$!
    read_rc=0
    while IFS= read -r -d '' k && IFS= read -r -d '' v; do
        case "$k" in
            MANIFEST_VERSION|DEPLOY_TS|OPERATION_ID|CREATED_AT_UTC|DEPLOYMENT_STATUS|\
            APP_DIR|API_DIR|API_PREV_DIR|API_STAGE_DIR|API_TAR_BAK|API_TAR_BAK_SHA256|API_ORIG_FINGERPRINT|API_DEPLOYED_FINGERPRINT|\
            WWW_ROOT|WWW_PREV_DIR|WWW_NEXT_DIR|WWW_STAGE_DIR|WWW_TAR_BAK|WWW_TAR_BAK_SHA256|WWW_ORIG_KIND|WWW_ORIG_TARGET|WWW_ORIG_MODE|WWW_ORIG_OWNER|WWW_ORIG_FINGERPRINT|WWW_DEPLOYED_FINGERPRINT|\
            BACKUP_ROOT|SYSTEMD_BAK_DIR|STAGE_ROOT|UNIT_NAME|UNIT_BAK|UNIT_BAK_SHA256|\
            DROPIN_DIR|DROPIN_FILE|DROPIN_BAK|DROPIN_DIR_EXISTED|DROPIN_EXISTED|DROPIN_CREATED_BY_DEPLOY|DROPIN_DIR_CREATED_BY_DEPLOY|\
            DROPIN_ORIG_MODE|DROPIN_ORIG_UID|DROPIN_ORIG_GID|DROPIN_ORIG_SHA256|DROPIN_DEPLOYED_SHA256|\
            STAGED_API_SHA256|STAGED_DIST_SHA256|\
            STATE_SYSTEMD_DROPIN|STATE_SYSTEMD_RELOAD|STATE_API_SWAP|STATE_API_RESTART|STATE_FRONTEND_SWITCH|STATE_NGINX_RELOAD)
                printf -v "$k" '%s' "$v"
                ;;
            *)
                echo "ERROR: Unexpected manifest key from helper: $k" >&2
                read_rc=1
                break
                ;;
        esac
    done <&3
    exec 3<&-
    wait "$helper_pid"
    helper_rc=$?
    if [ "$helper_rc" -ne 0 ] || [ "$read_rc" -ne 0 ]; then
        echo "ERROR: Manifest validation/load failed for DEPLOY_TS=$DEPLOY_TS" >&2
        return 1
    fi
}

manifest_update() {
    "$PYTHON_BIN" "$DEPLOY_HELPER" manifest-update --deploy-ts "$DEPLOY_TS" "$@" >/dev/null
    local arg k v
    for arg in "$@"; do
        if [ "$arg" = "--set" ]; then
            continue
        fi
        k="${arg%%=*}"
        v="${arg#*=}"
        printf -v "$k" '%s' "$v"
    done
}

parse_json_field() {
    local json_input="$1"
    local field_name="$2"
    "$PYTHON_BIN" -c 'import json, sys; d = json.load(sys.stdin); v = d.get(sys.argv[1], ""); print(v if isinstance(v, str) else str(v), end="")' "$field_name" <<< "$json_input"
}

trigger_rollback() {
    local reason="${1:?reason required}"
    if [ "$RECOVERY_ACTIVE" -eq 1 ]; then
        return 0
    fi
    RECOVERY_ACTIVE=1
    trap - INT TERM HUP
    set +e
    echo "=== Triggering controlled rollback via 05_rollback.sh ($reason) ===" >&2
    bash "$ROLLBACK_SCRIPT" "$DEPLOY_TS" --reason "$reason"
    local rb_rc=$?
    if [ "$rb_rc" -ne 0 ]; then
        echo "CRITICAL: Controlled rollback exited with code $rb_rc. Manual inspection required." >&2
        exit 2
    fi
    echo "=== Controlled rollback succeeded; original state restored and verified ===" >&2
    exit 1
}

fail_deploy() {
    local step_id="${1:?step_id required}"
    echo "ERROR: Deployment failed at step '$step_id'" >&2
    trigger_rollback "deploy_failure:${step_id}"
}

on_signal() {
    local sig="${1:?signal required}"
    echo "ERROR: Deployment interrupted by signal $sig" >&2
    trigger_rollback "signal:${sig}"
}

# --- Strict pre-cutover validation (NO mutations yet) ---
load_manifest_vars
"$PYTHON_BIN" "$DEPLOY_HELPER" check-paths --deploy-ts "$DEPLOY_TS" >/dev/null

if [ "$STATE_SYSTEMD_DROPIN" != "NOT_STARTED" ] || [ "$STATE_SYSTEMD_RELOAD" != "NOT_STARTED" ] || \
   [ "$STATE_API_SWAP" != "NOT_STARTED" ] || [ "$STATE_API_RESTART" != "NOT_STARTED" ] || \
   [ "$STATE_FRONTEND_SWITCH" != "NOT_STARTED" ] || [ "$STATE_NGINX_RELOAD" != "NOT_STARTED" ]; then
    echo "ERROR: Deployment $DEPLOY_TS already has non-initial operation states; refusing to re-run." >&2
    exit 1
fi

if [ "$DEPLOYMENT_STATUS" != "VALIDATED" ]; then
    echo "ERROR: Manifest DEPLOYMENT_STATUS is '$DEPLOYMENT_STATUS', expected 'VALIDATED' (run Step 3 first)." >&2
    exit 1
fi

# Verify staging ownership marker and fingerprints against Step 3 digests
"$PYTHON_BIN" "$DEPLOY_HELPER" verify-stage-marker --deploy-ts "$DEPLOY_TS" >/dev/null

if [ ! -d "$API_STAGE_DIR" ] || [ -L "$API_STAGE_DIR" ] || [ ! -d "$WWW_STAGE_DIR" ] || [ -L "$WWW_STAGE_DIR" ]; then
    echo "ERROR: Staged directories missing or unexpectedly symlinks" >&2
    exit 1
fi

CUR_STAGED_API_FP="$("$PYTHON_BIN" "$DEPLOY_HELPER" tree-fingerprint "$API_STAGE_DIR")"
CUR_STAGED_DIST_FP="$("$PYTHON_BIN" "$DEPLOY_HELPER" tree-fingerprint "$WWW_STAGE_DIR")"
if [ "$CUR_STAGED_API_FP" != "$STAGED_API_SHA256" ]; then
    echo "ERROR: Staged API fingerprint changed after Step 3 validation" >&2
    exit 1
fi
if [ "$CUR_STAGED_DIST_FP" != "$STAGED_DIST_SHA256" ]; then
    echo "ERROR: Staged frontend fingerprint changed after Step 3 validation" >&2
    exit 1
fi

# Verify live API still matches Step 1 snapshot (no out-of-band drift)
CUR_LIVE_API_FP="$("$PYTHON_BIN" "$DEPLOY_HELPER" tree-fingerprint "$API_DIR")"
if [ "$CUR_LIVE_API_FP" != "$API_ORIG_FINGERPRINT" ]; then
    echo "ERROR: Live API_DIR changed since Step 1 backup; refusing ambiguous cutover" >&2
    exit 1
fi

# Verify backup archive integrity before mutating anything
ACTUAL_API_TAR_SHA="$("$PYTHON_BIN" "$DEPLOY_HELPER" file-sha256 "$API_TAR_BAK")"
if [ "$ACTUAL_API_TAR_SHA" != "$API_TAR_BAK_SHA256" ]; then
    echo "ERROR: API backup archive SHA-256 mismatch before cutover" >&2
    exit 1
fi
if [ -n "$WWW_TAR_BAK_SHA256" ]; then
    ACTUAL_WWW_TAR_SHA="$("$PYTHON_BIN" "$DEPLOY_HELPER" file-sha256 "$WWW_TAR_BAK")"
    if [ "$ACTUAL_WWW_TAR_SHA" != "$WWW_TAR_BAK_SHA256" ]; then
        echo "ERROR: Frontend backup archive SHA-256 mismatch before cutover" >&2
        exit 1
    fi
fi

# Verify swap destinations do not exist
for dest in "$API_PREV_DIR" "$WWW_PREV_DIR" "$WWW_NEXT_DIR"; do
    if [ -e "$dest" ] || [ -L "$dest" ]; then
        echo "ERROR: Swap destination already exists; refusing overwrite: $dest" >&2
        exit 1
    fi
done

# Verify drop-in pre-condition (detect admin drift between Step 1 and Step 4)
if [ -L "$DROPIN_FILE" ]; then
    echo "ERROR: DROPIN_FILE is unexpectedly a symlink: $DROPIN_FILE" >&2
    exit 1
fi
if [ "$DROPIN_EXISTED" = "0" ]; then
    if [ -e "$DROPIN_FILE" ]; then
        echo "ERROR: DROPIN_FILE was created externally since Step 1; refusing to overwrite administrator file: $DROPIN_FILE" >&2
        exit 1
    fi
else
    if [ ! -f "$DROPIN_FILE" ]; then
        echo "ERROR: Expected pre-existing DROPIN_FILE disappeared since Step 1: $DROPIN_FILE" >&2
        exit 1
    fi
    CUR_DROPIN_SHA="$(sudo "$PYTHON_BIN" "$DEPLOY_HELPER" file-sha256 "$DROPIN_FILE")"
    if [ "$CUR_DROPIN_SHA" != "$DROPIN_ORIG_SHA256" ]; then
        echo "ERROR: DROPIN_FILE changed externally since Step 1; refusing to overwrite administrator edit" >&2
        exit 1
    fi
fi

# Enter active deployment transaction
manifest_update --set "DEPLOYMENT_STATUS=DEPLOYING"

trap 'on_signal INT' INT
trap 'on_signal TERM' TERM
trap 'on_signal HUP' HUP

# ==============================================================================
# 4.1 Systemd drop-in installation (preserving admin directives verbatim)
# ==============================================================================
TMP_DROPIN="${STAGE_ROOT}/99-hpc-worker-mode.conf.staged"
if [ -e "$TMP_DROPIN" ] || [ -L "$TMP_DROPIN" ]; then
    fail_deploy "systemd_dropin_tmp_collision"
fi

DROPIN_PLAN_JSON="$("$PYTHON_BIN" "$DEPLOY_HELPER" systemd-plan-dropin \
    --deploy-ts "$DEPLOY_TS" \
    --out-file "$TMP_DROPIN")" || fail_deploy "systemd_dropin_plan"
PLANNED_DROPIN_SHA="$(parse_json_field "$DROPIN_PLAN_JSON" "deployed_sha256")" || fail_deploy "systemd_dropin_sha_parse"

DROPIN_TARGET_MODE="644"
DROPIN_TARGET_UID="0"
DROPIN_TARGET_GID="0"
NEW_DROPIN_CREATED="1"
NEW_DROPIN_DIR_CREATED="0"

if [ "$DROPIN_EXISTED" = "1" ]; then
    DROPIN_TARGET_MODE="$DROPIN_ORIG_MODE"
    DROPIN_TARGET_UID="$DROPIN_ORIG_UID"
    DROPIN_TARGET_GID="$DROPIN_ORIG_GID"
    NEW_DROPIN_CREATED="0"
fi
if [ "$DROPIN_DIR_EXISTED" = "0" ] && [ ! -d "$DROPIN_DIR" ]; then
    NEW_DROPIN_DIR_CREATED="1"
fi

# Persist ownership + SHA-256 proof BEFORE writing /etc/systemd/system
manifest_update \
    --set "STATE_SYSTEMD_DROPIN=IN_PROGRESS" \
    --set "DROPIN_CREATED_BY_DEPLOY=${NEW_DROPIN_CREATED}" \
    --set "DROPIN_DIR_CREATED_BY_DEPLOY=${NEW_DROPIN_DIR_CREATED}" \
    --set "DROPIN_DEPLOYED_SHA256=${PLANNED_DROPIN_SHA}" || fail_deploy "manifest_systemd_dropin_in_progress"

if [ "$NEW_DROPIN_DIR_CREATED" = "1" ]; then
    sudo mkdir -m 755 -- "$DROPIN_DIR" || fail_deploy "systemd_dropin_mkdir"
fi
sudo install -m "$DROPIN_TARGET_MODE" -o "$DROPIN_TARGET_UID" -g "$DROPIN_TARGET_GID" "$TMP_DROPIN" "$DROPIN_FILE" || fail_deploy "systemd_dropin_install"
sudo systemd-analyze verify "$UNIT_NAME" || fail_deploy "systemd_analyze_verify"
manifest_update --set "STATE_SYSTEMD_DROPIN=COMPLETED" || fail_deploy "manifest_systemd_dropin_completed"

# ==============================================================================
# 4.2 Systemd daemon-reload & fail-closed effective environment check
# ==============================================================================
manifest_update --set "STATE_SYSTEMD_RELOAD=IN_PROGRESS" || fail_deploy "manifest_systemd_reload_in_progress"
sudo systemctl daemon-reload || fail_deploy "systemd_daemon_reload"
manifest_update --set "STATE_SYSTEMD_RELOAD=COMPLETED" || fail_deploy "manifest_systemd_reload_completed"

ENV_STR="$(systemctl show -p Environment --value "$UNIT_NAME")" || fail_deploy "systemd_show_env"
ENV_FILES_STR="$(systemctl show -p EnvironmentFiles --value "$UNIT_NAME")" || fail_deploy "systemd_show_env_files"
UNSET_ENV_STR="$(systemctl show -p UnsetEnvironment --value "$UNIT_NAME")" || fail_deploy "systemd_show_unset_env"
DROPIN_PATHS_STR="$(systemctl show -p DropInPaths --value "$UNIT_NAME")" || fail_deploy "systemd_show_dropin_paths"

"$PYTHON_BIN" "$DEPLOY_HELPER" systemd-verify-effective \
    --unit-name "$UNIT_NAME" \
    --dropin-file "$DROPIN_FILE" \
    --env-str "$ENV_STR" \
    --env-files-str "$ENV_FILES_STR" \
    --unset-env-str "$UNSET_ENV_STR" \
    --dropin-paths-str "$DROPIN_PATHS_STR" || fail_deploy "systemd_effective_env_check"

# ==============================================================================
# 4.3 Reversible API directory swap
# ==============================================================================
manifest_update \
    --set "STATE_API_SWAP=IN_PROGRESS" \
    --set "API_DEPLOYED_FINGERPRINT=${STAGED_API_SHA256}" || fail_deploy "manifest_api_swap_in_progress"

mv -T -- "$API_DIR" "$API_PREV_DIR" || fail_deploy "api_swap_move_old"
mv -T -- "$API_STAGE_DIR" "$API_DIR" || fail_deploy "api_swap_move_new"
manifest_update --set "STATE_API_SWAP=COMPLETED" || fail_deploy "manifest_api_swap_completed"

# ==============================================================================
# 4.4 API service restart + bounded local health & hub-role verification
# ==============================================================================
manifest_update --set "STATE_API_RESTART=IN_PROGRESS" || fail_deploy "manifest_api_restart_in_progress"
sudo systemctl restart "$UNIT_NAME" || fail_deploy "api_service_restart"

API_OK=0
ATTEMPT=1
MAX_ATTEMPTS="${API_HEALTH_MAX_ATTEMPTS:-10}"
SLEEP_SECS="${API_HEALTH_SLEEP_SECS:-1}"
while [ "$ATTEMPT" -le "$MAX_ATTEMPTS" ]; do
    if HEALTH_BODY="$(curl -fsS --max-time 3 "${API_LOCAL_BASE}/api/health" 2>/dev/null)"; then
        if "$PYTHON_BIN" -c 'import json, sys; d = json.load(sys.stdin); sys.exit(0 if d.get("status") == "healthy" else 1)' <<< "$HEALTH_BODY"; then
            API_OK=1
            break
        fi
    fi
    sleep "$SLEEP_SECS"
    ATTEMPT=$((ATTEMPT + 1))
done
if [ "$API_OK" -ne 1 ]; then
    fail_deploy "api_health_check"
fi

# Confirm runtime /api/system reflects api_hub role (validates HPC_WORKER_MODE in live process)
SYS_BODY="$(curl -fsS --max-time 5 "${API_LOCAL_BASE}/api/system" 2>/dev/null)" || fail_deploy "api_local_system_fetch"
"$PYTHON_BIN" -c '
import json, sys
d = json.load(sys.stdin)
hub = d.get("api_hub") or {}
hpc = d.get("hpc") or {}
role = hub.get("role")
exec_src = hpc.get("execution_source")
if role != "api_hub":
    print(f"ERROR: Unexpected api_hub.role={role!r}", file=sys.stderr)
    sys.exit(1)
if exec_src not in ("api_hub_only", "remote_worker"):
    print(f"ERROR: Unexpected execution_source={exec_src!r} (HPC_WORKER_MODE not active?)", file=sys.stderr)
    sys.exit(1)
' <<< "$SYS_BODY" || fail_deploy "api_local_system_verify"

manifest_update --set "STATE_API_RESTART=COMPLETED" || fail_deploy "manifest_api_restart_completed"

# ==============================================================================
# 4.5 Frontend switch (preserving original kind: symlink / dir / missing)
# ==============================================================================
sudo cp -a -- "$WWW_STAGE_DIR" "$WWW_NEXT_DIR" || fail_deploy "frontend_stage_copy"
if [ "$WWW_ORIG_KIND" = "dir" ]; then
    sudo chown -R -- "$WWW_ORIG_OWNER" "$WWW_NEXT_DIR" || fail_deploy "frontend_stage_chown"
    sudo chmod -- "$WWW_ORIG_MODE" "$WWW_NEXT_DIR" || fail_deploy "frontend_stage_chmod"
fi

manifest_update \
    --set "STATE_FRONTEND_SWITCH=IN_PROGRESS" \
    --set "WWW_DEPLOYED_FINGERPRINT=${STAGED_DIST_SHA256}" || fail_deploy "manifest_frontend_in_progress"

case "$WWW_ORIG_KIND" in
    symlink)
        SYM_TMP="${WWW_ROOT}.tmp_${DEPLOY_TS}"
        if [ -e "$SYM_TMP" ] || [ -L "$SYM_TMP" ]; then
            fail_deploy "frontend_symlink_tmp_collision"
        fi
        sudo ln -s -- "$WWW_NEXT_DIR" "$SYM_TMP" || fail_deploy "frontend_symlink_stage"
        sudo mv -Tf -- "$SYM_TMP" "$WWW_ROOT" || fail_deploy "frontend_symlink_replace"
        ;;
    dir)
        sudo mv -T -- "$WWW_ROOT" "$WWW_PREV_DIR" || fail_deploy "frontend_move_old"
        sudo mv -T -- "$WWW_NEXT_DIR" "$WWW_ROOT" || fail_deploy "frontend_move_new"
        ;;
    missing)
        sudo mv -T -- "$WWW_NEXT_DIR" "$WWW_ROOT" || fail_deploy "frontend_move_initial"
        ;;
    *)
        fail_deploy "frontend_unknown_kind"
        ;;
esac
manifest_update --set "STATE_FRONTEND_SWITCH=COMPLETED" || fail_deploy "manifest_frontend_completed"

# ==============================================================================
# 4.6 Nginx configuration test & reload
# ==============================================================================
sudo nginx -t || fail_deploy "nginx_config_test"
manifest_update --set "STATE_NGINX_RELOAD=IN_PROGRESS" || fail_deploy "manifest_nginx_in_progress"
sudo systemctl reload nginx || fail_deploy "nginx_reload"
manifest_update \
    --set "STATE_NGINX_RELOAD=COMPLETED" \
    --set "DEPLOYMENT_STATUS=DEPLOYED_UNVERIFIED" || fail_deploy "manifest_nginx_completed"

trap - INT TERM HUP
echo "Deployment $DEPLOY_TS cutover completed (status=DEPLOYED_UNVERIFIED; external verification required)."
