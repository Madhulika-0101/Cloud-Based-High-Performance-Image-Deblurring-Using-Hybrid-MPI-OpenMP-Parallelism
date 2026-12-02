#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Phase 7.3.1 — Step 5: Hardened, Idempotent, Ambiguity-Safe Rollback
#
# Security & safety guarantees:
#   - Validates manifest via deploy_helper.py (zero `source`, zero `eval`).
#   - Verifies backup SHA-256 integrity and runs pre-extraction archive audit
#     before any fallback tar extraction.
#   - NEVER deletes or overwrites a systemd drop-in merely because it exists:
#       * If STATE_SYSTEMD_DROPIN=NOT_STARTED and DROPIN_CREATED_BY_DEPLOY=0,
#         refuses to touch DROPIN_FILE or DROPIN_DIR.
#       * If DROPIN_EXISTED=0, removes DROPIN_FILE ONLY when
#         DROPIN_CREATED_BY_DEPLOY=1 AND current file SHA-256 == DROPIN_DEPLOYED_SHA256.
#       * If DROPIN_EXISTED=1, restores DROPIN_BAK ONLY when current file is
#         missing, matches DROPIN_ORIG_SHA256, or matches DROPIN_DEPLOYED_SHA256.
#       * Any externally modified or symlinked drop-in triggers AMBIGUOUS STATE
#         and stops without destructive action.
#   - Verifies API and frontend tree fingerprints before parking/swapping so
#     unrelated or externally modified directories are NEVER clobbered.
#   - Idempotent across repeated rollback attempts.
#   - Independently verifies the final restored filesystem state before marking
#     DEPLOYMENT_STATUS=ROLLED_BACK.
#
# Exit codes:
#   0 — Rollback completed and final state independently verified.
#   1 — Pre-flight/argument/manifest validation error (nothing mutated).
#   2 — Rollback encountered errors or ambiguous filesystem state (manual review required).
# ==============================================================================

if [ "$#" -lt 1 ] || [ "$#" -gt 3 ]; then
    echo "Usage: $0 <DEPLOY_TS:YYYYMMDD_HHMMSS> [--reason <reason>]" >&2
    exit 1
fi

DEPLOY_TS="$1"
REASON="manual_rollback"
if [ "$#" -eq 2 ]; then
    echo "ERROR: --reason requires a value" >&2
    exit 1
elif [ "$#" -eq 3 ]; then
    if [ "$2" != "--reason" ] || [ -z "$3" ]; then
        echo "ERROR: Unknown option or empty reason: $2" >&2
        exit 1
    fi
    REASON="$3"
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_HELPER="${DEPLOY_HELPER:-${SCRIPT_DIR}/../lib/deploy_helper.py}"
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

"$PYTHON_BIN" "$DEPLOY_HELPER" validate-ts "$DEPLOY_TS" >/dev/null

RECOVERY_ERRORS=0
AMBIGUOUS_ERRORS=0
FRONTEND_CHANGED=0
API_CHANGED=0
SYSTEMD_CHANGED=0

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

record_recovery_error() {
    local step_id="${1:?step_id required}"
    local msg="${2:-}"
    RECOVERY_ERRORS=$((RECOVERY_ERRORS + 1))
    echo "ROLLBACK ERROR at step '${step_id}': ${msg}" >&2
}

record_ambiguous() {
    local step_id="${1:?step_id required}"
    local msg="${2:-}"
    AMBIGUOUS_ERRORS=$((AMBIGUOUS_ERRORS + 1))
    echo "AMBIGUOUS STATE at step '${step_id}' (refusing destructive action): ${msg}" >&2
}

unique_park_path() {
    local base="$1"
    if [ ! -e "$base" ] && [ ! -L "$base" ]; then
        printf '%s\n' "$base"
        return 0
    fi
    local i=1
    while [ "$i" -le 1000 ]; do
        local cand="${base}_${i}"
        if [ ! -e "$cand" ] && [ ! -L "$cand" ]; then
            printf '%s\n' "$cand"
            return 0
        fi
        i=$((i + 1))
    done
    return 1
}

run_priv_helper() {
    if [ "${DEPLOY_ALLOW_TEST_ROOT:-0}" = "1" ] && [ -n "${DEPLOY_TEST_ROOT:-}" ]; then
        sudo env DEPLOY_ALLOW_TEST_ROOT=1 "DEPLOY_TEST_ROOT=${DEPLOY_TEST_ROOT}" "$PYTHON_BIN" "$DEPLOY_HELPER" "$@"
    else
        sudo "$PYTHON_BIN" "$DEPLOY_HELPER" "$@"
    fi
}

