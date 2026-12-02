# Phase 7.3.2 — Independent Adversarial Security Audit

**Date:** 2026-12-02  
**Audited Directory:** `<REPO_ROOT>\scripts\deploy`  
**Scope:** Independent source-level adversarial review of `lib/deploy_helper.py`, `bash/00..05*.sh`, `deploy_phase7_3_1.ps1`, `rollback_phase7_3_1.ps1`, and test suites across all 20 security domains.

---

## 1. Defects Discovered & Remediated

| ID | Severity | File & Function / Lines | Failure / Exploit Scenario | Minimal Remediation Applied | Regression Test | Status |
|---|---|---|---|---|---|---|
| **AUD-01** | **HIGH** | `lib/deploy_helper.py` — `safe_extract_archive` | Audited archive by pathname, closed it, then re-opened by pathname a second time (TOCTOU swap window between audit and extraction). Also used `os.makedirs` for directory members and did not reject file-vs-directory prefix collisions (`api/foo` as file + `api/foo/bar` as child) before writing. | Opened archive ONCE via `os.open(..., O_RDONLY\|O_NOFOLLOW)`, validated `fstat`, audited + hashed from that single open FD (`_audit_tar_fileobj`), rejected file-vs-dir prefix collisions pre-extraction, rewound same FD (`seek(0)`), and extracted using segment-by-segment `_ensure_safe_subdirs`. | `test_security_unit.py::test_17_*`, `test_native_linux.py::test_06_*` | **FIXED & PASSED** |
| **AUD-02** | **HIGH** | `bash/05_rollback.sh` — `reconcile_frontend`, `verify_final_restored_state` | Fallback tar extraction created `tmp_extract` via `sudo mkdir -m 700` (root-owned `0700`), then invoked `tree-fingerprint "$extracted"` WITHOUT `sudo` — causing `PermissionError` on real Linux and failing fallback rollback. Similarly, `tree-fingerprint` on `www-data 0750` `WWW_ROOT`/`WWW_PREV_DIR` would fail without `sudo`. | Added `run_priv_helper` wrapper executing `sudo "$PYTHON_BIN" "$DEPLOY_HELPER" ...` (passing test-root env vars only when `DEPLOY_ALLOW_TEST_ROOT=1`) for all `/var/www/*` `safe-extract` and `tree-fingerprint` calls. | `test_native_linux.py::test_08_real_linux_tar_fallback_rollback_and_admin_dropin_protection` | **FIXED & PASSED** |
| **AUD-03** | **HIGH** | `deploy_phase7_3_1.ps1` — `Invoke-PostDeployVerification` (Layer 5) & Step 0 ordering | (a) Layer 5 fetched `$BaseUrl/openapi.json`, which is NOT proxied by EC2 Nginx (Nginx only proxies `/api/`, `/outputs/`, `/results/` and returns SPA `index.html` for `/openapi.json`), which would fail JSON parsing and trigger `AutoRollbackOnVerifyFailure` on a healthy deployment! (b) Tool sync ran `mkdir -p /home/ubuntu/backups/deploy_tools_7_3_1` BEFORE read-only Step 0. | (a) Replaced Layer 5 check with actual Nginx-proxied `/api/*` probes (`GET /api/jobs` -> 200 JSON, `GET /api/benchmarks` -> 200/404 FastAPI JSON, `GET /api/jobs/worker/heartbeat` -> 405 FastAPI JSON `"Method Not Allowed"`, proving route registration without mutating telemetry). (b) Moved Step 0 read-only preflight over SSH stdin (`bash -s`) BEFORE remote tool sync. | `test_powershell_wrappers.ps1` (PS 5.1 AST + unit) | **FIXED & PASSED** |
| **AUD-04** | **MEDIUM** | `lib/deploy_helper.py` — `read_and_validate_manifest`, `update_manifest_atomic`, `_verify_stage_marker` | `read_and_validate_manifest` checked `0600` mode on `lstat` before `os.open` but not on `fstat(fd)`; `_verify_stage_marker` did not enforce `0700` mode on `STAGE_ROOT` or `fstat(fd)` mode/owner/size bounds; `update_manifest_atomic` did not validate `manifest_dir` before opening lockfile or validate `fstat(lock_fd)` regular file / owner / `fchmod(0600)`. | Enforced `fstat(fd)` mode (`0600`) & owner checks on manifest, stage marker, and lockfile; enforced `expected_mode=0o700` on `ctx.stage_root` in `_verify_stage_marker`. | `test_native_linux.py::test_02_strict_posix_permissions_0600_and_0700_enforced` | **FIXED & PASSED** |
| **AUD-05** | **MEDIUM** | `lib/deploy_helper.py` — `_validate_manifest_dict`, `safe_backup_dir` | When `WWW_ORIG_KIND=symlink`, `assert_contained(target, www_parent)` permitted `WWW_ORIG_TARGET == /var/www` itself (`WWW_PARENT`), which would archive unrelated sites/swap dirs. | Added strict inequality check (`canon_target != os.path.realpath(ctx.www_parent)`). | `test_security_unit.py::test_07_*` | **FIXED & PASSED** |
| **AUD-06** | **MEDIUM** | `bash/01_backup_and_manifest.sh`, `04_deploy_and_recover.sh`, `05_rollback.sh` | (a) `UNIT_BAK` (`cp -p` + `chmod 600`) and `DROPIN_BAK` (`sudo cp -p` + `chown` + `chmod 600`) had brief non-`0600` windows and did not validate `UNIT_FRAG` root. (b) `ln -sfn` onto `${WWW_ROOT}.tmp_*` / `.restore_tmp_*` could create a link inside a pre-existing directory if collided. | (a) Validated `UNIT_FRAG` against permitted systemd unit roots and switched to atomic `install -m 600` / `sudo install -m 600 -o uid -g gid`. (b) Checked collision before `ln -s` and cleaned up on error. | `test_native_linux.py::test_02_*`, `test_07_*` | **FIXED & PASSED** |
| **AUD-07** | **LOW** | `lib/deploy_helper.py` — `plan_systemd_dropin` | Single `os.write(fd, encoded)` without short-write loop or temp-file unlink on exception. | Added full write loop + cleanup-on-exception matching `_write_exclusive_json`. | `test_security_unit.py::test_26_*` | **FIXED & PASSED** |
| **AUD-08** | **LOW** | `bash/00_preflight.sh` | Previously required `lib/deploy_helper.py` on disk and did not report OS version, CPU/RAM/swap, Nginx config, `uv`, existing backups, or local `/api/health` + `/api/system`. | Enhanced `00_preflight.sh` to support zero-write standalone execution over SSH stdin (`bash -s`) while inspecting all Phase 7.3.3 items read-only. | `test_native_linux.py::test_07_*`, `test_security_unit.py::test_static_*` | **FIXED & PASSED** |

