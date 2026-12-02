# Phase 7.3.2 — Native Ubuntu 24.04 Linux Validation Report

**Date:** 2026-12-02  
**Environment:** WSL2 `Ubuntu-24.04` (`Ubuntu 24.04.5 LTS`, Linux kernel `6.18.58.1-microsoft-standard-WSL2`, Python `3.12.3`, GNU Bash & GNU coreutils on native ext4 `/tmp`)  
**Runner Script:** [run_linux_validation.sh](../../scripts/deploy/tests/run_linux_validation.sh)  
**Test Suites:** [test_security_unit.py](../../scripts/deploy/tests/test_security_unit.py) & [test_native_linux.py](../../scripts/deploy/tests/test_native_linux.py)

---

## 1. Execution Summary

| Check | Result | Count / Details | Runtime |
|---|---|---|---|
| `python3 -m py_compile lib/deploy_helper.py` | **PASSED** | 1/1 | <1 s |
| Native Ubuntu `bash -n` on `00`..`05*.sh` | **PASSED** | 6/6 | <1 s |
| `tests/test_security_unit.py` on Ubuntu 24.04 ext4 | **PASSED** | **24/24** (0 failed, 0 skipped) | 1.07 s |
| `tests/test_native_linux.py` on Ubuntu 24.04 ext4 | **PASSED** | **8/8** (0 failed, 0 skipped) | 24.75 s |
| `shellcheck` | **NOT RUN** | Not installed in WSL2 Ubuntu 24.04 (not installed per policy) | — |

---

## 2. Native Linux Kernel Primitives Verified

| Section 4.2 Requirement | Verification Test | Observed Result |
|---|---|---|
| `O_NOFOLLOW` & real POSIX symlinks | `test_security_unit.py::test_08_*`, `test_native_linux.py::test_03_*` | **PASSED** — real Linux kernel symlinks replacing manifest, ancestor `backup_root`, and nested file in `api/` all rejected with `SecurityError` |
| `O_CREAT \| O_EXCL` | `test_security_unit.py::test_09_*`, `test_10_*`, `test_native_linux.py::test_02_*` | **PASSED** — exclusive creation of staging dirs, temp JSON files, temp backups, and extracted files |
| `0600` file permissions | `test_native_linux.py::test_02_*` | **PASSED** — verified exact `0o600` on manifest, `api_*.tar.gz`, `www_*.tar.gz`, `unit.bak`, `dropin.bak`, `.deploy_stage_owner.json`; relaxing manifest to `0644` rejected immediately |
| `0700` directory permissions | `test_native_linux.py::test_02_*` | **PASSED** — verified exact `0o700` on `backup_root`, `manifest_dir`, `systemd_bak_dir`, `stage_root`; relaxing `manifest_dir` or `stage_root` to `0755` rejected immediately |
| `fcntl.flock` | `test_native_linux.py::test_05_*` | **PASSED** — two concurrent Linux child processes (`multiprocessing.Process`) updated distinct manifest keys simultaneously under `flock` with zero lost updates or corruption |
| `os.link` no-clobber publication | `test_native_linux.py::test_04_*` | **PASSED** — second `init_manifest_no_clobber` failed atomically (`EEXIST` -> `SecurityError`), preserving exact original inode (`st_ino`) |
| Directory `fsync` | `test_native_linux.py::test_04_*` | **PASSED** — `_fsync_dir` executed cleanly on Linux ext4 directory FD (`O_RDONLY\|O_DIRECTORY`) |
| Atomic rename (`mv -Tf` symlink web root) | `test_native_linux.py::test_07_*` | **PASSED** — full Steps 0–4 deploy + Step 5 rollback on `WWW_ORIG_KIND=symlink` atomically swapped symlink to `WWW_NEXT_DIR` and atomically restored it to original `releases/v1` target |
| Backup & fallback tar restore + admin drop-in | `test_native_linux.py::test_08_*` | **PASSED** — removed `API_PREV_DIR` & `WWW_PREV_DIR` after deploy; `05_rollback.sh` restored both via SHA-256-verified `safe-extract` and restored pre-existing admin drop-in with exact original `0640` permissions |
| Archive prefix collision regression | `test_native_linux.py::test_06_*` | **PASSED** — file `api/foo` + child `api/foo/bar.py` rejected pre-extraction with zero files written |

---

## 3. What Remains Untested Even After Native WSL2 Validation

- Live `systemd` daemon (`systemctl`, `systemd-analyze verify`) — WSL2 tests mocked daemon binaries while using real GNU coreutils (`mkdir`, `chmod`, `install`, `mv`, `ln`, `stat`, `readlink`, `tar`).
- Live `nginx` config reload & `/etc/nginx/sites-enabled` routing on EC2.
- Real `root` `sudoers` policy on EC2.
- Live OpenSSH/SCP transport and live EC2/Worker E2E (Phases 7.3.3–7.3.7).