reconcile_frontend() {
    FRONTEND_CHANGED=0
    local park_dest cur_fp prev_fp tmp_extract extracted

    if [ "$STATE_FRONTEND_SWITCH" = "NOT_STARTED" ]; then
        echo "Frontend rollback skipped (STATE_FRONTEND_SWITCH=NOT_STARTED)"
        return 0
    fi

    case "$WWW_ORIG_KIND" in
        symlink)
            if [ -L "$WWW_ROOT" ] && [ "$(readlink "$WWW_ROOT")" = "$WWW_ORIG_TARGET" ]; then
                if [ "$STATE_FRONTEND_SWITCH" != "RESTORED" ]; then
                    manifest_update --set "STATE_FRONTEND_SWITCH=RESTORED" || record_recovery_error "frontend_state_symlink_ok" "manifest update failed"
                fi
                return 0
            fi
            if [ "$STATE_FRONTEND_SWITCH" = "RESTORED" ]; then
                record_ambiguous "frontend_symlink_drift" "State is RESTORED but WWW_ROOT no longer points to WWW_ORIG_TARGET"
                return 1
            fi
            if [ -L "$WWW_ROOT" ]; then
                local cur_target
                cur_target="$(readlink "$WWW_ROOT")"
                if [ "$cur_target" != "$WWW_NEXT_DIR" ]; then
                    record_ambiguous "frontend_symlink_unexpected_target" "WWW_ROOT points to '$cur_target', neither original nor WWW_NEXT_DIR"
                    return 1
                fi
            elif [ -e "$WWW_ROOT" ]; then
                record_ambiguous "frontend_symlink_replaced_by_non_symlink" "WWW_ROOT exists as non-symlink; refusing to move"
                return 1
            fi
            local sym_tmp="${WWW_ROOT}.restore_tmp_${DEPLOY_TS}_$$"
            if [ -e "$sym_tmp" ] || [ -L "$sym_tmp" ]; then
                record_recovery_error "frontend_sym_tmp_collision" "Temp restore symlink path exists: $sym_tmp"
                return 1
            fi
            sudo ln -s -- "$WWW_ORIG_TARGET" "$sym_tmp" || { record_recovery_error "frontend_ln_restore" "ln failed"; return 1; }
            sudo mv -Tf -- "$sym_tmp" "$WWW_ROOT" || { sudo rm -f -- "$sym_tmp" || true; record_recovery_error "frontend_mv_symlink_restore" "mv failed"; return 1; }
            FRONTEND_CHANGED=1
            manifest_update --set "STATE_FRONTEND_SWITCH=RESTORED" || record_recovery_error "frontend_state_symlink_restored" "manifest update failed"
            ;;

        dir)
            if [ -L "$WWW_ROOT" ] || [ -L "$WWW_PREV_DIR" ]; then
                record_ambiguous "frontend_unexpected_symlink" "WWW_ROOT or WWW_PREV_DIR is unexpectedly a symlink"
                return 1
            fi

            if [ -d "$WWW_PREV_DIR" ]; then
                prev_fp="$(run_priv_helper tree-fingerprint "$WWW_PREV_DIR" 2>/dev/null || echo "")"
                if [ "$prev_fp" != "$WWW_ORIG_FINGERPRINT" ]; then
                    record_ambiguous "frontend_prev_fingerprint_mismatch" "WWW_PREV_DIR does not match WWW_ORIG_FINGERPRINT"
                    return 1
                fi
                if [ -d "$WWW_ROOT" ]; then
                    cur_fp="$(run_priv_helper tree-fingerprint "$WWW_ROOT" 2>/dev/null || echo "")"
                    if [ "$cur_fp" != "$WWW_DEPLOYED_FINGERPRINT" ] && [ "$cur_fp" != "$WWW_ORIG_FINGERPRINT" ]; then
                        record_ambiguous "frontend_live_modified_externally" "WWW_ROOT matches neither deployed nor original fingerprint"
                        return 1
                    fi
                    park_dest="$(unique_park_path "${WWW_ROOT}.rolledback_${DEPLOY_TS}")" || { record_recovery_error "frontend_park_path_dir" "no park path"; return 1; }
                    sudo mv -T -- "$WWW_ROOT" "$park_dest" || { record_recovery_error "frontend_park_new_dir" "mv failed"; return 1; }
                elif [ -e "$WWW_ROOT" ]; then
                    record_ambiguous "frontend_root_non_dir" "WWW_ROOT exists as non-directory"
                    return 1
                fi
                sudo mv -T -- "$WWW_PREV_DIR" "$WWW_ROOT" || { record_recovery_error "frontend_restore_prev_dir" "mv failed"; return 1; }
                FRONTEND_CHANGED=1
                manifest_update --set "STATE_FRONTEND_SWITCH=RESTORED" || record_recovery_error "frontend_state_dir_restored" "manifest update failed"
                return 0
            fi

            # WWW_PREV_DIR absent: check live WWW_ROOT fingerprint
            if [ -d "$WWW_ROOT" ]; then
                cur_fp="$(run_priv_helper tree-fingerprint "$WWW_ROOT" 2>/dev/null || echo "")"
                if [ "$cur_fp" = "$WWW_ORIG_FINGERPRINT" ]; then
                    if [ "$STATE_FRONTEND_SWITCH" != "RESTORED" ]; then
                        manifest_update --set "STATE_FRONTEND_SWITCH=RESTORED" || record_recovery_error "frontend_state_already_orig" "manifest update failed"
                    fi
                    return 0
                fi
                if [ "$STATE_FRONTEND_SWITCH" = "RESTORED" ]; then
                    record_ambiguous "frontend_restored_drift" "State is RESTORED but WWW_ROOT does not match WWW_ORIG_FINGERPRINT"
                    return 1
                fi
                if [ -n "$WWW_DEPLOYED_FINGERPRINT" ] && [ "$cur_fp" != "$WWW_DEPLOYED_FINGERPRINT" ]; then
                    record_ambiguous "frontend_unrelated_content" "WWW_ROOT matches neither original nor deployed fingerprint; refusing tar overwrite"
                    return 1
                fi
            elif [ -e "$WWW_ROOT" ]; then
                record_ambiguous "frontend_root_non_dir_fallback" "WWW_ROOT exists as non-directory"
                return 1
            elif [ "$STATE_FRONTEND_SWITCH" = "RESTORED" ]; then
                record_ambiguous "frontend_restored_missing" "State is RESTORED but WWW_ROOT is missing"
                return 1
            fi

            # Safe validated fallback extraction from WWW_TAR_BAK
            if [ ! -f "$WWW_TAR_BAK" ] || [ -L "$WWW_TAR_BAK" ]; then
                record_recovery_error "frontend_missing_backup" "WWW_TAR_BAK missing or symlink"
                return 1
            fi
            tmp_extract="${WWW_ROOT}.tar_restore_${DEPLOY_TS}_$$"
            if [ -e "$tmp_extract" ] || [ -L "$tmp_extract" ]; then
                record_recovery_error "frontend_tar_tmp_exists" "Temp restore dir already exists: $tmp_extract"
                return 1
            fi
            sudo mkdir -m 700 -- "$tmp_extract" || { record_recovery_error "frontend_tar_mkdir" "mkdir failed"; return 1; }
            if ! run_priv_helper safe-extract \
                --archive "$WWW_TAR_BAK" \
                --dest-parent "$tmp_extract" \
                --expected-root "$(basename "$WWW_ROOT")" \
                --expected-sha256 "$WWW_TAR_BAK_SHA256" \
                --allowed-root "$(dirname "$WWW_ROOT")" >/dev/null; then
                sudo rm -rf -- "$tmp_extract" || true
                record_recovery_error "frontend_tar_safe_extract" "Safe extraction/SHA-256 verification failed"
                return 1
            fi
            extracted="${tmp_extract}/$(basename "$WWW_ROOT")"
            local ext_fp
            ext_fp="$(run_priv_helper tree-fingerprint "$extracted" 2>/dev/null || echo "")"
            if [ "$ext_fp" != "$WWW_ORIG_FINGERPRINT" ]; then
                sudo rm -rf -- "$tmp_extract" || true
                record_recovery_error "frontend_tar_fp_mismatch" "Extracted frontend backup does not match WWW_ORIG_FINGERPRINT"
                return 1
            fi
            sudo chown -R -- "$WWW_ORIG_OWNER" "$extracted" || { sudo rm -rf -- "$tmp_extract" || true; record_recovery_error "frontend_tar_chown" "chown failed"; return 1; }
            sudo chmod -- "$WWW_ORIG_MODE" "$extracted" || { sudo rm -rf -- "$tmp_extract" || true; record_recovery_error "frontend_tar_chmod" "chmod failed"; return 1; }
            if [ -d "$WWW_ROOT" ]; then
                park_dest="$(unique_park_path "${WWW_ROOT}.rolledback_${DEPLOY_TS}")" || { sudo rm -rf -- "$tmp_extract" || true; record_recovery_error "frontend_tar_park_path" "no park path"; return 1; }
                sudo mv -T -- "$WWW_ROOT" "$park_dest" || { sudo rm -rf -- "$tmp_extract" || true; record_recovery_error "frontend_tar_park_old" "mv park failed"; return 1; }
            fi
            sudo mv -T -- "$extracted" "$WWW_ROOT" || { record_recovery_error "frontend_tar_swap" "mv restore failed"; return 1; }
            sudo rmdir -- "$tmp_extract" 2>/dev/null || true
            FRONTEND_CHANGED=1
            manifest_update --set "STATE_FRONTEND_SWITCH=RESTORED" || record_recovery_error "frontend_state_tar_restored" "manifest update failed"
            ;;

        missing)
            if [ ! -e "$WWW_ROOT" ] && [ ! -L "$WWW_ROOT" ]; then
                if [ "$STATE_FRONTEND_SWITCH" != "RESTORED" ]; then
                    manifest_update --set "STATE_FRONTEND_SWITCH=RESTORED" || record_recovery_error "frontend_state_missing_ok" "manifest update failed"
                fi
                return 0
            fi
            if [ -d "$WWW_ROOT" ] && [ ! -L "$WWW_ROOT" ]; then
                cur_fp="$(run_priv_helper tree-fingerprint "$WWW_ROOT" 2>/dev/null || echo "")"
                if [ -z "$WWW_DEPLOYED_FINGERPRINT" ] || [ "$cur_fp" != "$WWW_DEPLOYED_FINGERPRINT" ]; then
                    record_ambiguous "frontend_missing_unrelated_dir" "WWW_ROOT contains non-deployed content; refusing to park/remove"
                    return 1
                fi
                park_dest="$(unique_park_path "${WWW_ROOT}.rolledback_${DEPLOY_TS}")" || { record_recovery_error "frontend_park_path_missing" "no park path"; return 1; }
                sudo mv -T -- "$WWW_ROOT" "$park_dest" || { record_recovery_error "frontend_park_missing_orig" "mv failed"; return 1; }
                FRONTEND_CHANGED=1
                manifest_update --set "STATE_FRONTEND_SWITCH=RESTORED" || record_recovery_error "frontend_state_missing_restored" "manifest update failed"
            else
                record_ambiguous "frontend_missing_unexpected_type" "WWW_ROOT exists as symlink or non-directory"
                return 1
            fi
            ;;

        *)
            record_recovery_error "frontend_unknown_orig_kind" "Unknown WWW_ORIG_KIND=$WWW_ORIG_KIND"
            return 1
            ;;
    esac
}

