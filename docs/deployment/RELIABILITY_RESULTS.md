# Phase 7.3.7 — Reliability & Failure-Handling Validation Results

**Date:** 2026-12-02  
**Scope:** Combined live non-destructive EC2 checks + local isolated destructive/fault-injection suites.

| Reliability Scenario | Environment | Result | Evidence |
|---|---|---|---|
| **Worker disconnect & offline TTL recovery** | Live EC2 (`13.238.195.73`) | **PASSED** | After stopping worker, `/api/system` transitioned cleanly to `worker.online=false`, `execution_source=api_hub_only`, `last_heartbeat_age_s=90.5` |
| **Worker connect & online transition** | Live EC2 (`13.238.195.73`) | **PASSED** | `/api/system` transitioned from `api_hub_only` to `remote_worker` within 4 s of worker startup |
| **Invalid / corrupt image upload** | Live EC2 (`13.238.195.73`) | **PASSED** | `corrupt.png` rejected cleanly with HTTP `400` without crashing API or blocking subsequent jobs |
| **Graceful service restart (API cutover)** | Live EC2 (`13.238.195.73`) | **PASSED** | `cloud-hpc-deblur.service` restarted in `<1 s`, `NRestarts=0`, zero journal errors |
| **Graceful full shutdown (`hpc_aws_control.ps1 down`)** | Live EC2 + AWS (`ap-southeast-2`) | **PASSED** | Services stopped cleanly before EC2 `stop-instances` -> `stopped` |
| **Deployment failure before/after swap, service restart fail, health fail, partial & repeated rollback** | Isolated local Git Bash + Ubuntu 24.04 WSL2 | **PASSED** | `test_bash_integration.py` (11/11) & `test_native_linux.py` (8/8) |
| **Concurrency lock (`409`), stale job recovery (120 s), MPI rank-0 failure broadcast** | Local pytest suite (Phases 1–3) | **PASSED** | Verified in repository `tests/test_api.py`, `tests/test_mpi_subprocess.py`, `tests/test_worker_e2e.py` (88 passed, 3 skipped) |
| **Intentionally crashing live EC2 services** | Live EC2 | **NOT TESTED** | Prohibited per Section 9.4 (validated in isolated local simulations instead) |
