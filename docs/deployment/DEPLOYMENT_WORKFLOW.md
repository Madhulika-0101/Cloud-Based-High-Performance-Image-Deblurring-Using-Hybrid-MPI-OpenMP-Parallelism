# Phase 7.3.1 — Deployment Workflow Specification

**Orchestrator:** `deploy_phase7_3_1.ps1` (Windows PowerShell 5.1)  
**Remote Scripts:** `bash/00_preflight.sh` through `bash/04_deploy_and_recover.sh` + `lib/deploy_helper.py`  
**Status:** Locally developed and tested against isolated mock harnesses ONLY. **NOT executed on EC2; NOT production-verified.**

---

## 1. End-to-End Stage Map

| Stage | Script | Purpose | Mutations | Manifest Status Transition |
|---|---|---|---|---|
| **Tool Sync** | `deploy_phase7_3_1.ps1` | Uploads `deploy_helper.py` + `00..05*.sh` to `/home/ubuntu/backups/deploy_tools_7_3_1` (`0700`) and verifies remote SHA-256 of every file | Tool dir only | — |
| **Step 0** | `00_preflight.sh` | Strictly read-only remote inspection: git rev/status, `WWW_ROOT` kind, `systemctl cat`/`show` (incl. `DropInPaths`, `UnsetEnvironment`, `EnvironmentFiles`), venv heavy-pkg check, `df -Pk` | **NONE** | — |
| **Step 1** | `01_backup_and_manifest.sh` | Collision checks, disk-space checks BEFORE `mkdir`, safe backups (`dereference=False`, atomic no-clobber), SHA-256 + tree fingerprints, atomic no-clobber JSON manifest | `/home/ubuntu/backups/*` | `INITIALIZED` |
| **Step 2** | `02_stage_prepare.sh` | Validates manifest; refuses existing `STAGE_ROOT` unless `--recover-incomplete` proves matching `DEPLOY_TS` + `OPERATION_ID` + all states `NOT_STARTED`; exclusive `0700` dir + `.deploy_stage_owner.json` (`0600`) | `/tmp/deploy_stage_<TS>` | `STAGED` |
| **Step 2.5** | `deploy_phase7_3_1.ps1` | Local `tar.exe` into randomized exclusive `%TEMP%` subdir (cleaned up in `finally`), SCP upload of `api.tar.gz` and `dist.tar.gz` | `/tmp/deploy_stage_<TS>/*.tar.gz` | `STAGED` |
| **Step 3** | `03_stage_validate.sh` | Validates manifest + stage marker; pre-extraction member audit; safe `O_CREAT\|O_EXCL\|O_NOFOLLOW` extraction; 11 required API files + `py_compile` + AST guarded-import check; frontend `index.html` + JS checks; records stage fingerprints BEFORE deleting uploaded tarballs | `/tmp/deploy_stage_<TS>/{api,dist}` | `VALIDATED` |
| **Step 4** | `04_deploy_and_recover.sh` | Pre-cutover drift/hash/marker checks -> 4.1 drop-in -> 4.2 daemon-reload + env check -> 4.3 API swap -> 4.4 API restart + local `/api/health` & `/api/system` -> 4.5 frontend swap -> 4.6 `nginx -t` + reload | Drop-in, `src/api`, `/var/www/cloud-hpc-deblur`, manifest | `DEPLOYING` -> `DEPLOYED_UNVERIFIED` |
| **Step 5** | `deploy_phase7_3_1.ps1` | External Layers 1–5 verification (Nginx, assets, `/api/health`, `/api/system`, `/openapi.json` routes); marks `VERIFIED` on pass or triggers `05_rollback.sh` on failure | Manifest status only (or rollback) | `VERIFIED` (or `ROLLED_BACK`) |

---

## 2. Deployment State Machine

```mermaid
stateDiagram-v2
    [*] --> INITIALIZED: Step 1 (backup + no-clobber manifest)
    INITIALIZED --> STAGED: Step 2 (exclusive stage + marker)
    STAGED --> VALIDATED: Step 3 (audit + safe extract + AST/JS checks)
    VALIDATED --> DEPLOYING: Step 4 pre-cutover gates pass
    DEPLOYING --> DEPLOYED_UNVERIFIED: Steps 4.1-4.6 succeed
    DEPLOYING --> ROLLING_BACK: Step 4 error or INT/TERM/HUP
    DEPLOYED_UNVERIFIED --> VERIFIED: External Layers 1-5 pass
    DEPLOYED_UNVERIFIED --> ROLLING_BACK: External verification fails or manual rollback
    VERIFIED --> ROLLING_BACK: Manual rollback (05_rollback.sh)
    ROLLING_BACK --> ROLLED_BACK: Reconcile + independent verify pass
    ROLLING_BACK --> FAILED_AMBIGUOUS: Ambiguous state or verification mismatch
```