reconcile_nginx() {
    if [ "$FRONTEND_CHANGED" -eq 1 ] || [ "$STATE_NGINX_RELOAD" = "IN_PROGRESS" ] || [ "$STATE_NGINX_RELOAD" = "COMPLETED" ]; then
        if ! sudo nginx -t; then
            record_recovery_error "nginx_config_test_restore" "nginx -t failed"
            return 1
        fi
        if ! sudo systemctl reload nginx; then
            record_recovery_error "nginx_reload_restore" "systemctl reload nginx failed"
            return 1
        fi
        manifest_update --set "STATE_NGINX_RELOAD=RESTORED" || record_recovery_error "nginx_state_restored" "manifest update failed"
    else
        echo "Nginx reload skipped during rollback (frontend unchanged and STATE_NGINX_RELOAD=${STATE_NGINX_RELOAD})"
    fi
}

reconcile_api_swap() {
    API_CHANGED=0
    local park_dest cur_fp prev_fp tmp_extract extracted

    if [ "$STATE_API_SWAP" = "NOT_STARTED" ]; then
        echo "API swap rollback skipped (STATE_API_SWAP=NOT_STARTED)"
        return 0
    fi

    if [ -L "$API_DIR" ] || [ -L "$API_PREV_DIR" ]; then
        record_ambiguous "api_unexpected_symlink" "API_DIR or API_PREV_DIR is unexpectedly a symlink"
        return 1
    fi

    if [ -d "$API_PREV_DIR" ]; then
        prev_fp="$("$PYTHON_BIN" "$DEPLOY_HELPER" tree-fingerprint "$API_PREV_DIR" 2>/dev/null || echo "")"
        if [ "$prev_fp" != "$API_ORIG_FINGERPRINT" ]; then
            record_ambiguous "api_prev_fingerprint_mismatch" "API_PREV_DIR does not match API_ORIG_FINGERPRINT"
            return 1
        fi
        if [ -d "$API_DIR" ]; then
            cur_fp="$("$PYTHON_BIN" "$DEPLOY_HELPER" tree-fingerprint "$API_DIR" 2>/dev/null || echo "")"
            if [ "$cur_fp" != "$API_DEPLOYED_FINGERPRINT" ] && [ "$cur_fp" != "$API_ORIG_FINGERPRINT" ]; then
                record_ambiguous "api_live_modified_externally" "API_DIR matches neither deployed nor original fingerprint"
                return 1
            fi
            park_dest="$(unique_park_path "${API_DIR}.rolledback_${DEPLOY_TS}")" || { record_recovery_error "api_park_path" "no park path"; return 1; }
            mv -T -- "$API_DIR" "$park_dest" || { record_recovery_error "api_park_new_dir" "mv failed"; return 1; }
        elif [ -e "$API_DIR" ]; then
            record_ambiguous "api_dir_non_dir" "API_DIR exists as non-directory"
            return 1
        fi
        mv -T -- "$API_PREV_DIR" "$API_DIR" || { record_recovery_error "api_restore_prev_dir" "mv failed"; return 1; }
        API_CHANGED=1
        manifest_update --set "STATE_API_SWAP=RESTORED" || record_recovery_error "api_state_restored" "manifest update failed"
        return 0
    fi

    if [ -d "$API_DIR" ]; then
        cur_fp="$("$PYTHON_BIN" "$DEPLOY_HELPER" tree-fingerprint "$API_DIR" 2>/dev/null || echo "")"
        if [ "$cur_fp" = "$API_ORIG_FINGERPRINT" ]; then
            if [ "$STATE_API_SWAP" != "RESTORED" ]; then
                manifest_update --set "STATE_API_SWAP=RESTORED" || record_recovery_error "api_state_already_orig" "manifest update failed"
            fi
            return 0
        fi
        if [ "$STATE_API_SWAP" = "RESTORED" ]; then
            record_ambiguous "api_restored_drift" "State is RESTORED but API_DIR does not match API_ORIG_FINGERPRINT"
            return 1
        fi
        if [ -n "$API_DEPLOYED_FINGERPRINT" ] && [ "$cur_fp" != "$API_DEPLOYED_FINGERPRINT" ]; then
            record_ambiguous "api_unrelated_content" "API_DIR matches neither original nor deployed fingerprint; refusing tar overwrite"
            return 1
        fi
    elif [ -e "$API_DIR" ]; then
        record_ambiguous "api_dir_non_dir_fallback" "API_DIR exists as non-directory"
        return 1
    elif [ "$STATE_API_SWAP" = "RESTORED" ]; then
        record_ambiguous "api_restored_missing" "State is RESTORED but API_DIR is missing"
        return 1
    fi

    # Safe validated fallback extraction from API_TAR_BAK
    if [ ! -f "$API_TAR_BAK" ] || [ -L "$API_TAR_BAK" ]; then
        record_recovery_error "api_missing_backup" "API_TAR_BAK missing or symlink"
        return 1
    fi
    tmp_extract="${API_DIR}.tar_restore_${DEPLOY_TS}_$$"
    if [ -e "$tmp_extract" ] || [ -L "$tmp_extract" ]; then
        record_recovery_error "api_tar_tmp_exists" "Temp restore dir already exists: $tmp_extract"
        return 1
    fi
    mkdir -m 700 -- "$tmp_extract" || { record_recovery_error "api_tar_mkdir" "mkdir failed"; return 1; }
    if ! "$PYTHON_BIN" "$DEPLOY_HELPER" safe-extract \
        --archive "$API_TAR_BAK" \
        --dest-parent "$tmp_extract" \
        --expected-root "$(basename "$API_DIR")" \
        --expected-sha256 "$API_TAR_BAK_SHA256" \
        --allowed-root "$(dirname "$API_DIR")" >/dev/null; then
        rm -rf -- "$tmp_extract" || true
        record_recovery_error "api_tar_safe_extract" "Safe extraction/SHA-256 verification failed"
        return 1
    fi
    extracted="${tmp_extract}/$(basename "$API_DIR")"
    local ext_fp
    ext_fp="$("$PYTHON_BIN" "$DEPLOY_HELPER" tree-fingerprint "$extracted" 2>/dev/null || echo "")"
    if [ "$ext_fp" != "$API_ORIG_FINGERPRINT" ]; then
        rm -rf -- "$tmp_extract" || true
        record_recovery_error "api_tar_fp_mismatch" "Extracted API backup does not match API_ORIG_FINGERPRINT"
        return 1
    fi
    if [ -d "$API_DIR" ]; then
        park_dest="$(unique_park_path "${API_DIR}.rolledback_${DEPLOY_TS}")" || { rm -rf -- "$tmp_extract" || true; record_recovery_error "api_tar_park_path" "no park path"; return 1; }
        mv -T -- "$API_DIR" "$park_dest" || { rm -rf -- "$tmp_extract" || true; record_recovery_error "api_tar_park_old" "mv park failed"; return 1; }
    fi
    mv -T -- "$extracted" "$API_DIR" || { record_recovery_error "api_tar_swap" "mv restore failed"; return 1; }
    rmdir -- "$tmp_extract" 2>/dev/null || true
    API_CHANGED=1
    manifest_update --set "STATE_API_SWAP=RESTORED" || record_recovery_error "api_state_tar_restored" "manifest update failed"
}

