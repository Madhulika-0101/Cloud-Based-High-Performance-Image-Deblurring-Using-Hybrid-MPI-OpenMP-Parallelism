# Phase 7.3.1 / 7.3.2 — Known Limitations & Untested Production Behavior

**Date:** 2026-12-02  
**Status:** Independently audited and validated on BOTH Windows 11 and native WSL2 `Ubuntu 24.04.5 LTS`. **NOT yet executed or verified on live EC2.**

---

## 1. Fundamental Architectural & OS Limitations

1. **Deployment Is Not Globally Atomic:**
   - Swapping `src/api`, restarting `cloud-hpc-deblur.service`, swapping `/var/www/cloud-hpc-deblur`, and reloading Nginx are separate OS/service operations.
   - Brief API restart downtime (~1–3 s) and sub-millisecond directory swap gaps (when `WWW_ROOT` is a real directory) are unavoidable on the single-instance EC2 host.
2. **Unrecoverable Signals and Host Failures (`SIGKILL`, OOM, Power Loss):**
   - Shell `trap` handlers (`INT`, `TERM`, `HUP`) cannot catch `SIGKILL`, kernel panics, or power loss.
   - Durable `fsync`ed manifest state transitions minimize ambiguity, and standalone `05_rollback.sh` reconciles partial states afterward, but manual operator invocation of `rollback_phase7_3_1.ps1` is required after a hard crash.
3. **TOCTOU Under Concurrent Root Compromise:**
   - Archive audit-to-extract TOCTOU (`AUD-01`) and manifest/marker `lstat`-to-`open` permission races (`AUD-04`) have been eliminated via single-FD operations and `fstat(fd)` verification.
   - Shell commands (`mv -T`, `sudo install`, `sudo cp -a`) still operate on pathnames; a concurrent `root`-level attacker on EC2 could still race pathname operations.
4. **Systemd `Environment=` Parsing Equivalence:**
   - `_parse_systemd_environment_property()` is a best-effort parser of `systemctl show -p Environment --value` and does not replicate 100% of systemd's internal C parser.
   - Mitigated by never rewriting existing admin drop-ins with `shlex`, failing closed on `UnsetEnvironment` / `EnvironmentFile` / later `DropInPaths` conflicts, and confirming live process role via `/api/system` after restart.
5. **AST Heavy-Import Validation Scope:**
   - `_check_unguarded_heavy_imports` catches static `import`/`from` statements outside `try/except (ImportError, ModuleNotFoundError, Exception)`; it does not inspect dynamic runtime imports (`importlib.import_module` / `__import__`).
6. **Worker API Authentication (Tracked for Phase 7.3.6):**
   - `/api/jobs/worker/*` HTTP endpoints are currently unauthenticated on the existing EC2 application architecture. This will be explicitly reviewed in Phase 7.3.6 (`WORKER_SECURITY_REVIEW.md`) before starting any production worker.

---

## 2. Local Tooling & Mock Boundaries

1. **External Static Analyzers (`NOT RUN`):** `shellcheck` and `PSScriptAnalyzer` are not installed on this workstation or in WSL2 Ubuntu 24.04.
2. **Mocked System Daemons (`NOT TESTED` against live daemons):** While native Ubuntu 24.04 ext4 kernel primitives (`O_NOFOLLOW`, `0600`/`0700`, `fcntl.flock`, `os.link`, `fsync`, real symlinks, real GNU coreutils) ARE now verified, `systemctl`, `systemd-analyze`, `nginx`, `sudoers`, and OpenSSH/SCP transport remain untested against live EC2 daemons.

---

## 3. Production Behavior Explicitly NOT Verified

- Actual EC2 filesystem layout (`WWW_ROOT` symlink vs. real dir, existing drop-ins, Nginx sites-enabled config, venv heavy packages, free disk space) — **pending Phase 7.3.3 read-only preflight approval.**
- Live deployment, rollback, and Compute Worker end-to-end verification (Layers 6–9) — **pending Phases 7.3.4–7.3.7.**
