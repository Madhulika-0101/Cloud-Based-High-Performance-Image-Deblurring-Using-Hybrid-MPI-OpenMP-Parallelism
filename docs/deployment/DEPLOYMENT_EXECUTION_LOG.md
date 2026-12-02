# Phase 7.3.5 — Production Deployment Execution Log

**Deployment ID (`DEPLOY_TS`):** `20261202_164138`  
**Operation ID:** `e950e9ba7601937a17c5f6fc8a403e18`  
**Start Time (UTC):** `2026-12-02T11:10:35Z` (`16:40:35 IST`)  
**Finish Time (UTC):** `2026-12-02T11:12:28Z` (`16:42:28 IST`)  
**Target Host:** `ubuntu@13.238.195.73` (`i-0fab9342ccfbb34c2`, `t3.small`, `ap-southeast-2`)  
**Source Commit:** `3bebf76d18cfa43a260b990b7cc3998c09176c0d` (plus local Phase 1–6 working tree)  
**Final Exit Code:** `0` (`DEPLOYMENT_STATUS=VERIFIED`)  
**Rollback Triggered:** No

---

## 1. Artifact & Backup Hashes

| Artifact | Path | SHA-256 / Fingerprint |
|---|---|---|
| **API Pre-Deploy Backup** | `/home/ubuntu/backups/api_20261202_164138.tar.gz` | `ad428b269638dd03ebd89ab7bd23eb08343f3750293c149550aa3ef6208fce47` |
| **Frontend Pre-Deploy Backup** | `/home/ubuntu/backups/www_20261202_164138.tar.gz` | `949396e6bd6690af5a9e64258b1e26eab2c566d1c3490ff269c5e33c598c7cc5` |
| **Deployment Manifest** | `/home/ubuntu/backups/manifests/deploy_20261202_164138.json` | Mode `0600`, `DEPLOYMENT_STATUS=VERIFIED` |
| **Staged & Deployed API Tree** | `/home/ubuntu/Cloud-HPC-Image-Deblurring/src/api` | Tree fingerprint: `4cf2bb4aa4208aa967b3576da77cb62348435e924bb1a86430496b04bdda9d41` |
| **Staged & Deployed Frontend Tree** | `/var/www/cloud-hpc-deblur` | Tree fingerprint: `518b4d9a457029132717d2f556691c4801dfe6b681e604353577f86675f818e6` |
| **Reversible Swap Backups** | `src/api.prev_20261202_164138`, `/var/www/cloud-hpc-deblur.prev_20261202_164138` | Preserved on EC2 for instant rollback |
| **Systemd Drop-in Created** | `/etc/systemd/system/cloud-hpc-deblur.service.d/99-hpc-worker-mode.conf` | `DROPIN_CREATED_BY_DEPLOY=1`, `Environment="HPC_WORKER_MODE=1"` |

---

## 2. Step-by-Step Execution Timeline

1. **Step 0 (`00_preflight.sh`, read-only):** PASSED — confirmed `Ubuntu 24.04.5 LTS`, 22.6 GiB free disk, lightweight `.venv` (`torch`/`mpi4py`/`deblur_kernels` absent), zero existing drop-ins.
2. **Tool Sync:** Uploaded 7 Phase 7.3.1 tool files to `/home/ubuntu/backups/deploy_tools_7_3_1` (`0700`); remote SHA-256 verified 7/7 match.
3. **Step 1 (`01_backup_and_manifest.sh`):** Disk checks OK (`23,711,744 KB` available); verified API & frontend backups created (`0600`); initialized no-clobber JSON manifest `deploy_20261202_164138.json`.
4. **Step 2 (`02_stage_prepare.sh`):** Exclusively created `/tmp/deploy_stage_20261202_164138` (`0700`) with `.deploy_stage_owner.json` (`recovered=false`).
5. **Step 2.5 (Local packaging + SCP):** Packed `api.tar.gz` and `dist.tar.gz` in randomized exclusive `%TEMP%` subdir, uploaded via `scp.exe`, cleaned up local temp dir in `finally`.
6. **Step 3 (`03_stage_validate.sh`):** Pre-extraction member audit & single-FD safe extraction PASSED; 11 API files `py_compile` + AST guarded-import check PASSED; frontend `index.html` + JS markers PASSED; uploaded tarballs removed after validation.
7. **Step 4 (`04_deploy_and_recover.sh`):**
   - Installed `99-hpc-worker-mode.conf`, `systemd-analyze verify` PASSED (advisory note: existing base unit file has `+x` bit, benign), `daemon-reload` PASSED, effective `HPC_WORKER_MODE=1` verified.
   - Swapped `src/api` -> `src/api.prev_20261202_164138` and staged `api/` -> `src/api`.
   - Restarted `cloud-hpc-deblur.service` (`11:12:15Z`, downtime <1 s, `MainPID=46469`), local `/api/health` and `/api/system` (`api_hub_only`) PASSED.
   - Swapped `/var/www/cloud-hpc-deblur` preserving `owner=1000:1000`, `mode=777`; `nginx -t` PASSED; `systemctl reload nginx` PASSED.
8. **Step 5 (External Layers 1–5 Verification):** All 5 hub layers PASSED; manifest atomically updated to `DEPLOYMENT_STATUS=VERIFIED`.
