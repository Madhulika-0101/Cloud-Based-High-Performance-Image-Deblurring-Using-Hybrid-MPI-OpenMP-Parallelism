# Phase 7.3.8 — Final Consolidated Test Summary

**Date:** 2026-12-02

| Suite / Stage | Environment | Status | Result |
|---|---|---|---|
| Repo pytest suite (Phases 1–3, historical) | Windows 11 (`uv run pytest`) | **PASSED** (prior phase) | 88 passed, 3 skipped (GoPro dataset absent) |
| `py_compile lib/deploy_helper.py` | Windows 11 + Ubuntu 24.04 | **PASSED** | 1/1 |
| `bash -n` on `00`..`05*.sh` + `hpc_aws_control.sh` | Git Bash + Ubuntu 24.04 | **PASSED** | 7/7 |
| `tests/test_security_unit.py` | Windows 11 | **PASSED** | 24/24 |
| `tests/test_security_unit.py` (real Linux symlinks & `0600`/`0700`) | **Ubuntu 24.04 WSL2 (ext4)** | **PASSED** | 24/24 |
| `tests/test_native_linux.py` (`O_NOFOLLOW`, `flock`, `os.link`, `fsync`, symlink `mv -Tf`, tar fallback) | **Ubuntu 24.04 WSL2 (ext4)** | **PASSED** | 8/8 |
| `tests/test_bash_integration.py` (full failure/rollback E2E) | Windows Git Bash | **PASSED** | 11/11 |
| `tests/test_powershell_wrappers.ps1` + `hpc_aws_control.ps1` AST | Windows PS 5.1 | **PASSED** | 10/10 + AST OK |
| Local `tar.exe` package dry-run against `safe-extract` | Windows 11 | **PASSED** | `api.tar.gz` + `dist.tar.gz` OK |
| Phase 7.3.3 Live Read-Only EC2 Preflight (`00_preflight.sh`) | **Live AWS EC2** | **PASSED** | `EXIT_CODE=0` |
| Phase 7.3.5 Live Controlled Deployment (`deploy_phase7_3_1.ps1`) | **Live AWS EC2** | **PASSED** | `DEPLOY_EXIT_CODE=0`, Layers 1–5 PASSED, `VERIFIED` |
| Phase 7.3.6–7.3.7 Live E2E (`run_live_e2e.py` + Windows Worker) | **Live AWS EC2 + Windows** | **PASSED** | `E2E_EXIT_CODE=0` (Seq, OpenMP, MPI 2P, Hybrid 2P×2T, `corrupt.png`, history, downloads, offline TTL) |
| Phase 7.3.8 Live Shutdown & AWS Charge Audit (`hpc_aws_control.ps1 down`) | **Live AWS EC2 + AWS CLI** | **PASSED** | `DOWN_EXIT_CODE=0`, `i-0fab9342ccfbb34c2` `stopped` |
| `shellcheck` / `PSScriptAnalyzer` | Local | **NOT RUN** | Not installed |
| Intentional live production crash / destructive rollback on EC2 | Live AWS EC2 | **NOT TESTED** | Prohibited; tested in isolated local/Linux suites |