---

## 2. 20-Point Security Audit Checklist Verification

| # | Audit Domain | Result | Evidence |
|---|---|---|---|
| 1 | Manifest validation & duplicate-key rejection | **VERIFIED** | `object_pairs_hook=_no_duplicate_keys_hook`, exact 44-key schema, string-only values, metacharacter regex |
| 2 | NUL-delimited parsing | **VERIFIED** | `manifest-export-nul` (`KEY\0VALUE\0`) -> Bash `while IFS= read -r -d ''` + `case` whitelist + `printf -v`; zero `source`/`eval` |
| 3 | Path canonicalization | **VERIFIED** | `PathContext` pinned roots + `assert_contained` (`realpath` + `commonpath`) + exact manifest path matching |
| 4 | Symlink & hardlink handling | **VERIFIED** | Ancestor component `lstat` walk, `O_NOFOLLOW`, `dereference=False`, nested symlink rejection, tar symlink/hardlink rejection |
| 5 | TOCTOU vulnerabilities | **HARDENED** | Eliminated archive audit-to-extract TOCTOU (AUD-01) and manifest/marker `fstat` races (AUD-04); residual root-level shell pathname race documented in `KNOWN_LIMITATIONS.md` |
| 6 | File ownership & permissions | **VERIFIED** | Native Ubuntu 24.04 tests confirmed `0600` files, `0700` dirs, UID checks, and `install -m 600` (AUD-04, AUD-06) |
| 7 | Secure temporary-file handling | **VERIFIED** | `O_CREAT\|O_EXCL\|O_NOFOLLOW` + random 64-bit hex nonce + cleanup-on-error; PS randomized exclusive `%TEMP%` dir with `finally` cleanup |
| 8 | Backup integrity | **VERIFIED** | Pre-scan, `dereference=False`, post-write `audit_tar_archive`, SHA-256 + tree fingerprint, POSIX `os.link` no-clobber |
| 9 | Archive validation & extraction | **VERIFIED** | Single-FD pre-extraction audit (traversal, abs, symlink, hardlink, FIFO/dev, duplicate, prefix collision, bomb ceiling) + `O_CREAT\|O_EXCL\|O_NOFOLLOW` |
| 10 | Deployment state transitions | **VERIFIED** | Explicit `NOT_STARTED -> IN_PROGRESS -> COMPLETED -> RESTORED` + `DEPLOYMENT_STATUS` lifecycle |
| 11 | Durable state recording | **VERIFIED** | Exclusive temp write -> `os.fsync(fd)` -> validate -> `os.replace` under `fcntl.flock` -> `_fsync_dir` |
| 12 | Rollback behavior | **VERIFIED** | Single audited engine `05_rollback.sh`, reverse order, fingerprint checks, validated tar fallback, idempotent |
| 13 | systemd drop-in ownership | **VERIFIED** | `DROPIN_CREATED_BY_DEPLOY` + `DROPIN_DEPLOYED_SHA256` proof required before deletion; verbatim append preserves admin drop-ins |
| 14 | Nginx & frontend swaps | **VERIFIED** | Symlink (`mv -Tf`), real dir (`mv -T` + parked `.prev`), missing; `nginx -t` before reload; tested natively on Ubuntu 24.04 |
| 15 | Failure handling | **VERIFIED** | `set -euo pipefail`, no `reconcile_* \|\| true`, exit `1` on clean rollback, exit `2` on `FAILED_AMBIGUOUS` or recovery error |
| 16 | PowerShell quoting & arg injection | **VERIFIED** | `Assert-SafeHostSpec` blocks `-oProxyCommand=...`, `ConvertTo-PosixSingleQuoted` escapes quotes, strict TS/URL/reason regexes |
| 17 | SSH/SCP command construction | **VERIFIED** | `BatchMode=yes`, `IdentitiesOnly=yes`, `--` terminator before host, remote SHA-256 verification of uploaded scripts |
| 18 | Exit-code propagation | **VERIFIED** | Explicit `$LASTEXITCODE` check after every `ssh.exe`/`scp.exe`/`tar.exe`/`curl.exe`; throws on failure (never silent success) |
| 19 | Temporary-file cleanup | **VERIFIED** | Python `except` unlinks `.tmp.*` / `.upd.*`; PS `finally` removes randomized `%TEMP%` dir after containment check |
| 20 | Independent final-state verification | **VERIFIED** | `verify_final_restored_state` re-hashes `API_DIR`, `WWW_ROOT`, `DROPIN_FILE`; PS Layers 1–5 verify live Nginx/assets/API (AUD-03 fixed) |

---

## 3. Audit Gate Decision

**GATE STATUS: PASSED FOR PHASE 7.3.3 (READ-ONLY EC2 PREFLIGHT PROPOSAL).**  
Zero unresolved Critical or High security defects remain in the Phase 7.3.1 codebase. All remaining architectural constraints are explicitly documented in `KNOWN_LIMITATIONS.md`.