---

## 3. Unavoidable Failure Windows (Honest Atomicity Analysis)

This deployment is **NOT globally atomic** across the filesystem, systemd, uvicorn, and Nginx. The following unavoidable non-atomic windows exist and are mitigated via durable state transitions and standalone rollback:

1. **Window 1 — API Directory Swap (Step 4.3):** Between `mv -T "$API_DIR" "$API_PREV_DIR"` and `mv -T "$API_STAGE_DIR" "$API_DIR"`, `src/api` is absent for ~1 ms. If interrupted here, `API_PREV_DIR` contains the intact original tree and `05_rollback.sh` restores it.
2. **Window 2 — API Restart Before Frontend Switch (Step 4.4 -> 4.5):** After `systemctl restart` (~1–3 s API downtime) and before frontend swap completes, the new API serves traffic alongside the old frontend for a few seconds.
3. **Window 3 — Real-Directory Frontend Swap (Step 4.5):**
   - If `WWW_ROOT` is a **symlink**: `ln -sfn` + `mv -Tf` swaps the symlink atomically at the VFS level (zero gap).
   - If `WWW_ROOT` is a **real directory**: `mv -T "$WWW_ROOT" "$WWW_PREV_DIR"` followed by `mv -T "$WWW_NEXT_DIR" "$WWW_ROOT"` has a sub-millisecond absence gap.
4. **Window 4 — Manifest Persistence vs. External Side Effect:** Between executing a filesystem/service operation and `update_manifest_atomic` completing `fsync`, a `SIGKILL`, OOM kill, kernel panic, or host power loss can leave the manifest in `IN_PROGRESS` while the filesystem has already moved. `05_rollback.sh` handles this explicitly by inspecting `*_PREV_DIR`, live directory fingerprints, and drop-in SHA-256 hashes rather than blindly trusting a single flag.
5. **Window 5 — Step 4 Remote Completion vs. External Verification:** Between Step 4 exiting `0` (`DEPLOYED_UNVERIFIED`) and PowerShell completing Layers 1–5 checks, network loss on the operator workstation leaves the deployment live in `DEPLOYED_UNVERIFIED` state until verified or rolled back with `rollback_phase7_3_1.ps1`.

---

## 4. Nine-Layer Post-Deployment Verification Model

`deploy_phase7_3_1.ps1` explicitly separates what hub deployment checks prove from what requires a live Compute Worker:

| Layer | Check | Proven by `deploy_phase7_3_1.ps1`? |
|---|---|---|
| 1. Nginx availability | `GET /` returns HTTP 200 HTML shell | Yes (automated) |
| 2. Frontend asset availability | Fetches referenced `/assets/*.js` & `.css`, non-empty, no `localhost:8000` | Yes (automated) |
| 3. API health | `GET /api/health` JSON `status == "healthy"` + `version` | Yes (automated) |
| 4. API system info | `GET /api/system` JSON `api_hub.role == "api_hub"`, `execution_source` in `{api_hub_only, remote_worker}` | Yes (automated) |
| 5. Required API routes | `GET /openapi.json` includes `/api/health`, `/api/system`, `/api/jobs`, `/api/jobs/worker/heartbeat`, `/api/benchmarks` | Yes (automated) |
| 6. Worker heartbeat | Live Compute Worker registers heartbeat -> `/api/system` reports `worker.online == true` | **NO (`NOT_VERIFIED_BY_HUB_DEPLOY`)** |
| 7. Worker polling | Worker polls `/api/jobs/worker/next` cleanly without 404/500 | **NO (`NOT_VERIFIED_BY_HUB_DEPLOY`)** |
| 8. Job dispatch | Live sequential, OpenMP, MPI (2R), and Hybrid (2Px2T) jobs dispatched | **NO (`NOT_VERIFIED_BY_HUB_DEPLOY`)** |
| 9. Result upload & retrieval | Deblurred images + PSNR/SSIM/timings uploaded and downloadable | **NO (`NOT_VERIFIED_BY_HUB_DEPLOY`)** |
