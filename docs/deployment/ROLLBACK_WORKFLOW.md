# Phase 7.3.1 — Rollback & Recovery Workflow Specification

**Script:** `bash/05_rollback.sh` (invoked both automatically by `04_deploy_and_recover.sh` on failure/signal AND standalone via `rollback_phase7_3_1.ps1`)  
**Status:** Locally tested against isolated mock harnesses ONLY. **NOT executed on EC2.**

---

## 1. Core Safety Invariants

1. **Single Reconciliation Engine:** Both inline Step 4 failure recovery and standalone rollback execute `05_rollback.sh` so recovery semantics cannot drift.
2. **Fail-Closed Ambiguity Handling (Exit Code 2):** Whenever live filesystem state cannot be reconciled unambiguously with the validated manifest (e.g., external administrator edits to `DROPIN_FILE`, unrelated content placed in `API_DIR` or `WWW_ROOT`, unexpected symlinks, or hash mismatches), `05_rollback.sh` **refuses destructive action**, marks `DEPLOYMENT_STATUS=FAILED_AMBIGUOUS`, and exits with code `2`.
3. **Administrator-Owned Drop-in Protection (Fixes Original 5.8 Bug):**
   - If `STATE_SYSTEMD_DROPIN == NOT_STARTED` and `DROPIN_CREATED_BY_DEPLOY == 0`, rollback **never touches** `DROPIN_FILE` or `DROPIN_DIR` — even if `DROPIN_FILE` exists on disk.
   - If `DROPIN_EXISTED == 0`, rollback removes `DROPIN_FILE` **ONLY** when `DROPIN_CREATED_BY_DEPLOY == 1` **AND** the file's live SHA-256 equals `DROPIN_DEPLOYED_SHA256`. Any administrator modification causes rollback to halt safely (`FAILED_AMBIGUOUS`).
   - If `DROPIN_EXISTED == 1`, rollback restores `DROPIN_BAK` (after verifying `DROPIN_BAK` matches `DROPIN_ORIG_SHA256`) **ONLY** when live `DROPIN_FILE` is missing, matches `DROPIN_ORIG_SHA256`, or matches `DROPIN_DEPLOYED_SHA256`.
   - `DROPIN_DIR` is `rmdir`'d ONLY if `DROPIN_DIR_CREATED_BY_DEPLOY == 1` and `DROPIN_DIR_EXISTED == 0` (and `rmdir` naturally refuses if any other file exists in the directory).
4. **Validated Fallback Tar Restoration:** If `API_PREV_DIR` or `WWW_PREV_DIR` is unavailable, fallback restoration from `API_TAR_BAK` / `WWW_TAR_BAK` verifies archive SHA-256 against the manifest, audits all tar members BEFORE extraction via `deploy_helper.py safe-extract`, verifies the extracted tree fingerprint matches `*_ORIG_FINGERPRINT`, and parks (never deletes) the deployed directory as `*.rolledback_<TS>`.
5. **Idempotency & Independent Verification:** Running `05_rollback.sh` multiple times after `ROLLED_BACK` (or resuming after an interrupted rollback) converges cleanly and runs `verify_final_restored_state` before setting `DEPLOYMENT_STATUS=ROLLED_BACK`.

---

## 2. Reverse Reconciliation Order

`05_rollback.sh` executes in strict reverse cutover order:
1. `reconcile_frontend` (restore `WWW_ROOT` symlink/dir/missing state if `STATE_FRONTEND_SWITCH != NOT_STARTED`)
2. `reconcile_nginx` (`nginx -t` + `systemctl reload nginx` if frontend changed or `STATE_NGINX_RELOAD` progressed)
3. `reconcile_api_swap` (restore `API_DIR` from `API_PREV_DIR` or verified `API_TAR_BAK` if `STATE_API_SWAP != NOT_STARTED`)
4. `reconcile_systemd_dropin` (ownership- & SHA-256-verified restoration or removal)
5. `reconcile_systemd_reload` (`systemctl daemon-reload` if drop-in changed or reload progressed)
6. `reconcile_api_restart` (`systemctl restart` + bounded local `/api/health` check if API/systemd changed or restart progressed)
7. `verify_final_restored_state` (independent fingerprint & SHA-256 verification of `API_DIR`, `WWW_ROOT`, and `DROPIN_FILE`)

---

## 3. Recovery Matrix by Failure Point

| Failure Point | States at Failure | Rollback Actions Taken | Expected Final Status |
|---|---|---|---|
| **Before Step 4.1 (or pre-cutover gate)** | All `NOT_STARTED` | No filesystem or service mutations; admin files untouched | `ROLLED_BACK` (exit 0) |
| **During Step 4.1 (`systemd-analyze verify` fails)** | `DROPIN=IN_PROGRESS`, others `NOT_STARTED` | Removes/restores verified drop-in + `daemon-reload` + API restart if drop-in changed; `API_DIR` and `WWW_ROOT` untouched | `ROLLED_BACK` (exit 0) |
| **Mid Step 4.3 (crash between API `mv` 1 and `mv` 2)** | `API_SWAP=IN_PROGRESS`, `API_DIR` absent, `API_PREV_DIR` present | Moves verified `API_PREV_DIR -> API_DIR`, restores drop-in, reloads systemd, restarts API | `ROLLED_BACK` (exit 0) |
| **Step 4.4 (service restart or `/api/health` fails)** | `API_SWAP=COMPLETED`, `API_RESTART=IN_PROGRESS` | Parks deployed `API_DIR`, restores `API_PREV_DIR -> API_DIR`, restores drop-in, reloads systemd, restarts API + verifies health | `ROLLED_BACK` (exit 0) |
| **Step 4.5 / 4.6 (frontend swap or `nginx -t`/reload fails)** | `API_*=COMPLETED`, `FRONTEND/NGINX` in progress | Restores frontend + reloads nginx, restores API, restores drop-in + `daemon-reload`, restarts API + verifies health | `ROLLED_BACK` (exit 0) |
| **Interrupted rollback (e.g. `daemon-reload` fails mid-rollback)** | Some `RESTORED`, others `COMPLETED` | Re-running `05_rollback.sh <TS>` skips already-restored verified components and completes remaining steps | `ROLLED_BACK` (exit 0) |
| **External modification detected (admin edited drop-in or unrelated files in `WWW_ROOT`/`API_DIR`)** | Any active state | Halts destructive mutation on ambiguous component, records error, exits `2` | `FAILED_AMBIGUOUS` (exit 2) |

---

## 4. Exit Codes

- `0`: Rollback completed AND independent post-rollback verification passed (`DEPLOYMENT_STATUS=ROLLED_BACK`).
- `1`: Pre-flight / CLI argument / manifest validation failed before any rollback mutation.
- `2`: Rollback encountered a command error, post-rollback verification mismatch, or `AMBIGUOUS STATE` (`DEPLOYMENT_STATUS=FAILED_AMBIGUOUS`). Manual operator inspection required.
