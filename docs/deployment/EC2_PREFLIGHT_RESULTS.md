# Phase 7.3.3 — Read-Only EC2 Preflight Results

**Timestamp (UTC):** `2026-12-02T11:04:44Z` (`2026-12-02 16:34 IST`)  
**Target Host:** `ubuntu@13.238.195.73` (`i-0fab9342ccfbb34c2`, `t3.small`, `ap-southeast-2`)  
**Overall Phase 7.3.3 Status:** **PASSED (`EXIT_CODE=0`)**  
**EC2 Filesystem Mutations Performed:** **NONE** (strictly read-only SSH stdin stream `tr -d '\r' | bash -s`).

---

## 1. AWS Security Group Access Update (User-Approved via `--profile madhulika`)

- Initial SSH attempt timed out because `sg-0e0007f4cddb1a637` (`hpc-deblur-sg`) only allowed `<PREVIOUS_OPERATOR_IP>/32` on TCP port 22.
- Per explicit user instruction (`aws --profile madhulika`), authorized least-privilege rule `<SSH_SG_RULE_ID>`:
  - **Protocol/Port:** `TCP 22`
  - **CIDR:** `<OPERATOR_IP>/32` (current operator workstation only)
  - **AWS Cost:** `$0.00` (zero credit usage).
  - Existing rules (`TCP 80 0.0.0.0/0`, `TCP 22 <PREVIOUS_OPERATOR_IP>/32`, `TCP 8000 2404:ca40::/32`) were left untouched.

---

## 2. Exact Live EC2 Observations (Read-Only `00_preflight.sh`)

| Dimension | Observed Live Value |
|---|---|
| **OS** | `Ubuntu 24.04.5 LTS` (`VERSION_ID="24.04"`, kernel `Linux 7.0.0-1018-aws`) |
| **Compute / Memory / Swap** | `2 vCPUs` (Xeon Platinum 8175M), `1.9 GiB RAM` (`1.4 GiB available`, `26.6%` used), `2.0 GiB Swap` (`2.0 GiB free`) |
| **Disk Space (`/`, `/home/ubuntu`, `/tmp`, `/var/www`)** | `29,378,688 KB` total, `5,650,336 KB` used (`20%`), **`23,711,968 KB` (~22.6 GiB) AVAILABLE** |
| **SSH User** | `uid=1000(ubuntu) gid=1000(ubuntu)` (member of `sudo`) |
| **Python / uv** | `Python 3.12.3`; `uv: not installed` (not needed on EC2) |
| **App Directory** | `/home/ubuntu/Cloud-HPC-Image-Deblurring` (`drwxrwxrwx ubuntu:ubuntu`), **NOT a git repo** (no `.git` directory) |
| **Current `src/api/`** | `app.py`, `job_manager.py`, `schemas.py`, `system_info.py`, `__init__.py`, `routes/{__init__.py,benchmarks.py,health.py,jobs.py,system.py}` (`dependencies.py` absent — pre-update API) |
| **Venv Packages (`.venv/bin/python`)** | Heavyweight: `torch absent`, `mpi4py absent`, `deblur_kernels absent`. Lightweight API deps: `fastapi`, `uvicorn`, `psutil`, `cv2`, `numpy`, `filelock` **ALL INSTALLED** |
| **Web Root (`/var/www/cloud-hpc-deblur`)** | `WWW_ROOT_KIND=dir`, `mode=777`, `owner=1000:1000` (`ubuntu:ubuntu`) |
| **Nginx** | `active`; `/etc/nginx/sites-enabled/cloud-hpc-deblur.conf` serves `root /var/www/cloud-hpc-deblur`, SPA fallback `try_files $uri $uri/ /index.html`, proxies ONLY `/api/`, `/outputs/`, `/results/` to `127.0.0.1:8000` (`client_max_body_size 30M`, `proxy_read_timeout 300s`) |
| **Systemd Service (`cloud-hpc-deblur.service`)** | `FragmentPath=/etc/systemd/system/cloud-hpc-deblur.service`, `LoadState=loaded`, `UnitFileState=enabled`, `ActiveState=active`, `SubState=running`, `MainPID=43908`, `MemoryCurrent=48.5 MB`, `ExecStart=.../uvicorn src.api.app:app --host 127.0.0.1 --port 8000 --workers 1` |
| **Systemd Env & Drop-ins** | `DropInPaths=` (empty — no existing drop-ins), `EnvironmentFiles=` (empty), `UnsetEnvironment=` (empty), `PassEnvironment=` (empty), `Environment=OMP_NUM_THREADS=4 OMP_DYNAMIC=FALSE HPC_OUTPUT_DIR=outputs PYTHONPATH=/home/ubuntu/Cloud-HPC-Image-Deblurring` |
| **Existing Backups / Staging** | `/home/ubuntu/backups` does not exist yet; zero `/tmp/deploy_stage_*` directories |
| **Live `/api/health`** | `{"status":"healthy","version":"1.0.0","timestamp":"2026-12-02T11:04:44.050368+00:00","hpc_engine_ready":true,"active_job_id":null}` |
| **Live `/api/system`** | Pre-update schema; `hpc.model_checkpoint_available: true`, `openmp_supported: false`, `mpi_supported: false`, `cpp_extension_loaded: false`, `gpu.available: false` |

---

## 3. Defects Caught by Live Preflight & Resolved Immediately

1. **Non-git `/home/ubuntu/Cloud-HPC-Image-Deblurring`:** `00_preflight.sh` previously exited `128` when `.git` was absent. Guarded with `if [ -d "${APP_DIR}/.git" ]` so Step 0 reports `NOT_A_GIT_REPO` cleanly.
2. **PowerShell 5.1 pipeline trailing `\r`:** Piping `$ScriptText | ssh ... bash -s` appended a Windows `\r` that caused bash line 193 to fail with exit `1`. Updated `deploy_phase7_3_1.ps1` Step 0 to pipe into `tr -d '\r' | bash -s`; re-tested live read-only preflight -> **`EXIT_CODE=0`**.
3. **Confirmed `AUD-03` Nginx proxy finding:** Live `/etc/nginx/sites-enabled/cloud-hpc-deblur.conf` confirms `/openapi.json` is NOT proxied — only `/api/`, `/outputs/`, `/results/` are proxied. Our Phase 7.3.2 fix to Layer 5 in `deploy_phase7_3_1.ps1` prevented a guaranteed false rollback.
4. **Confirmed `HPC_WORKER_MODE=1` necessity:** Live EC2 has `model_checkpoint_available: true`, so setting `Environment="HPC_WORKER_MODE=1"` via `99-hpc-worker-mode.conf` is strictly required for `api_hub_only` / `remote_worker` mode.
