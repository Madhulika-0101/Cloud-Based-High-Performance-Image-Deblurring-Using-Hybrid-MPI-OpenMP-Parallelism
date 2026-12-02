# Phase 7.3.8 — Final Security Status

**Date:** 2026-12-02

## 1. Security Issues Resolved (Phases 7.3.1 – 7.3.2)
- Non-executable `0600` JSON manifest (`deploy_<TS>.json`), strict 44-key schema, duplicate-key rejection, zero `source`/`eval`, NUL-delimited `case`-whitelisted Bash reads.
- Eliminated all unquoted Python heredocs.
- Ancestor symlink checks, `O_NOFOLLOW`, `fstat(fd)` `0600`/`0700` checks, pinned canonical roots.
- Eliminated blind `rm -rf "$STAGE_ROOT"`; exclusive `0700` staging dirs + `.deploy_stage_owner.json` bound to `OPERATION_ID`.
- Single-FD pre-extraction archive auditing & `O_CREAT|O_EXCL|O_NOFOLLOW` extraction (blocks `..`, abs paths, symlinks, hardlinks, FIFOs/devices, duplicates, file-vs-dir prefix collisions, tar bombs).
- Atomic no-clobber backups (`dereference=False`, POSIX `os.link`, SHA-256 + tree fingerprints) and no-clobber manifest init + `fcntl.flock` updates.
- Ownership- & SHA-256-verified systemd drop-in rollback (`05_rollback.sh` halts with `FAILED_AMBIGUOUS` exit `2` instead of deleting/clobbering admin-owned files or unrelated content).
- Verbatim drop-in appending (no `shlex` rewriting), fail-closed `UnsetEnvironment`/later-drop-in checks, and live `/api/system` confirmation.
- PowerShell 5.1 input sanitization (blocking SSH option injection), POSIX single-quoting, remote SHA-256 tool verification, randomized `%TEMP%` cleanup, zero key logging, Nginx-aligned Layer 1–5 verification.

## 2. Final Checklist Verification (Section 10.1)
- **No secrets committed to Git or present in deployed packages:** VERIFIED (`src/api/` & `frontend/dist/` scanned clean; no private keys or AWS credentials logged).
- **No heavyweight compute dependencies on EC2:** VERIFIED (`torch`, `mpi4py`, `deblur_kernels` absent in EC2 `.venv`).
- **API input validation & file-size limits:** VERIFIED (`corrupt.png` rejected HTTP `400`, `job_id` strict regex, Nginx `client_max_body_size 30M`, single-job `409` concurrency lock).
- **Service & rollback behavior:** VERIFIED live on EC2 (`<1 s` restart, `NRestarts=0`, `DEPLOYMENT_STATUS=VERIFIED`) and in Ubuntu 24.04 + Windows isolated rollback suites.

## 3. Remaining Known Security Limitations
1. `/api/jobs/worker/*` HTTP endpoints are unauthenticated over plain HTTP (planned remediation: TLS + Bearer token, documented in `WORKER_SECURITY_REVIEW.md`).
2. CORS `allow_origins` in `src/api/app.py` currently includes `"*"`.
3. Existing EC2 `/home/ubuntu/Cloud-HPC-Image-Deblurring` and `/var/www/cloud-hpc-deblur` had pre-existing `0777` mode; base unit file `/etc/systemd/system/cloud-hpc-deblur.service` has executable bit (benign systemd warning).
4. `shellcheck` and `PSScriptAnalyzer` were not installed locally (`NOT RUN`).
5. EC2 is now **stopped** (`i-0fab9342ccfbb34c2`), eliminating internet exposure when not actively running.