reconcile_systemd_dropin() {
    SYSTEMD_CHANGED=0
    local cur_sha bak_sha

    # CRITICAL SAFETY INVARIANT (Section 5.8):
    # Never delete or overwrite DROPIN_FILE if deployment never touched it!
    if [ "$STATE_SYSTEMD_DROPIN" = "NOT_STARTED" ] && [ "$DROPIN_CREATED_BY_DEPLOY" = "0" ]; then
        echo "Systemd drop-in rollback skipped (STATE_SYSTEMD_DROPIN=NOT_STARTED, not owned by deploy)"
        return 0
    fi

    if [ -L "$DROPIN_FILE" ] || [ -L "$DROPIN_DIR" ]; then
        record_ambiguous "systemd_dropin_symlink" "DROPIN_FILE or DROPIN_DIR is unexpectedly a symlink"
        return 1
    fi

    if [ "$DROPIN_EXISTED" = "1" ]; then
        if [ ! -f "$DROPIN_BAK" ] || [ -L "$DROPIN_BAK" ]; then
            record_recovery_error "systemd_missing_dropin_backup" "DROPIN_BAK missing or symlink"
            return 1
        fi
        bak_sha="$("$PYTHON_BIN" "$DEPLOY_HELPER" file-sha256 "$DROPIN_BAK" 2>/dev/null || echo "")"
        if [ "$bak_sha" != "$DROPIN_ORIG_SHA256" ]; then
            record_recovery_error "systemd_dropin_bak_sha_mismatch" "DROPIN_BAK SHA-256 does not match manifest"
            return 1
        fi

        local need_restore=0
        if [ ! -e "$DROPIN_FILE" ]; then
            need_restore=1
        elif [ ! -f "$DROPIN_FILE" ]; then
            record_ambiguous "systemd_dropin_non_regular" "DROPIN_FILE exists as non-regular file"
            return 1
        else
            cur_sha="$(sudo "$PYTHON_BIN" "$DEPLOY_HELPER" file-sha256 "$DROPIN_FILE" 2>/dev/null || echo "")"
            if [ "$cur_sha" = "$DROPIN_ORIG_SHA256" ]; then
                if [ "$(sudo stat -c '%a:%u:%g' "$DROPIN_FILE")" != "${DROPIN_ORIG_MODE}:${DROPIN_ORIG_UID}:${DROPIN_ORIG_GID}" ]; then
                    need_restore=1
                fi
            elif [ -n "$DROPIN_DEPLOYED_SHA256" ] && [ "$cur_sha" = "$DROPIN_DEPLOYED_SHA256" ]; then
                need_restore=1
            else
                record_ambiguous "systemd_dropin_externally_modified" "DROPIN_FILE matches neither original nor deployed SHA-256; refusing to overwrite admin changes"
                return 1
            fi
        fi

        if [ "$need_restore" -eq 1 ]; then
            sudo mkdir -p -- "$DROPIN_DIR" || { record_recovery_error "systemd_mkdir_restore" "mkdir failed"; return 1; }
            sudo install -m "$DROPIN_ORIG_MODE" -o "$DROPIN_ORIG_UID" -g "$DROPIN_ORIG_GID" "$DROPIN_BAK" "$DROPIN_FILE" || { record_recovery_error "systemd_install_restore" "install failed"; return 1; }
            SYSTEMD_CHANGED=1
        fi
        if [ "$STATE_SYSTEMD_DROPIN" != "RESTORED" ]; then
            manifest_update --set "STATE_SYSTEMD_DROPIN=RESTORED" || record_recovery_error "systemd_state_restored_existing" "manifest update failed"
        fi
    else
        # DROPIN_EXISTED=0: remove ONLY if proven created by this deployment AND hash matches!
        if [ ! -e "$DROPIN_FILE" ]; then
            if [ "$DROPIN_DIR_CREATED_BY_DEPLOY" = "1" ] && [ "$DROPIN_DIR_EXISTED" = "0" ] && [ -d "$DROPIN_DIR" ]; then
                sudo rmdir -- "$DROPIN_DIR" 2>/dev/null || true
            fi
            if [ "$STATE_SYSTEMD_DROPIN" != "RESTORED" ]; then
                manifest_update --set "STATE_SYSTEMD_DROPIN=RESTORED" || record_recovery_error "systemd_state_already_absent" "manifest update failed"
            fi
            return 0
        fi

        if [ "$DROPIN_CREATED_BY_DEPLOY" != "1" ] || [ -z "$DROPIN_DEPLOYED_SHA256" ]; then
            record_ambiguous "systemd_dropin_not_owned" "DROPIN_FILE exists but manifest does not prove deployment ownership; refusing to delete"
            return 1
        fi
        if [ ! -f "$DROPIN_FILE" ]; then
            record_ambiguous "systemd_dropin_non_regular_remove" "DROPIN_FILE is not a regular file"
            return 1
        fi

        cur_sha="$(sudo "$PYTHON_BIN" "$DEPLOY_HELPER" file-sha256 "$DROPIN_FILE" 2>/dev/null || echo "")"
        if [ "$cur_sha" != "$DROPIN_DEPLOYED_SHA256" ]; then
            record_ambiguous "systemd_dropin_admin_modified" "DROPIN_FILE SHA-256 differs from DROPIN_DEPLOYED_SHA256 (administrator modified or replaced it); refusing deletion"
            return 1
        fi

        sudo rm -f -- "$DROPIN_FILE" || { record_recovery_error "systemd_rm_dropin" "rm failed"; return 1; }
        SYSTEMD_CHANGED=1
        if [ "$DROPIN_DIR_CREATED_BY_DEPLOY" = "1" ] && [ "$DROPIN_DIR_EXISTED" = "0" ] && [ -d "$DROPIN_DIR" ]; then
            sudo rmdir -- "$DROPIN_DIR" 2>/dev/null || true
        fi
        manifest_update --set "STATE_SYSTEMD_DROPIN=RESTORED" || record_recovery_error "systemd_state_restored_removed" "manifest update failed"
    fi
}

