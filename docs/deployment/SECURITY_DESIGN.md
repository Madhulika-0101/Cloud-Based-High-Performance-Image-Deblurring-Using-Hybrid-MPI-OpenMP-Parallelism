# Phase 7.3.1 — Security Design & Threat Model

**Project:** Cloud-Based High-Performance Image Deblurring Using Hybrid MPI-OpenMP Parallelism  
**Scope:** Security architecture of the hardened Phase 7.3.1 deployment and rollback workflow (`phase7_3_1/`).

---

## 1. Threat Model & Trust Boundaries

### 1.1 Assets Protected
1. **Production API hub (`/home/ubuntu/Cloud-HPC-Image-Deblurring/src/api`)**: Lightweight FastAPI hub (`--workers 1`, no PyTorch/MPI/weights).
2. **Production frontend (`/var/www/cloud-hpc-deblur`)**: Static SPA served by Nginx (may be a real directory, symlink, or missing).
3. **Systemd service & drop-ins (`/etc/systemd/system/cloud-hpc-deblur.service*`)**: Root-owned service definitions and administrator-owned drop-ins.
4. **Backup archives & deployment manifests (`/home/ubuntu/backups/`)**: Recovery source of truth.
5. **Operator credentials**: Local SSH private key (`$KeyPath`) on Windows operator workstation.

### 1.2 Trust Boundaries
- **Operator Workstation (Windows PowerShell 5.1) -> EC2 Host (`ubuntu@13.238.195.73`):** Untrusted network boundary crossed exclusively via OpenSSH (`ssh.exe` / `scp.exe` with `BatchMode=yes`, `IdentitiesOnly=yes`). All uploaded tool scripts and helpers are SHA-256 verified remotely prior to execution.
- **Uploaded Archives (`api.tar.gz`, `dist.tar.gz`) -> Staging Filesystem (`/tmp/deploy_stage_<TS>`):** Archives are treated as untrusted until audited member-by-member BEFORE extraction (`audit_tar_archive`).
- **Manifest File (`deploy_<TS>.json`) -> Privileged Operations (`sudo`):** Treated as untrusted data. NEVER sourced or executed by Bash; strictly parsed and validated against schema, types, canonical paths, ownership, and permissions before any mutation.
- **Unprivileged `ubuntu` User -> Root (`sudo`):** Privileged operations are strictly minimized to `/var/www`, `/etc/systemd/system`, `systemctl`, `systemd-analyze`, and `nginx`.

### 1.3 Threats Addressed vs. Out of Scope
- **Addressed:** Arbitrary code execution via manifest `source`, Python heredoc injection, path traversal (`..`), intermediate/leaf symlink redirection, destructive `rm -rf` on shared `/tmp`, tar-slip / symlink / hardlink / FIFO / device / duplicate-entry / bomb archives, backup & manifest overwrite races, accidental deletion or overwriting of administrator-owned systemd drop-ins, out-of-band drift clobbering during rollback, SSH option injection in PowerShell wrappers.
- **Out of Scope / Cannot Be Prevented by Deployment Scripts Alone:**
  - Compromise of the `root` account or kernel on EC2.
  - Concurrent kernel-level rename/mount races by an active `root` attacker between Python checks and subsequent `sudo` CLI invocations.
  - Unauthenticated `/api/jobs/worker/*` HTTP endpoints (application-layer architecture, unchanged per project constraints).
  - Power loss, kernel panic, OOM kill, or `SIGKILL` (mitigated via durable fsynced state transitions and standalone `05_rollback.sh`, NOT prevented).

---

## 2. Manifest Schema & Non-Executable Contract (`deploy_<TS>.json`)

Phase 7.3.1 replaces shell-sourced `deploy_<TS>.env` with a non-executable JSON manifest (`deploy_<TS>.json`, mode `0600`, owned by deploying UID, parent directories `0700`):

