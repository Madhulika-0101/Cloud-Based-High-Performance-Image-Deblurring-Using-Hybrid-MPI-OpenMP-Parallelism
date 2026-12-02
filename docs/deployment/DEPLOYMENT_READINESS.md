# Phase 7.3.4 — Deployment Readiness Assessment

**Date:** 2026-12-02  
**Target Host:** `ubuntu@13.238.195.73` (`i-0fab9342ccfbb34c2`, `t3.small`, `ap-southeast-2`)  
**Verdict:** **`READY FOR APPROVAL`**

---

## 1. Compatibility Audit (Live EC2 vs. Phase 7.3.1 Hardened Workflow)

| Requirement | Live EC2 State | Phase 7.3.1 Script Expectation | Match? |
|---|---|---|---|
| OS & Python | `Ubuntu 24.04.5 LTS`, `Python 3.12.3` | Ubuntu Linux + Python 3 stdlib only | **MATCH** |
| App & API directory | `/home/ubuntu/Cloud-HPC-Image-Deblurring/src/api` (real dir, `ubuntu:ubuntu`) | Real dir at exact pinned path; no symlink ancestors; core 5 files (`app.py`, 4 routes) present for backup | **MATCH** |
| Web root kind & ownership | `/var/www/cloud-hpc-deblur` (`dir`, `mode=777`, `owner=1000:1000`) | Handles `dir` cleanly: backs up, preserves `mode=777` & `owner=1000:1000` on `WWW_NEXT_DIR`, reversible swap via `WWW_PREV_DIR` | **MATCH** |
| Nginx routing | Proxies `/api/`, `/outputs/`, `/results/` to `127.0.0.1:8000`; SPA fallback on `/` | Layer 1–5 verification queries `/`, `/assets/*`, `/api/health`, `/api/system`, `/api/jobs`, `/api/benchmarks`, `/api/jobs/worker/heartbeat` | **MATCH** |
| Systemd unit & drop-ins | `/etc/systemd/system/cloud-hpc-deblur.service` (`--workers 1`), zero existing drop-ins, zero `UnsetEnvironment`/`EnvironmentFiles` | Creates new managed `/etc/systemd/system/cloud-hpc-deblur.service.d/99-hpc-worker-mode.conf` (`DROPIN_EXISTED=0`, `DROPIN_CREATED_BY_DEPLOY=1`), verifies with `systemd-analyze verify` + `daemon-reload` + live `/api/system` | **MATCH** |
| Venv dependencies | `fastapi`, `uvicorn`, `psutil`, `cv2`, `numpy`, `filelock` installed; `torch`/`mpi4py`/`deblur_kernels` absent | Lightweight API hub uses only installed packages; AST check confirms all heavy imports in `src/api/` are `try/except ImportError`-guarded | **MATCH** |
| Disk space | **23,711,968 KB (~22.6 GiB) free** on `/` | Required ceiling: `~100 MB` backups + `~100 MB` `/tmp` + `~50 MB` `/var/www` (~250 MB total, <1.2% of free space) | **MATCH** |
| Existing backups / staging | `/home/ubuntu/backups` absent; zero `/tmp/deploy_stage_*` | Clean collision-free initialization | **MATCH** |
| SSH/SCP transport | `ubuntu@13.238.195.73` TCP 22 open for `<OPERATOR_IP>/32` (`<SSH_SG_RULE_ID>`), `BatchMode=yes` verified (`EXIT_CODE=0`) | `ssh.exe` / `scp.exe` with remote SHA-256 tool verification | **MATCH** |
| Archive format (Windows `tar.exe`) | Local dry-run of `tar.exe` on actual `src/api` & `frontend/dist` passed `deploy_helper.py safe-extract` cleanly | `api.tar.gz` (17,396 B, 13 members) & `dist.tar.gz` (219,975 B, 7 members) | **MATCH** |

**Mismatches remaining:** **None.** (Minor observation: `/home/ubuntu/Cloud-HPC-Image-Deblurring` and `/var/www/cloud-hpc-deblur` have `0777` mode from prior setup; we will NOT silently alter existing unrelated directories, and newly staged `src/api` files will use safe `u+rwX,go+rX,go-w` permissions while `WWW_ROOT` preserves its recorded `WWW_ORIG_MODE`/`WWW_ORIG_OWNER`.)

---

## 2. Deployment Package Review

- **Source Repo:** `<REPO_ROOT>` (`HEAD=3bebf76d18cfa43a260b990b7cc3998c09176c0d` + verified uncommitted Phase 1–6 updates).
- **API Package (`src/api/` -> `api.tar.gz`, 17,396 bytes compressed / 70,593 bytes uncompressed, 11 `.py` files):**
  - Deterministic tree fingerprint: `4cf2bb4aa4208aa967b3576da77cb62348435e924bb1a86430496b04bdda9d41`
  - Contains ONLY: `__init__.py`, `app.py`, `dependencies.py`, `job_manager.py`, `schemas.py`, `system_info.py`, `routes/{__init__.py,benchmarks.py,health.py,jobs.py,system.py}`.
  - Verified: ZERO weights, ZERO PyTorch/MPI/OpenMP installs, ZERO unguarded heavy imports (AST passed), ZERO secrets, ZERO `__pycache__`/`*.pyc`.