reconcile_systemd_reload() {
    if [ "$SYSTEMD_CHANGED" -eq 1 ] || [ "$STATE_SYSTEMD_RELOAD" = "IN_PROGRESS" ] || [ "$STATE_SYSTEMD_RELOAD" = "COMPLETED" ]; then
        sudo systemctl daemon-reload || { record_recovery_error "systemd_daemon_reload_restore" "daemon-reload failed"; return 1; }
        manifest_update --set "STATE_SYSTEMD_RELOAD=RESTORED" || record_recovery_error "systemd_reload_state_restored" "manifest update failed"
    fi
}

reconcile_api_restart() {
    if [ "$API_CHANGED" -eq 1 ] || [ "$SYSTEMD_CHANGED" -eq 1 ] || [ "$STATE_API_RESTART" = "IN_PROGRESS" ] || [ "$STATE_API_RESTART" = "COMPLETED" ]; then
        sudo systemctl restart "$UNIT_NAME" || { record_recovery_error "api_restart_restore" "systemctl restart failed"; return 1; }
        local ok=0 attempt=1
        local max_attempts="${API_HEALTH_MAX_ATTEMPTS:-10}"
        local sleep_secs="${API_HEALTH_SLEEP_SECS:-1}"
        while [ "$attempt" -le "$max_attempts" ]; do
            if curl -fsS --max-time 3 "${API_LOCAL_BASE}/api/health" >/dev/null 2>&1; then
                ok=1
                break
            fi
            sleep "$sleep_secs"
            attempt=$((attempt + 1))
        done
        if [ "$ok" -ne 1 ]; then
            record_recovery_error "api_health_restore" "Local /api/health failed after restart"
            return 1
        fi
        manifest_update --set "STATE_API_RESTART=RESTORED" || record_recovery_error "api_restart_state_restored" "manifest update failed"
    fi
}