- **Zero `source`, zero `eval`:** Bash scripts consume validated values through `deploy_helper.py manifest-export-nul` (`KEY\0VALUE\0`) read into an explicit `case`-whitelisted set of variables via `printf -v`.
- **Strict JSON parsing:** Custom `object_pairs_hook` rejects duplicate keys; schema checks reject missing keys, unknown keys, non-string types, control characters (`< 0x20`, `0x7f`), and shell metacharacters (`` ` ``, `$`, `;`, `|`, `&`, `<`, `>`).
- **Independent path pinning:** Every path field in the manifest (`APP_DIR`, `API_DIR`, `API_PREV_DIR`, `API_STAGE_DIR`, `API_TAR_BAK`, `WWW_ROOT`, `WWW_PREV_DIR`, `WWW_NEXT_DIR`, `WWW_STAGE_DIR`, `WWW_TAR_BAK`, `BACKUP_ROOT`, `SYSTEMD_BAK_DIR`, `STAGE_ROOT`, `DROPIN_DIR`, `DROPIN_FILE`, `DROPIN_BAK`) must match the exact canonical path derived from `PathContext(DEPLOY_TS)`. Tampering with any path causes immediate fail-closed rejection.
- **Ownership & integrity fields:** `OPERATION_ID` (32-hex nonce binding manifest <-> `.deploy_stage_owner.json`), `API_TAR_BAK_SHA256`, `WWW_TAR_BAK_SHA256`, `UNIT_BAK_SHA256`, `API_ORIG_FINGERPRINT`, `API_DEPLOYED_FINGERPRINT`, `WWW_ORIG_FINGERPRINT`, `WWW_DEPLOYED_FINGERPRINT`, `DROPIN_ORIG_SHA256`, `DROPIN_DEPLOYED_SHA256`, `DROPIN_CREATED_BY_DEPLOY`, `DROPIN_DIR_CREATED_BY_DEPLOY`, `STAGED_API_SHA256`, `STAGED_DIST_SHA256`, and `DEPLOYMENT_STATUS`.

---

## 3. Security-Sensitive Functions: Guarantees, Assumptions & Limitations

| Function / Mechanism | What It Protects Against | Assumptions | What It Cannot Guarantee |
|---|---|---|---|
| `assert_no_symlink_components` + `assert_contained` | `..` traversal, intermediate parent symlink redirection, escaping permitted roots | Root directory (`/` or `DEPLOY_TEST_ROOT`) is trusted | Protection against concurrent `root`-level mount/rename races after the check returns |
| `init_manifest_no_clobber` | Overwriting existing manifests, symlink races, partial/corrupt manifests on crash | Local POSIX filesystem supports `O_CREAT\|O_EXCL\|O_NOFOLLOW`, `os.link`, `fsync` | Protection against hardware/storage controller write-cache lies or root-level deletion |
| `update_manifest_atomic` | Torn writes, concurrent manifest mutation, unauthorized mutation of immutable fields | `fcntl.flock` respected by cooperative processes on Linux | Locking across NFSv3 without lockd (not applicable to local EBS volume) |
| `safe_backup_dir` | Overwriting existing backups, following nested symlinks (`tar -czhf` risk), archiving FIFOs/devices, partial temp artifacts | Source directory is local filesystem; top-level `WWW_ROOT` symlink (if used) points inside `/var/www` | Point-in-time snapshot consistency if live files are concurrently edited mid-tar |
| `prepare_stage_dir` | Blind `rm -rf "$STAGE_ROOT"` deleting unrelated `/tmp` data, symlink squatting, concurrent collisions | `/tmp` sticky bit is set on Linux; `OPERATION_ID` is unguessable 128-bit secret | Protection against a `root` user forging `.deploy_stage_owner.json` |
| `audit_tar_archive` + `safe_extract_archive` | Tar-slip (`..`), absolute paths, symlink/hardlink/FIFO/device members, duplicate entries, unexpected roots, tar bombs (>5000 members or >200 MiB), setuid/uid preservation | Standard gzip/tar format | Semantic safety of valid Python/JS application code inside legitimate files |
| `_check_unguarded_heavy_imports` | Accidentally shipping unguarded `torch`/`mpi4py`/`deblur_kernels`/`src.inference` imports onto lightweight EC2 while allowing intentional `try/except ImportError` guards | Static Python AST imports (not dynamic `importlib.import_module`) | Detection of obfuscated dynamic imports (`__import__("torch")`) |
| `plan_systemd_dropin` + `verify_systemd_effective_env` | Corrupting admin drop-ins via `shlex` rewriting, silent override by `UnsetEnvironment` / `EnvironmentFile` / later drop-in | Administrator drop-in is valid UTF-8 and not ending in `\` continuation | 100% behavioral equivalence with internal systemd C parser (mitigated by runtime `/api/system` check) |
| `reconcile_systemd_dropin` (`05_rollback.sh`) | Deleting or clobbering administrator-created or administrator-modified systemd drop-ins | Manifest `DROPIN_CREATED_BY_DEPLOY` and `DROPIN_DEPLOYED_SHA256` accurately recorded prior to install | Automatic resolution of externally modified drop-ins (intentionally halts as `FAILED_AMBIGUOUS`) |

---

## 4. Privileged Operations (`sudo`) Inventory

1. **Step 0 (`00_preflight.sh`):** NONE (strictly read-only).
2. **Step 1 (`01_backup_and_manifest.sh`):** `sudo cp -p` and `sudo chown` ONLY when `DROPIN_FILE` already exists (to read root-owned drop-in into `0600` user-owned backup).
3. **Step 2 (`02_stage_prepare.sh`):** NONE.
4. **Step 3 (`03_stage_validate.sh`):** NONE.
5. **Step 4 (`04_deploy_and_recover.sh`):**
   - `sudo python3 deploy_helper.py file-sha256 "$DROPIN_FILE"` (pre-check when `DROPIN_EXISTED=1`)
   - `sudo mkdir -m 755 "$DROPIN_DIR"` (only if newly created), `sudo install` drop-in, `sudo systemd-analyze verify`
   - `sudo systemctl daemon-reload`, `sudo systemctl restart "$UNIT_NAME"`
   - `sudo cp -a`, `sudo chown -R`, `sudo chmod`, `sudo ln -sfn` / `sudo mv -Tf` / `sudo mv -T` on `/var/www/cloud-hpc-deblur*`
   - `sudo nginx -t`, `sudo systemctl reload nginx`
6. **Step 5 (`05_rollback.sh`):** Same minimal set for restoring `/var/www`, verified drop-in restoration/removal, `nginx -t` + reload, `daemon-reload`, and service restart.

---

## 5. Manual Review Requirements Before Any Production Use

Before approving any live EC2 execution, a human operator MUST review:
1. Live output of Step 0 (`00_preflight.sh`) on EC2 (actual `WWW_ROOT_KIND`, existing drop-ins, `EnvironmentFiles`, `UnsetEnvironment`, venv packages, disk space).
2. `lib/deploy_helper.py` and all 6 Bash scripts in `phase7_3_1/bash/`.
3. `deploy_phase7_3_1.ps1` and `rollback_phase7_3_1.ps1`.
4. `docs/KNOWN_LIMITATIONS.md` and `docs/TEST_RESULTS.md` (confirming which Linux kernel behaviors are not verified on Windows).