- **Frontend Package (`frontend/dist/` -> `dist.tar.gz`, 219,975 bytes compressed / 780,698 bytes uncompressed, 5 files):**
  - Deterministic tree fingerprint: `518b4d9a457029132717d2f556691c4801dfe6b681e604353577f86675f818e6`
  - `frontend/.env.production`: `VITE_API_BASE_URL=` (relative same-origin `/api/` behind Nginx).
  - Verified: ZERO `localhost:8000` or `127.0.0.1:8000`, contains `api_hub_only` and `Compute Worker` markers, ZERO secrets.

---

## 3. Exact Production Deployment & Rollback Plan (Phase 7.3.5)

### Planned Command
```powershell
& '<REPO_ROOT>\scripts\deploy\deploy_phase7_3_1.ps1' `
    -KeyPath '<PATH_TO_SSH_KEY.pem>' `
    -Ec2Host 'ubuntu@13.238.195.73' `
    -BaseUrl 'http://13.238.195.73' `
    -RepoRoot '<REPO_ROOT>' `
    -AutoRollbackOnVerifyFailure:$true
```

### Exact Production Mutations
- **Created on EC2:**
  - `/home/ubuntu/backups/deploy_tools_7_3_1/{bash,lib}` (`0700`, SHA-256 verified)
  - `/home/ubuntu/backups/api_<TS>.tar.gz`, `www_<TS>.tar.gz`, `systemd_<TS>/cloud-hpc-deblur.service.bak` (`0600`)
  - `/home/ubuntu/backups/manifests/deploy_<TS>.json` (`0600`, non-executable JSON)
  - `/tmp/deploy_stage_<TS>` (`0700`, with `.deploy_stage_owner.json`)
  - `/etc/systemd/system/cloud-hpc-deblur.service.d/99-hpc-worker-mode.conf` (`0644 root:root`, setting `Environment="HPC_WORKER_MODE=1"`)
  - Reversible previous-version swap directories: `src/api.prev_<TS>` and `/var/www/cloud-hpc-deblur.prev_<TS>`
- **Swapped on EC2:**
  - `/home/ubuntu/Cloud-HPC-Image-Deblurring/src/api` (old moved to `src/api.prev_<TS>`, validated staged `api/` moved into place)
  - `/var/www/cloud-hpc-deblur` (old moved to `cloud-hpc-deblur.prev_<TS>`, validated staged `dist/` moved into place preserving `owner=1000:1000`, `mode=777`)
- **Services Reloaded/Restarted:**
  - `sudo systemctl daemon-reload`
  - `sudo systemctl restart cloud-hpc-deblur.service` (expected ~1–3 s API downtime)
  - `sudo nginx -t && sudo systemctl reload nginx` (graceful reload; sub-ms directory swap window for real-dir `/var/www/cloud-hpc-deblur`)
- **What Will NOT Be Changed:**
  - Existing `.venv` packages (no `pip`/`uv` installs; zero PyTorch/MPI/OpenMP on EC2)
  - `/etc/nginx/sites-available/cloud-hpc-deblur.conf` & `/etc/systemd/system/cloud-hpc-deblur.service` base unit
  - Existing `outputs/`, `results/`, `weights/`, and AWS resources/instance configuration
  - Local Git repository (`<REPO_ROOT>`)

### Automatic & Manual Rollback Path
- Any failure during Steps 4.1–4.6 or external Layers 1–5 verification automatically triggers `05_rollback.sh <TS>`, restoring `/var/www/cloud-hpc-deblur`, `src/api`, removing only the SHA-256-verified deployment-created drop-in, running `daemon-reload`, restarting `cloud-hpc-deblur.service`, reloading Nginx, and independently verifying restored fingerprints.
- Standalone manual rollback command if ever needed later:
  ```powershell
  & '<REPO_ROOT>\scripts\deploy\rollback_phase7_3_1.ps1' `
      -KeyPath '<PATH_TO_SSH_KEY.pem>' `
      -DeployTs '<TS>'
  ```
- **Manual recovery fallback (if automated rollback exits `2` / `FAILED_AMBIGUOUS`):** Inspect `/home/ubuntu/backups/manifests/deploy_<TS>.json`, restore from `src/api.prev_<TS>` (or `api_<TS>.tar.gz`), `/var/www/cloud-hpc-deblur.prev_<TS>` (or `www_<TS>.tar.gz`), remove `99-hpc-worker-mode.conf` if created by deploy, run `sudo systemctl daemon-reload && sudo systemctl restart cloud-hpc-deblur.service && sudo nginx -t && sudo systemctl reload nginx`.

---

## 4. Approval Gate

**Readiness Status:** **`READY FOR APPROVAL`**  
Awaiting explicit user approval before executing Phase 7.3.5 (`deploy_phase7_3_1.ps1`).