verify_final_restored_state() {
    # Independent post-rollback filesystem verification
    local verify_fail=0

    if [ ! -d "$API_DIR" ] || [ -L "$API_DIR" ]; then
        echo "VERIFY ERROR: API_DIR missing or symlink after rollback: $API_DIR" >&2
        verify_fail=1
    else
        local fp
        fp="$("$PYTHON_BIN" "$DEPLOY_HELPER" tree-fingerprint "$API_DIR" 2>/dev/null || echo "")"
        if [ "$fp" != "$API_ORIG_FINGERPRINT" ]; then
            echo "VERIFY ERROR: API_DIR fingerprint does not match API_ORIG_FINGERPRINT" >&2
            verify_fail=1
        fi
    fi

    case "$WWW_ORIG_KIND" in
        symlink)
            if [ ! -L "$WWW_ROOT" ] || [ "$(readlink "$WWW_ROOT")" != "$WWW_ORIG_TARGET" ]; then
                echo "VERIFY ERROR: WWW_ROOT symlink does not match WWW_ORIG_TARGET" >&2
                verify_fail=1
            fi
            ;;
        dir)
            if [ ! -d "$WWW_ROOT" ] || [ -L "$WWW_ROOT" ]; then
                echo "VERIFY ERROR: WWW_ROOT dir missing or symlink after rollback" >&2
                verify_fail=1
            else
                local wfp
                wfp="$(run_priv_helper tree-fingerprint "$WWW_ROOT" 2>/dev/null || echo "")"
                if [ "$wfp" != "$WWW_ORIG_FINGERPRINT" ]; then
                    echo "VERIFY ERROR: WWW_ROOT fingerprint does not match WWW_ORIG_FINGERPRINT" >&2
                    verify_fail=1
                fi
            fi
            ;;
        missing)
            if [ "$STATE_FRONTEND_SWITCH" != "NOT_STARTED" ] && { [ -e "$WWW_ROOT" ] || [ -L "$WWW_ROOT" ]; }; then
                echo "VERIFY ERROR: WWW_ROOT still exists despite WWW_ORIG_KIND=missing" >&2
                verify_fail=1
            fi
            ;;
    esac

    if [ "$DROPIN_EXISTED" = "1" ]; then
        if [ ! -f "$DROPIN_FILE" ] || [ -L "$DROPIN_FILE" ]; then
            echo "VERIFY ERROR: Pre-existing DROPIN_FILE missing after rollback" >&2
            verify_fail=1
        else
            local dsha
            dsha="$(sudo "$PYTHON_BIN" "$DEPLOY_HELPER" file-sha256 "$DROPIN_FILE" 2>/dev/null || echo "")"
            if [ "$dsha" != "$DROPIN_ORIG_SHA256" ]; then
                echo "VERIFY ERROR: DROPIN_FILE SHA-256 does not match DROPIN_ORIG_SHA256" >&2
                verify_fail=1
            fi
        fi
    elif [ -n "$DROPIN_DEPLOYED_SHA256" ] && [ -f "$DROPIN_FILE" ] && [ ! -L "$DROPIN_FILE" ]; then
        local dsha
        dsha="$(sudo "$PYTHON_BIN" "$DEPLOY_HELPER" file-sha256 "$DROPIN_FILE" 2>/dev/null || echo "")"
        if [ "$dsha" = "$DROPIN_DEPLOYED_SHA256" ]; then
            echo "VERIFY ERROR: Deployment-created DROPIN_FILE still present after rollback" >&2
            verify_fail=1
        fi
    fi

    return "$verify_fail"
}

# --- Main execution ---
load_manifest_vars
echo "=== Starting Phase 7.3.1 Rollback for DEPLOY_TS=$DEPLOY_TS (reason=$REASON) ==="

manifest_update --set "DEPLOYMENT_STATUS=ROLLING_BACK"

# Run each reconciliation step in reverse cutover order; do NOT use `|| true`
# to swallow errors—every failure increments AMBIGUOUS_ERRORS or RECOVERY_ERRORS.
set +e
reconcile_frontend
reconcile_nginx
reconcile_api_swap
reconcile_systemd_dropin
reconcile_systemd_reload
reconcile_api_restart
set -e

if [ "$AMBIGUOUS_ERRORS" -ne 0 ]; then
    manifest_update --set "DEPLOYMENT_STATUS=FAILED_AMBIGUOUS" || true
    echo "CRITICAL: Rollback halted with $AMBIGUOUS_ERRORS ambiguous state(s) and $RECOVERY_ERRORS error(s). Manual inspection required." >&2
    exit 2
fi

if [ "$RECOVERY_ERRORS" -ne 0 ]; then
    echo "CRITICAL: Rollback finished with $RECOVERY_ERRORS recovery error(s). Manual inspection required." >&2
    exit 2
fi

if ! verify_final_restored_state; then
    manifest_update --set "DEPLOYMENT_STATUS=FAILED_AMBIGUOUS" || true
    echo "CRITICAL: Post-rollback independent verification failed. Manual inspection required." >&2
    exit 2
fi

manifest_update --set "DEPLOYMENT_STATUS=ROLLED_BACK"
echo "=== Rollback for $DEPLOY_TS completed and independently verified (status=ROLLED_BACK) ==="
exit 0
