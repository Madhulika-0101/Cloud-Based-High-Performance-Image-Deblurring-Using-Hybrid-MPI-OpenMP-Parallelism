#!/usr/bin/env python3
"""
Phase 7.3.1 — Hardened Deployment Helper Library & CLI

Provides fail-closed, standard-library-only Python helpers for:
  - Canonical path validation, ancestor symlink checks, and root containment
  - Non-executable JSON manifest creation (no-clobber), strict schema validation,
    safe NUL-delimited export to Bash (zero eval/source), and atomic locked updates
  - Safe backup archive creation (dereference=False, exclusive temp files,
    atomic no-clobber publication, SHA-256 verification)
  - Safe staging directory preparation with ownership markers (no blind rm -rf)
  - Pre-extraction archive security auditing and exclusive safe extraction
  - Staged API/frontend artifact validation (AST guarded-import checks, py_compile)
  - Read-only systemd inspection, non-destructive drop-in planning, and best-effort
    effective environment verification with explicit limitation reporting

Design standard:
  - Standard library Python 3 only (no third-party packages required on EC2).
  - Fail closed on every validation ambiguity or filesystem anomaly.
  - Production roots are strictly pinned unless DEPLOY_ALLOW_TEST_ROOT=1 and
    DEPLOY_TEST_ROOT=<existing canonical directory> are both explicitly provided.
"""

from __future__ import annotations

import argparse
import ast
import datetime
import errno
import hashlib
import json
import os
import py_compile
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    import fcntl
except ImportError:  # Windows local test environment
    fcntl = None  # type: ignore[assignment]

MANIFEST_VERSION = "7.3.1"
DEPLOY_TS_RE = re.compile(r"^[0-9]{8}_[0-9]{6}$")
OP_ID_RE = re.compile(r"^[0-9a-f]{32}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
OCTAL_MODE_RE = re.compile(r"^[0-7]{3,4}$")
UINT_RE = re.compile(r"^[0-9]{1,10}$")
OWNER_RE = re.compile(r"^[0-9]{1,10}:[0-9]{1,10}$")
BOOL_STR_RE = re.compile(r"^[01]$")

# Disallowed shell metacharacters / control characters in manifest values
FORBIDDEN_VALUE_RE = re.compile(r"[\x00-\x1f\x7f`$;|&<>]")

VALID_STATES = frozenset({"NOT_STARTED", "IN_PROGRESS", "COMPLETED", "RESTORED"})
VALID_STATUSES = frozenset(
    {
        "INITIALIZED",
        "STAGED",
        "VALIDATED",
        "DEPLOYING",
        "DEPLOYED_UNVERIFIED",
        "VERIFIED",
        "ROLLING_BACK",
        "ROLLED_BACK",
        "FAILED_AMBIGUOUS",
    }
)
VALID_WWW_KINDS = frozenset({"dir", "symlink", "missing"})

MAX_MANIFEST_BYTES = 64 * 1024
MAX_ARCHIVE_MEMBERS = 5000
MAX_ARCHIVE_BYTES = 200 * 1024 * 1024  # 200 MiB uncompressed ceiling

REQUIRED_STAGED_API_FILES = (
    "__init__.py",
    "app.py",
    "dependencies.py",
    "job_manager.py",
    "schemas.py",
    "system_info.py",
    "routes/__init__.py",
    "routes/benchmarks.py",
    "routes/health.py",
    "routes/jobs.py",
    "routes/system.py",
)

REQUIRED_BACKUP_API_FILES = (
    "api/app.py",
    "api/routes/benchmarks.py",
    "api/routes/health.py",
    "api/routes/jobs.py",
    "api/routes/system.py",
)

HEAVY_MODULES = frozenset({"torch", "mpi4py", "deblur_kernels", "src.inference"})

SCHEMA_KEYS = frozenset(
    {
        "MANIFEST_VERSION",
        "DEPLOY_TS",
        "OPERATION_ID",
        "CREATED_AT_UTC",
        "DEPLOYMENT_STATUS",
        "APP_DIR",
        "API_DIR",
        "API_PREV_DIR",
        "API_STAGE_DIR",
        "API_TAR_BAK",
        "API_TAR_BAK_SHA256",
        "API_ORIG_FINGERPRINT",
        "API_DEPLOYED_FINGERPRINT",
        "WWW_ROOT",
        "WWW_PREV_DIR",
        "WWW_NEXT_DIR",
        "WWW_STAGE_DIR",
        "WWW_TAR_BAK",
        "WWW_TAR_BAK_SHA256",
        "WWW_ORIG_KIND",
        "WWW_ORIG_TARGET",
        "WWW_ORIG_MODE",
        "WWW_ORIG_OWNER",
        "WWW_ORIG_FINGERPRINT",
        "WWW_DEPLOYED_FINGERPRINT",
        "BACKUP_ROOT",
        "SYSTEMD_BAK_DIR",
        "STAGE_ROOT",
        "UNIT_NAME",
        "UNIT_BAK",
        "UNIT_BAK_SHA256",
        "DROPIN_DIR",
        "DROPIN_FILE",
        "DROPIN_BAK",
        "DROPIN_DIR_EXISTED",
        "DROPIN_EXISTED",
        "DROPIN_CREATED_BY_DEPLOY",
        "DROPIN_DIR_CREATED_BY_DEPLOY",
        "DROPIN_ORIG_MODE",
        "DROPIN_ORIG_UID",
        "DROPIN_ORIG_GID",
        "DROPIN_ORIG_SHA256",
        "DROPIN_DEPLOYED_SHA256",
        "STAGED_API_SHA256",
        "STAGED_DIST_SHA256",
        "STATE_SYSTEMD_DROPIN",
        "STATE_SYSTEMD_RELOAD",
        "STATE_API_SWAP",
        "STATE_API_RESTART",
        "STATE_FRONTEND_SWITCH",
        "STATE_NGINX_RELOAD",
    }
)

STATE_KEYS = (
    "STATE_SYSTEMD_DROPIN",
    "STATE_SYSTEMD_RELOAD",
    "STATE_API_SWAP",
    "STATE_API_RESTART",
    "STATE_FRONTEND_SWITCH",
    "STATE_NGINX_RELOAD",
)

UPDATABLE_KEYS = frozenset(
    set(STATE_KEYS)
    | {
        "DEPLOYMENT_STATUS",
        "API_DEPLOYED_FINGERPRINT",
        "WWW_DEPLOYED_FINGERPRINT",
        "DROPIN_CREATED_BY_DEPLOY",
        "DROPIN_DIR_CREATED_BY_DEPLOY",
        "DROPIN_DEPLOYED_SHA256",
        "STAGED_API_SHA256",
        "STAGED_DIST_SHA256",
    }
)

STAGE_MARKER_FILENAME = ".deploy_stage_owner.json"
O_NOFOLLOW_FLAG = getattr(os, "O_NOFOLLOW", 0)
O_BINARY_FLAG = getattr(os, "O_BINARY", 0)


class SecurityError(RuntimeError):
    """Fail-closed validation or security invariant violation."""


def _is_posix() -> bool:
    return os.name == "posix"


def _fsync_dir(dir_path: str) -> None:
    """Fsync directory metadata on POSIX filesystems (best-effort no-op on Windows)."""
    if not _is_posix():
        return
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    dfd = os.open(dir_path, flags)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def _publish_no_clobber(tmp_path: str, final_path: str) -> None:
    """
    Atomically publish `tmp_path` to `final_path` WITHOUT overwriting an existing file.

    - POSIX (Linux EC2): `os.link(tmp, final)` + `os.unlink(tmp)` fails atomically
      with FileExistsError (EEXIST) if `final_path` already exists.
    - Windows (local tests): `os.rename(tmp, final)` uses MoveFileW without
      REPLACE_EXISTING, failing atomically with FileExistsError if `final_path` exists.
    """
    if _is_posix():
        os.link(tmp_path, final_path)
        os.unlink(tmp_path)
    else:
        os.rename(tmp_path, final_path)


def validate_deploy_ts(deploy_ts: str) -> str:
    """Validate YYYYMMDD_HHMMSS deployment timestamp format and calendar validity."""
    if not isinstance(deploy_ts, str) or not DEPLOY_TS_RE.match(deploy_ts):
        raise SecurityError(f"Invalid DEPLOY_TS format: {deploy_ts!r}")
    try:
        datetime.datetime.strptime(deploy_ts, "%Y%m%d_%H%M%S")
    except ValueError as exc:
        raise SecurityError(f"Invalid DEPLOY_TS calendar value: {deploy_ts!r}") from exc
    return deploy_ts


def _norm_path(p: str) -> str:
    return os.path.normpath(os.path.abspath(p))


def _canonical_existing(p: str) -> str:
    return os.path.realpath(p)


def assert_contained(path: str, allowed_root: str, label: str = "path") -> str:
    """
    Verify that canonicalized `path` stays strictly inside canonicalized `allowed_root`.

    Protects against: path traversal (`..`) and symlink escapes out of permitted roots.
    Assumptions: allowed_root already exists and has been validated.
    Cannot guarantee: absence of concurrent kernel-level mount or rename races after return.
    """
    canon_root = os.path.realpath(allowed_root)
    canon_path = os.path.realpath(path)
    try:
        common = os.path.commonpath([canon_root, canon_path])
    except ValueError as exc:
        raise SecurityError(f"{label} escapes root {canon_root}: {path}") from exc
    if common != canon_root:
        raise SecurityError(f"{label} ({canon_path}) is outside permitted root ({canon_root})")
    return canon_path


def assert_no_symlink_components(
    path: str,
    stop_at: str,
    *,
    allow_leaf_symlink: bool = False,
    label: str = "path",
) -> None:
    """
    Walk every path component from `stop_at` down to `path` using lstat() and
    reject any symlink component.

    Protects against: intermediate parent directory symlink redirection attacks.
    Assumptions: `stop_at` is an already-trusted canonical root directory.
    Cannot guarantee: protection against TOCTOU renames by a concurrent root attacker
    between check and subsequent non-fd-relative shell commands.
    """
    abs_stop = os.path.realpath(stop_at)
    abs_path = os.path.abspath(path)
    try:
        rel = os.path.relpath(abs_path, abs_stop)
    except ValueError as exc:
        raise SecurityError(f"{label} ({abs_path}) not relative to root ({abs_stop})") from exc
    if rel == ".." or rel.startswith(".." + os.sep):
        raise SecurityError(f"{label} ({abs_path}) traverses above root ({abs_stop})")
    if rel == ".":
        return

    parts = Path(rel).parts
    cur = abs_stop
    for idx, part in enumerate(parts):
        if part in ("", ".", ".."):
            raise SecurityError(f"Unsafe path segment {part!r} in {label}: {path}")
        cur = os.path.join(cur, part)
        is_leaf = idx == len(parts) - 1
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            # Non-existent tail is allowed for destinations not yet created
            continue
        if stat.S_ISLNK(st.st_mode):
            if is_leaf and allow_leaf_symlink:
                continue
            raise SecurityError(f"Unexpected symlink component in {label}: {cur}")


def assert_owner_and_mode(
    path: str,
    *,
    expected_uid: Optional[int] = None,
    expected_mode: Optional[int] = None,
    must_be_dir: bool = False,
    must_be_file: bool = False,
    label: str = "path",
) -> os.stat_result:
    """
    Validate file type (rejecting symlinks), ownership, and permissions via lstat().

    On Windows (non-POSIX), UID and POSIX mode bits are not enforced by the kernel;
    file type and non-symlink invariants are still strictly enforced.
    """
    try:
        st = os.lstat(path)
    except FileNotFoundError as exc:
        raise SecurityError(f"{label} does not exist: {path}") from exc

    if stat.S_ISLNK(st.st_mode):
        raise SecurityError(f"{label} must not be a symlink: {path}")
    if must_be_dir and not stat.S_ISDIR(st.st_mode):
        raise SecurityError(f"{label} must be a regular directory: {path}")
    if must_be_file and not stat.S_ISREG(st.st_mode):
        raise SecurityError(f"{label} must be a regular file: {path}")

    if _is_posix():
        if expected_uid is not None and st.st_uid != expected_uid:
            raise SecurityError(
                f"{label} owned by uid {st.st_uid}, expected uid {expected_uid}: {path}"
            )
        if expected_mode is not None:
            actual_mode = stat.S_IMODE(st.st_mode)
            if actual_mode != expected_mode:
                raise SecurityError(
                    f"{label} mode is {oct(actual_mode)}, expected {oct(expected_mode)}: {path}"
                )
    return st


class PathContext:
    """
    Pinned operational path layout.

    Production mode pins every path to the documented EC2 layout.
    Test mode requires BOTH DEPLOY_ALLOW_TEST_ROOT=1 AND DEPLOY_TEST_ROOT=<dir>,
    mapping all paths strictly inside canonicalized DEPLOY_TEST_ROOT.
    """

    def __init__(self, deploy_ts: Optional[str] = None) -> None:
        allow_test = os.environ.get("DEPLOY_ALLOW_TEST_ROOT", "") == "1"
        test_root_env = os.environ.get("DEPLOY_TEST_ROOT", "").strip()

        if allow_test:
            if not test_root_env:
                raise SecurityError("DEPLOY_ALLOW_TEST_ROOT=1 requires DEPLOY_TEST_ROOT to be set")
            if not os.path.isdir(test_root_env) or os.path.islink(test_root_env):
                raise SecurityError(f"DEPLOY_TEST_ROOT must be an existing real directory: {test_root_env}")
            canon_root = os.path.realpath(test_root_env)
            if canon_root in ("/", "\\") or len(Path(canon_root).parts) <= 1:
                raise SecurityError(f"Refusing filesystem root as DEPLOY_TEST_ROOT: {canon_root}")
            self.root = canon_root
            self.test_mode = True
        else:
            if test_root_env:
                raise SecurityError("DEPLOY_TEST_ROOT is set without DEPLOY_ALLOW_TEST_ROOT=1")
            self.root = "/"
            self.test_mode = False

        def j(*parts: str) -> str:
            return os.path.normpath(os.path.join(self.root, *parts))

        self.home_dir = j("home", "ubuntu")
        self.app_dir = j("home", "ubuntu", "Cloud-HPC-Image-Deblurring")
        self.src_dir = j("home", "ubuntu", "Cloud-HPC-Image-Deblurring", "src")
        self.api_dir = j("home", "ubuntu", "Cloud-HPC-Image-Deblurring", "src", "api")
        self.www_parent = j("var", "www")
        self.www_root = j("var", "www", "cloud-hpc-deblur")
        self.backup_root = j("home", "ubuntu", "backups")
        self.manifest_dir = j("home", "ubuntu", "backups", "manifests")
        self.stage_base = j("tmp")
        self.systemd_dir = j("etc", "systemd", "system")
        self.unit_name = "cloud-hpc-deblur.service"
        self.dropin_dir = j("etc", "systemd", "system", f"{self.unit_name}.d")
        self.dropin_file = os.path.join(self.dropin_dir, "99-hpc-worker-mode.conf")

        self.deploy_ts: Optional[str] = None
        if deploy_ts is not None:
            ts = validate_deploy_ts(deploy_ts)
            self.deploy_ts = ts
            self.api_prev_dir = os.path.join(self.src_dir, f"api.prev_{ts}")
            self.www_prev_dir = os.path.join(self.www_parent, f"cloud-hpc-deblur.prev_{ts}")
            self.www_next_dir = os.path.join(self.www_parent, f"cloud-hpc-deblur.next_{ts}")
            self.stage_root = os.path.join(self.stage_base, f"deploy_stage_{ts}")
            self.api_stage_dir = os.path.join(self.stage_root, "api")
            self.www_stage_dir = os.path.join(self.stage_root, "dist")
            self.manifest_path = os.path.join(self.manifest_dir, f"deploy_{ts}.json")
            self.api_tar_bak = os.path.join(self.backup_root, f"api_{ts}.tar.gz")
            self.www_tar_bak = os.path.join(self.backup_root, f"www_{ts}.tar.gz")
            self.systemd_bak_dir = os.path.join(self.backup_root, f"systemd_{ts}")
            self.unit_bak = os.path.join(self.systemd_bak_dir, f"{self.unit_name}.bak")
            self.dropin_bak = os.path.join(self.systemd_bak_dir, "99-hpc-worker-mode.conf.bak")
            self.stage_marker_path = os.path.join(self.stage_root, STAGE_MARKER_FILENAME)

    def expected_manifest_paths(self) -> Dict[str, str]:
        assert self.deploy_ts is not None
        return {
            "APP_DIR": self.app_dir,
            "API_DIR": self.api_dir,
            "API_PREV_DIR": self.api_prev_dir,
            "API_STAGE_DIR": self.api_stage_dir,
            "API_TAR_BAK": self.api_tar_bak,
            "WWW_ROOT": self.www_root,
            "WWW_PREV_DIR": self.www_prev_dir,
            "WWW_NEXT_DIR": self.www_next_dir,
            "WWW_STAGE_DIR": self.www_stage_dir,
            "WWW_TAR_BAK": self.www_tar_bak,
            "BACKUP_ROOT": self.backup_root,
            "SYSTEMD_BAK_DIR": self.systemd_bak_dir,
            "STAGE_ROOT": self.stage_root,
            "DROPIN_DIR": self.dropin_dir,
            "DROPIN_FILE": self.dropin_file,
            "DROPIN_BAK": self.dropin_bak,
        }


# ==============================================================================
# Cryptographic Hashing & Tree Fingerprinting
# ==============================================================================


def file_sha256(path: str, *, allow_symlink: bool = False) -> str:
    """Compute SHA-256 of a regular file without following symlinks by default."""
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) and not allow_symlink:
        raise SecurityError(f"Refusing to hash symlink: {path}")
    flags = os.O_RDONLY | O_BINARY_FLAG | (0 if allow_symlink else O_NOFOLLOW_FLAG)
    fd = os.open(path, flags)
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise SecurityError(f"Refusing to hash non-regular file: {path}")
        h = hashlib.sha256()
        with os.fdopen(fd, "rb", closefd=False) as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()
    finally:
        os.close(fd)


def tree_fingerprint(root_dir: str, *, ignore_pycache: bool = True) -> str:
    """
    Compute a deterministic SHA-256 fingerprint of a directory tree without
    following nested symlinks. Ignores __pycache__ and *.pyc by default so
    Python runtime bytecode caching does not cause false ambiguity on rollback.
    """
    st = os.lstat(root_dir)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise SecurityError(f"tree_fingerprint requires a real directory: {root_dir}")

    canon_root = os.path.realpath(root_dir)
    h = hashlib.sha256()
    entries: List[Tuple[str, str, str]] = []

    for dirpath, dirnames, filenames in os.walk(canon_root, followlinks=False):
        if ignore_pycache:
            dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        else:
            dirnames.sort()
        filenames.sort()

        rel_dir = os.path.relpath(dirpath, canon_root).replace("\\", "/")
        if rel_dir != ".":
            entries.append((rel_dir, "D", ""))

        for name in filenames:
            if ignore_pycache and name.endswith(".pyc"):
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, canon_root).replace("\\", "/")
            lst = os.lstat(full)
            if stat.S_ISLNK(lst.st_mode):
                entries.append((rel, "L", os.readlink(full)))
            elif stat.S_ISREG(lst.st_mode):
                entries.append((rel, "F", file_sha256(full)))
            else:
                raise SecurityError(f"Unsupported special file in tree {root_dir}: {full}")

    for rel, kind, digest in sorted(entries):
        h.update(f"{kind}:{rel}:{digest}\n".encode("utf-8"))
    return h.hexdigest()


# ==============================================================================
# Strict JSON Manifest Parsing, Validation, Creation & Atomic Locked Updates
# ==============================================================================


def _no_duplicate_keys_hook(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    obj: Dict[str, Any] = {}
    for k, v in pairs:
        if k in obj:
            raise SecurityError(f"Duplicate manifest key detected: {k!r}")
        obj[k] = v
    return obj


def _validate_manifest_dict(data: Any, ctx: PathContext) -> Dict[str, str]:
    """
    Strictly validate manifest dictionary against Phase 7.3.1 schema.

    Protects against: missing/unknown/duplicate fields, wrong types, shell-injection
    metacharacters, path tampering/traversal, invalid states, inconsistent metadata.
    """
    if not isinstance(data, dict):
        raise SecurityError("Manifest root must be a JSON object")

    keys = set(data.keys())
    missing = SCHEMA_KEYS - keys
    extra = keys - SCHEMA_KEYS
    if missing:
        raise SecurityError(f"Manifest missing required key(s): {sorted(missing)}")
    if extra:
        raise SecurityError(f"Manifest contains unexpected key(s): {sorted(extra)}")

    out: Dict[str, str] = {}
    for k, v in data.items():
        if not isinstance(v, str):
            raise SecurityError(f"Manifest value for {k} must be a string, got {type(v).__name__}")
        if FORBIDDEN_VALUE_RE.search(v):
            raise SecurityError(f"Forbidden control character or shell metacharacter in {k}")
        out[k] = v

    if out["MANIFEST_VERSION"] != MANIFEST_VERSION:
        raise SecurityError(f"Unsupported MANIFEST_VERSION: {out['MANIFEST_VERSION']!r}")

    ts = validate_deploy_ts(out["DEPLOY_TS"])
    if ctx.deploy_ts is not None and ts != ctx.deploy_ts:
        raise SecurityError(f"Manifest DEPLOY_TS ({ts}) does not match expected ({ctx.deploy_ts})")

    if not OP_ID_RE.match(out["OPERATION_ID"]):
        raise SecurityError(f"Invalid OPERATION_ID: {out['OPERATION_ID']!r}")

    if out["DEPLOYMENT_STATUS"] not in VALID_STATUSES:
        raise SecurityError(f"Invalid DEPLOYMENT_STATUS: {out['DEPLOYMENT_STATUS']!r}")

    if out["UNIT_NAME"] != ctx.unit_name:
        raise SecurityError(f"Unexpected UNIT_NAME: {out['UNIT_NAME']!r}")

    # Every operational path must match the exact pinned canonical path
    expected_paths = ctx.expected_manifest_paths()
    for pkey, exp_val in expected_paths.items():
        actual_val = out[pkey]
        if _norm_path(actual_val) != _norm_path(exp_val):
            raise SecurityError(f"Manifest path tampering detected in {pkey}: {actual_val!r} != {exp_val!r}")
        if ".." in Path(actual_val).parts:
            raise SecurityError(f"Path traversal segment in manifest {pkey}: {actual_val!r}")

    # UNIT_BAK is either empty (if unit fragment wasn't found) or exact expected path
    if out["UNIT_BAK"] != "":
        if _norm_path(out["UNIT_BAK"]) != _norm_path(ctx.unit_bak):
            raise SecurityError(f"Manifest path tampering detected in UNIT_BAK: {out['UNIT_BAK']!r}")
        if not SHA256_RE.match(out["UNIT_BAK_SHA256"]):
            raise SecurityError("UNIT_BAK is set but UNIT_BAK_SHA256 is invalid")
    elif out["UNIT_BAK_SHA256"] != "":
        raise SecurityError("UNIT_BAK_SHA256 must be empty when UNIT_BAK is empty")

    # Validate WWW_ORIG_* fields
    kind = out["WWW_ORIG_KIND"]
    if kind not in VALID_WWW_KINDS:
        raise SecurityError(f"Invalid WWW_ORIG_KIND: {kind!r}")
    if kind == "symlink":
        target = out["WWW_ORIG_TARGET"]
        if not target or ".." in Path(target).parts:
            raise SecurityError(f"Invalid WWW_ORIG_TARGET for symlink: {target!r}")
        # Resolve relative target against www_parent and confirm STRICT containment in www_parent
        resolved_target = (
            os.path.join(ctx.www_parent, target) if not os.path.isabs(target) else target
        )
        canon_target = assert_contained(resolved_target, ctx.www_parent, label="WWW_ORIG_TARGET")
        if canon_target == os.path.realpath(ctx.www_parent):
            raise SecurityError(f"WWW_ORIG_TARGET must not point to WWW_PARENT itself: {target!r}")
    elif kind == "dir":
        if not OCTAL_MODE_RE.match(out["WWW_ORIG_MODE"]):
            raise SecurityError(f"Invalid WWW_ORIG_MODE: {out['WWW_ORIG_MODE']!r}")
        if not OWNER_RE.match(out["WWW_ORIG_OWNER"]):
            raise SecurityError(f"Invalid WWW_ORIG_OWNER: {out['WWW_ORIG_OWNER']!r}")
        if not SHA256_RE.match(out["WWW_TAR_BAK_SHA256"]):
            raise SecurityError("WWW_ORIG_KIND=dir requires valid WWW_TAR_BAK_SHA256")
        if not SHA256_RE.match(out["WWW_ORIG_FINGERPRINT"]):
            raise SecurityError("WWW_ORIG_KIND=dir requires valid WWW_ORIG_FINGERPRINT")
    else:  # missing
        if out["WWW_ORIG_TARGET"] != "":
            raise SecurityError("WWW_ORIG_TARGET must be empty when WWW_ORIG_KIND=missing")

    # Validate API backup hashes
    if not SHA256_RE.match(out["API_TAR_BAK_SHA256"]):
        raise SecurityError("API_TAR_BAK_SHA256 must be a valid 64-hex SHA-256")
    if not SHA256_RE.match(out["API_ORIG_FINGERPRINT"]):
        raise SecurityError("API_ORIG_FINGERPRINT must be a valid 64-hex SHA-256")

    # Optional SHA-256 fields (either empty or 64-hex)
    for opt_hash_key in (
        "API_DEPLOYED_FINGERPRINT",
        "WWW_TAR_BAK_SHA256",
        "WWW_ORIG_FINGERPRINT",
        "WWW_DEPLOYED_FINGERPRINT",
        "DROPIN_ORIG_SHA256",
        "DROPIN_DEPLOYED_SHA256",
        "STAGED_API_SHA256",
        "STAGED_DIST_SHA256",
    ):
        val = out[opt_hash_key]
        if val != "" and not SHA256_RE.match(val):
            raise SecurityError(f"Invalid SHA-256 format in {opt_hash_key}: {val!r}")

    # Validate boolean flag fields
    for bkey in (
        "DROPIN_DIR_EXISTED",
        "DROPIN_EXISTED",
        "DROPIN_CREATED_BY_DEPLOY",
        "DROPIN_DIR_CREATED_BY_DEPLOY",
    ):
        if not BOOL_STR_RE.match(out[bkey]):
            raise SecurityError(f"Invalid boolean flag {bkey}: {out[bkey]!r}")

    if out["DROPIN_EXISTED"] == "1":
        if not OCTAL_MODE_RE.match(out["DROPIN_ORIG_MODE"]):
            raise SecurityError(f"Invalid DROPIN_ORIG_MODE: {out['DROPIN_ORIG_MODE']!r}")
        if not UINT_RE.match(out["DROPIN_ORIG_UID"]) or not UINT_RE.match(out["DROPIN_ORIG_GID"]):
            raise SecurityError("Invalid DROPIN_ORIG_UID/GID")
        if not SHA256_RE.match(out["DROPIN_ORIG_SHA256"]):
            raise SecurityError("DROPIN_EXISTED=1 requires valid DROPIN_ORIG_SHA256")
        if out["DROPIN_CREATED_BY_DEPLOY"] == "1":
            raise SecurityError("Contradictory manifest: DROPIN_EXISTED=1 and DROPIN_CREATED_BY_DEPLOY=1")
    else:
        if out["DROPIN_ORIG_SHA256"] != "":
            raise SecurityError("DROPIN_ORIG_SHA256 must be empty when DROPIN_EXISTED=0")

    for skey in STATE_KEYS:
        if out[skey] not in VALID_STATES:
            raise SecurityError(f"Invalid state value for {skey}: {out[skey]!r}")

    return out


def read_and_validate_manifest(ctx: PathContext, manifest_path: Optional[str] = None) -> Dict[str, str]:
    """
    Open manifest safely (no symlinks, strict owner/mode/size, canonical containment)
    and validate against the strict schema.
    """
    mpath = manifest_path or ctx.manifest_path
    assert_no_symlink_components(mpath, ctx.root, allow_leaf_symlink=False, label="manifest_path")
    assert_contained(mpath, ctx.manifest_dir, label="manifest_path")

    uid = os.geteuid() if hasattr(os, "geteuid") else None
    assert_owner_and_mode(ctx.backup_root, expected_uid=uid, expected_mode=0o700, must_be_dir=True, label="backup_root")
    assert_owner_and_mode(ctx.manifest_dir, expected_uid=uid, expected_mode=0o700, must_be_dir=True, label="manifest_dir")
    st = assert_owner_and_mode(mpath, expected_uid=uid, expected_mode=0o600, must_be_file=True, label="manifest")
    if st.st_size <= 0 or st.st_size > MAX_MANIFEST_BYTES:
        raise SecurityError(f"Manifest size out of bounds ({st.st_size} bytes): {mpath}")

    flags = os.O_RDONLY | O_BINARY_FLAG | O_NOFOLLOW_FLAG
    fd = os.open(mpath, flags)
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise SecurityError(f"Manifest fd is not a regular file: {mpath}")
        if _is_posix():
            if uid is not None and fst.st_uid != uid:
                raise SecurityError(f"Manifest fd owner mismatch: {mpath}")
            if stat.S_IMODE(fst.st_mode) != 0o600:
                raise SecurityError(
                    f"Manifest fd mode is {oct(stat.S_IMODE(fst.st_mode))}, expected 0o600: {mpath}"
                )
        raw = os.read(fd, MAX_MANIFEST_BYTES + 1)
    finally:
        os.close(fd)

    if len(raw) > MAX_MANIFEST_BYTES:
        raise SecurityError(f"Manifest exceeded {MAX_MANIFEST_BYTES} bytes during read")

    try:
        text = raw.decode("utf-8")
        parsed = json.loads(text, object_pairs_hook=_no_duplicate_keys_hook)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SecurityError(f"Malformed JSON manifest {mpath}: {exc}") from exc

    return _validate_manifest_dict(parsed, ctx)


def _write_exclusive_json(tmp_path: str, payload: Dict[str, Any]) -> None:
    """Write JSON to a brand-new exclusive file with mode 0600 and fsync."""
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | O_BINARY_FLAG | O_NOFOLLOW_FLAG
    fd = os.open(tmp_path, flags, 0o600)
    try:
        if _is_posix():
            os.fchmod(fd, 0o600)
        view = memoryview(encoded)
        total = 0
        while total < len(encoded):
            written = os.write(fd, view[total:])
            if written <= 0:
                raise OSError("Short write while creating JSON file")
            total += written
        os.fsync(fd)
    except Exception:
        os.close(fd)
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    else:
        os.close(fd)


def init_manifest_no_clobber(ctx: PathContext, manifest_data: Dict[str, str]) -> Dict[str, str]:
    """
    Atomically publish a brand-new manifest WITHOUT overwriting an existing one.

    Uses: O_CREAT|O_EXCL|O_NOFOLLOW temp file (0600) -> validate temp file ->
    os.link(tmp, final) (fails with FileExistsError if manifest already exists) ->
    os.unlink(tmp) -> fsync(manifest_dir).
    """
    validated = _validate_manifest_dict(manifest_data, ctx)
    assert_no_symlink_components(ctx.manifest_path, ctx.root, label="manifest_path")
    assert_contained(ctx.manifest_path, ctx.manifest_dir, label="manifest_path")

    uid = os.geteuid() if hasattr(os, "geteuid") else None
    assert_owner_and_mode(ctx.manifest_dir, expected_uid=uid, expected_mode=0o700, must_be_dir=True, label="manifest_dir")

    nonce = secrets.token_hex(8)
    tmp_path = os.path.join(ctx.manifest_dir, f".deploy_{ctx.deploy_ts}.json.tmp.{nonce}")
    try:
        _write_exclusive_json(tmp_path, validated)
        # Re-read and validate temp file before publication
        read_and_validate_manifest(ctx, manifest_path=tmp_path)
        # Atomic no-clobber publication (fails with FileExistsError if final exists!)
        _publish_no_clobber(tmp_path, ctx.manifest_path)
        _fsync_dir(ctx.manifest_dir)
    except FileExistsError as exc:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise SecurityError(f"Refusing to overwrite existing manifest: {ctx.manifest_path}") from exc
    except Exception:
        try:
            if os.path.lexists(tmp_path):
                os.unlink(tmp_path)
        except OSError:
            pass
        raise

    return validated


def update_manifest_atomic(ctx: PathContext, updates: Dict[str, str]) -> Dict[str, str]:
    """
    Validate existing manifest, apply whitelisted field updates, validate the
    result, write to exclusive 0600 temp file, atomically replace manifest under
    flock, and fsync parent directory.
    """
    for k in updates:
        if k not in UPDATABLE_KEYS:
            raise SecurityError(f"Manifest field is immutable or unknown: {k!r}")

    uid = os.geteuid() if hasattr(os, "geteuid") else None
    assert_owner_and_mode(ctx.backup_root, expected_uid=uid, expected_mode=0o700, must_be_dir=True, label="backup_root")
    assert_owner_and_mode(ctx.manifest_dir, expected_uid=uid, expected_mode=0o700, must_be_dir=True, label="manifest_dir")

    lock_path = os.path.join(ctx.manifest_dir, f".deploy_{ctx.deploy_ts}.lock")
    assert_no_symlink_components(lock_path, ctx.root, label="manifest_lock")

    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | O_NOFOLLOW_FLAG, 0o600)
    try:
        lfst = os.fstat(lock_fd)
        if not stat.S_ISREG(lfst.st_mode):
            raise SecurityError(f"Manifest lock is not a regular file: {lock_path}")
        if _is_posix():
            if uid is not None and lfst.st_uid != uid:
                raise SecurityError(f"Manifest lock owned by unexpected uid {lfst.st_uid}: {lock_path}")
            os.fchmod(lock_fd, 0o600)
        if fcntl is not None:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)

        current = read_and_validate_manifest(ctx)
        updated = dict(current)
        updated.update(updates)
        validated = _validate_manifest_dict(updated, ctx)

        nonce = secrets.token_hex(8)
        tmp_path = os.path.join(ctx.manifest_dir, f".deploy_{ctx.deploy_ts}.json.upd.{nonce}")
        try:
            _write_exclusive_json(tmp_path, validated)
            read_and_validate_manifest(ctx, manifest_path=tmp_path)
            os.replace(tmp_path, ctx.manifest_path)
            _fsync_dir(ctx.manifest_dir)
        except Exception:
            try:
                if os.path.lexists(tmp_path):
                    os.unlink(tmp_path)
            except OSError:
                pass
            raise
        return validated
    finally:
        if fcntl is not None:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(lock_fd)


# ==============================================================================
# Archive Auditing, Safe Backup & Safe Extraction
# ==============================================================================


def _validate_archive_member_name(name: str, expected_root: str) -> str:
    """Validate and normalize a tar member path; reject traversal, abs paths, bad roots."""
    if not name or "\x00" in name or "\\" in name:
        raise SecurityError(f"Illegal characters in archive member name: {name!r}")
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in name):
        raise SecurityError(f"Control character in archive member name: {name!r}")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        raise SecurityError(f"Absolute or drive-prefixed archive member path: {name!r}")

    # Strip leading "./" only if clean relative prefix
    cleaned = name
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.rstrip("/")
    if not cleaned:
        raise SecurityError(f"Empty normalized archive member name from {name!r}")

    parts = cleaned.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise SecurityError(f"Unsafe path segment in archive member: {name!r}")
    if parts[0] != expected_root:
        raise SecurityError(
            f"Unexpected top-level archive directory {parts[0]!r} (expected {expected_root!r}) in {name!r}"
        )
    return "/".join(parts)


def _audit_tar_fileobj(
    raw_fileobj: Any,
    archive_label: str,
    expected_root: str,
    required_entries: Sequence[str] = (),
    expected_sha256: Optional[str] = None,
) -> Tuple[str, int]:
    """
    Validate gzip tar archive from an already-open regular file object BEFORE extraction.

    Rejects: symlinks, hardlinks, FIFOs, devices, special types, absolute paths,
    `..` traversal, duplicate members, file-vs-directory prefix collisions,
    unexpected top-level directories, empty archives, and archive bombs
    (>MAX_ARCHIVE_MEMBERS or >MAX_ARCHIVE_BYTES).
    """
    raw_fileobj.seek(0)
    h = hashlib.sha256()
    size_bytes = 0
    while True:
        chunk = raw_fileobj.read(65536)
        if not chunk:
            break
        size_bytes += len(chunk)
        h.update(chunk)
    if size_bytes <= 0:
        raise SecurityError(f"Archive is empty: {archive_label}")

    actual_sha = h.hexdigest()
    if expected_sha256 is not None and actual_sha != expected_sha256:
        raise SecurityError(
            f"Archive SHA-256 mismatch for {archive_label}: actual={actual_sha}, expected={expected_sha256}"
        )

    raw_fileobj.seek(0)
    seen: Dict[str, str] = {}  # norm_path -> "F" or "D"
    total_bytes = 0
    member_count = 0

    try:
        with tarfile.open(fileobj=raw_fileobj, mode="r:gz") as tf:
            members = tf.getmembers()
            if not members:
                raise SecurityError(f"Archive contains zero members: {archive_label}")
            if len(members) > MAX_ARCHIVE_MEMBERS:
                raise SecurityError(
                    f"Archive exceeds member limit ({len(members)} > {MAX_ARCHIVE_MEMBERS}): {archive_label}"
                )

            for m in members:
                member_count += 1
                if m.issym():
                    raise SecurityError(f"Archive contains forbidden symlink member: {m.name!r}")
                if m.islnk():
                    raise SecurityError(f"Archive contains forbidden hardlink member: {m.name!r}")
                if m.isfifo() or m.ischr() or m.isblk() or m.isdev():
                    raise SecurityError(f"Archive contains forbidden special file member: {m.name!r}")
                if not (m.isreg() or m.isdir()):
                    raise SecurityError(f"Archive contains unsupported member type {m.type!r}: {m.name!r}")

                norm = _validate_archive_member_name(m.name, expected_root)
                if norm in seen:
                    raise SecurityError(f"Duplicate archive member detected: {norm!r}")
                seen[norm] = "D" if m.isdir() else "F"

                if m.isreg():
                    if m.size < 0:
                        raise SecurityError(f"Negative member size in {m.name!r}")
                    total_bytes += m.size
                    if total_bytes > MAX_ARCHIVE_BYTES:
                        raise SecurityError(
                            f"Archive uncompressed size exceeds limit ({MAX_ARCHIVE_BYTES} bytes)"
                        )
    except SecurityError:
        raise
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise SecurityError(f"Corrupt or unreadable tar.gz archive {archive_label}: {exc}") from exc

    # Reject file-vs-directory prefix collisions (e.g. file 'api/a' and child 'api/a/b')
    for norm in seen:
        parts = norm.split("/")
        for depth in range(1, len(parts)):
            prefix = "/".join(parts[:depth])
            if seen.get(prefix) == "F":
                raise SecurityError(
                    f"Archive member prefix collision: {prefix!r} is a regular file but has child {norm!r}"
                )

    if expected_root not in seen and not any(n.startswith(expected_root + "/") for n in seen):
        raise SecurityError(f"Expected root directory {expected_root!r} missing in {archive_label}")

    for req in required_entries:
        req_norm = req.strip("/")
        if req_norm not in seen:
            raise SecurityError(f"Required archive entry missing: {req_norm!r} in {archive_label}")

    return actual_sha, member_count


def audit_tar_archive(
    archive_path: str,
    expected_root: str,
    required_entries: Sequence[str] = (),
    expected_sha256: Optional[str] = None,
) -> Tuple[str, int]:
    """Open archive with O_NOFOLLOW and audit all members before extraction."""
    st = os.lstat(archive_path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise SecurityError(f"Archive must be a regular non-symlink file: {archive_path}")
    fd = os.open(archive_path, os.O_RDONLY | O_BINARY_FLAG | O_NOFOLLOW_FLAG)
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise SecurityError(f"Archive fd is not a regular file: {archive_path}")
        with os.fdopen(fd, "rb", closefd=False) as raw_f:
            return _audit_tar_fileobj(
                raw_f,
                archive_path,
                expected_root,
                required_entries=required_entries,
                expected_sha256=expected_sha256,
            )
    finally:
        os.close(fd)


def safe_backup_dir(
    ctx: PathContext,
    src_dir: str,
    dest_tar: str,
    arc_root: str,
    *,
    allow_root_symlink: bool = False,
    required_entries: Sequence[str] = (),
) -> Dict[str, Any]:
    """
    Safely archive `src_dir` to `dest_tar` without following nested symlinks and
    without overwriting any existing archive.

    If `allow_root_symlink=True` and `src_dir` is a symlink (e.g. WWW_ROOT symlink),
    ONLY the top-level symlink is resolved (and verified to lie within allowed
    web root); nested symlinks inside the target tree are rejected.
    """
    assert_no_symlink_components(dest_tar, ctx.root, label="dest_tar")
    assert_contained(dest_tar, ctx.backup_root, label="dest_tar")

    if os.path.lexists(dest_tar):
        raise SecurityError(f"Backup collision: destination already exists: {dest_tar}")

    assert_no_symlink_components(
        src_dir, ctx.root, allow_leaf_symlink=allow_root_symlink, label="src_dir"
    )

    lst = os.lstat(src_dir)
    if stat.S_ISLNK(lst.st_mode):
        if not allow_root_symlink:
            raise SecurityError(f"Backup source must not be a symlink: {src_dir}")
        real_src = os.path.realpath(src_dir)
        assert_contained(real_src, ctx.www_parent, label="www_symlink_target")
        if real_src == os.path.realpath(ctx.www_parent):
            raise SecurityError(f"Symlink backup source must not point to WWW_PARENT itself: {src_dir}")
        if not os.path.isdir(real_src):
            raise SecurityError(f"Symlink backup source does not point to a directory: {src_dir}")
        walk_root = real_src
    elif stat.S_ISDIR(lst.st_mode):
        walk_root = os.path.realpath(src_dir)
    else:
        raise SecurityError(f"Backup source must be a directory: {src_dir}")

    # Pre-scan source tree: reject nested symlinks and special files
    file_items: List[Tuple[str, str, bool]] = []  # (abs_path, arcname, is_dir)
    file_items.append((walk_root, arc_root, True))

    for dirpath, dirnames, filenames in os.walk(walk_root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        for d in dirnames:
            full_d = os.path.join(dirpath, d)
            dst = os.lstat(full_d)
            if stat.S_ISLNK(dst.st_mode):
                raise SecurityError(f"Refusing to archive nested symlink directory: {full_d}")
            if not stat.S_ISDIR(dst.st_mode):
                raise SecurityError(f"Unexpected non-directory entry: {full_d}")
            rel_d = os.path.relpath(full_d, walk_root).replace("\\", "/")
            file_items.append((full_d, f"{arc_root}/{rel_d}", True))
        for fn in filenames:
            full_f = os.path.join(dirpath, fn)
            fst = os.lstat(full_f)
            if stat.S_ISLNK(fst.st_mode):
                raise SecurityError(f"Refusing to archive nested symlink file: {full_f}")
            if not stat.S_ISREG(fst.st_mode):
                raise SecurityError(f"Refusing to archive special file: {full_f}")
            rel_f = os.path.relpath(full_f, walk_root).replace("\\", "/")
            file_items.append((full_f, f"{arc_root}/{rel_f}", False))

    dest_dir = os.path.dirname(dest_tar)
    nonce = secrets.token_hex(8)
    tmp_tar = os.path.join(dest_dir, f".{os.path.basename(dest_tar)}.tmp.{nonce}")

    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | O_BINARY_FLAG | O_NOFOLLOW_FLAG
    fd = os.open(tmp_tar, flags, 0o600)
    try:
        if _is_posix():
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb", closefd=False) as raw_f:
            with tarfile.open(fileobj=raw_f, mode="w:gz", dereference=False) as tf:
                for full_p, arcname, is_dir in file_items:
                    if is_dir:
                        ti = tarfile.TarInfo(name=arcname)
                        ti.type = tarfile.DIRTYPE
                        ti.mode = stat.S_IMODE(os.lstat(full_p).st_mode) & 0o777
                        ti.mtime = int(os.lstat(full_p).st_mtime)
                        tf.addfile(ti)
                    else:
                        in_fd = os.open(full_p, os.O_RDONLY | O_BINARY_FLAG | O_NOFOLLOW_FLAG)
                        try:
                            fst = os.fstat(in_fd)
                            if not stat.S_ISREG(fst.st_mode):
                                raise SecurityError(f"File changed to non-regular during backup: {full_p}")
                            ti = tarfile.TarInfo(name=arcname)
                            ti.size = fst.st_size
                            ti.mode = stat.S_IMODE(fst.st_mode) & 0o777
                            ti.mtime = int(fst.st_mtime)
                            with os.fdopen(in_fd, "rb", closefd=False) as in_f:
                                tf.addfile(ti, fileobj=in_f)
                        finally:
                            os.close(in_fd)
            raw_f.flush()
            os.fsync(fd)
    except Exception:
        os.close(fd)
        try:
            os.unlink(tmp_tar)
        except OSError:
            pass
        raise
    else:
        os.close(fd)

    try:
        archive_sha, member_count = audit_tar_archive(
            tmp_tar, expected_root=arc_root, required_entries=required_entries
        )
        fingerprint = tree_fingerprint(walk_root)
        # Atomic no-clobber publication
        _publish_no_clobber(tmp_tar, dest_tar)
        _fsync_dir(dest_dir)
    except FileExistsError as exc:
        try:
            os.unlink(tmp_tar)
        except OSError:
            pass
        raise SecurityError(f"Backup collision during publication: {dest_tar}") from exc
    except Exception:
        try:
            if os.path.lexists(tmp_tar):
                os.unlink(tmp_tar)
        except OSError:
            pass
        raise

    return {
        "archive_path": dest_tar,
        "archive_sha256": archive_sha,
        "tree_fingerprint": fingerprint,
        "member_count": member_count,
    }


def _ensure_safe_subdirs(target_root: str, rel_dir_parts: Sequence[str]) -> None:
    """Create intermediate directories under target_root one segment at a time without following symlinks."""
    cur = target_root
    for seg in rel_dir_parts:
        cur = os.path.join(cur, seg)
        if not os.path.lexists(cur):
            os.mkdir(cur, 0o755)
        else:
            st = os.lstat(cur)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
                raise SecurityError(f"Unsafe intermediate path during extraction: {cur}")


def safe_extract_archive(
    archive_path: str,
    dest_parent: str,
    expected_root: str,
    *,
    required_entries: Sequence[str] = (),
    expected_sha256: Optional[str] = None,
    allowed_root: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Open archive ONCE (eliminating audit-to-extract TOCTOU), audit completely
    BEFORE writing any byte, then extract member-by-member from the SAME open FD
    into a brand-new exclusive directory without following symlinks or honoring
    tar uid/gid/special permission bits.
    """
    if allowed_root is not None:
        assert_no_symlink_components(dest_parent, allowed_root, label="dest_parent")
        assert_contained(dest_parent, allowed_root, label="dest_parent")

    st_dest = os.lstat(dest_parent)
    if stat.S_ISLNK(st_dest.st_mode) or not stat.S_ISDIR(st_dest.st_mode):
        raise SecurityError(f"Extraction destination must be a real directory: {dest_parent}")

    st_arc = os.lstat(archive_path)
    if stat.S_ISLNK(st_arc.st_mode) or not stat.S_ISREG(st_arc.st_mode):
        raise SecurityError(f"Archive must be a regular non-symlink file: {archive_path}")

    arc_fd = os.open(archive_path, os.O_RDONLY | O_BINARY_FLAG | O_NOFOLLOW_FLAG)
    try:
        arc_fst = os.fstat(arc_fd)
        if not stat.S_ISREG(arc_fst.st_mode):
            raise SecurityError(f"Archive fd is not a regular file: {archive_path}")

        with os.fdopen(arc_fd, "rb", closefd=False) as raw_arc:
            archive_sha, member_count = _audit_tar_fileobj(
                raw_arc,
                archive_path,
                expected_root=expected_root,
                required_entries=required_entries,
                expected_sha256=expected_sha256,
            )

            canon_dest = os.path.realpath(dest_parent)
            target_root = os.path.join(canon_dest, expected_root)
            if os.path.lexists(target_root):
                raise SecurityError(f"Extraction target already exists (refusing overwrite): {target_root}")

            created_root = False
            written_total = 0
            try:
                os.mkdir(target_root, 0o755)
                created_root = True

                raw_arc.seek(0)
                with tarfile.open(fileobj=raw_arc, mode="r:gz") as tf:
                    for m in tf.getmembers():
                        norm = _validate_archive_member_name(m.name, expected_root)
                        rel_parts = norm.split("/")
                        out_path = os.path.join(canon_dest, *rel_parts)

                        # Confirm containment strictly under target_root
                        canon_parent = os.path.realpath(os.path.dirname(out_path))
                        if os.path.commonpath([canon_dest, canon_parent]) != canon_dest:
                            raise SecurityError(f"Extraction parent escaped root: {out_path}")

                        if m.isdir():
                            if out_path == target_root:
                                continue
                            _ensure_safe_subdirs(target_root, rel_parts[1:])
                        elif m.isreg():
                            _ensure_safe_subdirs(target_root, rel_parts[1:-1])

                            src_stream = tf.extractfile(m)
                            if src_stream is None:
                                raise SecurityError(f"Unable to read regular member stream: {m.name!r}")

                            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | O_BINARY_FLAG | O_NOFOLLOW_FLAG
                            out_fd = os.open(out_path, flags, 0o644)
                            try:
                                if _is_posix():
                                    os.fchmod(out_fd, 0o644)
                                with os.fdopen(out_fd, "wb", closefd=False) as dst_f:
                                    while True:
                                        chunk = src_stream.read(65536)
                                        if not chunk:
                                            break
                                        written_total += len(chunk)
                                        if written_total > MAX_ARCHIVE_BYTES:
                                            raise SecurityError(
                                                f"Extracted bytes exceeded ceiling ({MAX_ARCHIVE_BYTES})"
                                            )
                                        dst_f.write(chunk)
                            finally:
                                os.close(out_fd)
                        else:
                            raise SecurityError(f"Unexpected member type during extraction: {m.name!r}")
            except Exception:
                if created_root and os.path.isdir(target_root) and not os.path.islink(target_root):
                    shutil.rmtree(target_root, ignore_errors=True)
                raise
    finally:
        os.close(arc_fd)

    fp = tree_fingerprint(target_root)
    return {
        "extracted_root": target_root,
        "archive_sha256": archive_sha,
        "tree_fingerprint": fp,
        "member_count": member_count,
        "bytes_written": written_total,
    }


# ==============================================================================
# Safe Staging Directory Preparation & Validation
# ==============================================================================


def _verify_stage_marker(ctx: PathContext, manifest: Dict[str, str]) -> Dict[str, Any]:
    """Validate `.deploy_stage_owner.json` inside STAGE_ROOT against the manifest."""
    assert_no_symlink_components(ctx.stage_marker_path, ctx.root, label="stage_marker")
    assert_contained(ctx.stage_marker_path, ctx.stage_root, label="stage_marker")

    uid = os.geteuid() if hasattr(os, "geteuid") else None
    assert_owner_and_mode(ctx.stage_root, expected_uid=uid, expected_mode=0o700, must_be_dir=True, label="stage_root")
    assert_owner_and_mode(
        ctx.stage_marker_path, expected_uid=uid, expected_mode=0o600, must_be_file=True, label="stage_marker"
    )

    fd = os.open(ctx.stage_marker_path, os.O_RDONLY | O_BINARY_FLAG | O_NOFOLLOW_FLAG)
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise SecurityError(f"Stage marker fd is not a regular file: {ctx.stage_marker_path}")
        if _is_posix():
            if uid is not None and fst.st_uid != uid:
                raise SecurityError(f"Stage marker fd owner mismatch: {ctx.stage_marker_path}")
            if stat.S_IMODE(fst.st_mode) != 0o600:
                raise SecurityError(f"Stage marker fd mode mismatch: {ctx.stage_marker_path}")
        raw = os.read(fd, 8193)
        if len(raw) > 8192:
            raise SecurityError("Staging ownership marker exceeded 8192 byte ceiling")
    finally:
        os.close(fd)

    try:
        marker = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicate_keys_hook)
    except Exception as exc:
        raise SecurityError(f"Corrupt staging ownership marker: {exc}") from exc

    if not isinstance(marker, dict):
        raise SecurityError("Staging marker must be a JSON object")
    if marker.get("DEPLOY_TS") != manifest["DEPLOY_TS"]:
        raise SecurityError("Staging marker DEPLOY_TS mismatch")
    if marker.get("OPERATION_ID") != manifest["OPERATION_ID"]:
        raise SecurityError("Staging marker OPERATION_ID mismatch (belongs to a different operation)")
    if _is_posix() and uid is not None and marker.get("CREATOR_UID") != str(uid):
        raise SecurityError("Staging marker CREATOR_UID mismatch")
    return marker


def _safe_clean_children(directory: str, allowed_root: str) -> None:
    """Remove children strictly inside `directory` without following symlinks."""
    assert_contained(directory, allowed_root, label="clean_dir")
    st = os.lstat(directory)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise SecurityError(f"Refusing to clean non-directory or symlink: {directory}")
    for entry in os.scandir(directory):
        entry_path = entry.path
        est = os.lstat(entry_path)
        if stat.S_ISLNK(est.st_mode) or not stat.S_ISDIR(est.st_mode):
            os.unlink(entry_path)
        else:
            shutil.rmtree(entry_path)


def prepare_stage_dir(ctx: PathContext, *, recover_incomplete: bool = False) -> Dict[str, Any]:
    """
    Create STAGE_ROOT exclusively with mode 0700 and bind it to the validated
    manifest via `.deploy_stage_owner.json`.

    Refuses any pre-existing STAGE_ROOT unless `recover_incomplete=True` AND
    the existing directory is proven to belong to the exact same incomplete
    operation (matching DEPLOY_TS, OPERATION_ID, owner UID, and all states NOT_STARTED).
    """
    manifest = read_and_validate_manifest(ctx)
    if any(manifest[k] != "NOT_STARTED" for k in STATE_KEYS):
        raise SecurityError("Refusing to prepare staging: deployment states are not all NOT_STARTED")

    assert_no_symlink_components(ctx.stage_base, ctx.root, label="stage_base")
    st_base = os.lstat(ctx.stage_base)
    if stat.S_ISLNK(st_base.st_mode) or not stat.S_ISDIR(st_base.st_mode):
        raise SecurityError(f"STAGE_BASE is not a real directory: {ctx.stage_base}")

    assert_no_symlink_components(ctx.stage_root, ctx.root, label="stage_root")
    assert_contained(ctx.stage_root, ctx.stage_base, label="stage_root")

    uid_str = str(os.geteuid()) if hasattr(os, "geteuid") else "0"
    marker_payload = {
        "MANIFEST_VERSION": MANIFEST_VERSION,
        "DEPLOY_TS": manifest["DEPLOY_TS"],
        "OPERATION_ID": manifest["OPERATION_ID"],
        "CREATOR_UID": uid_str,
        "CREATED_AT_UTC": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    if os.path.lexists(ctx.stage_root):
        if not recover_incomplete:
            raise SecurityError(
                f"Staging directory already exists (refusing automatic deletion): {ctx.stage_root}. "
                f"Pass --recover-incomplete only after verifying ownership."
            )
        # Strict proof required before cleaning existing staging directory
        _verify_stage_marker(ctx, manifest)
        if manifest["DEPLOYMENT_STATUS"] not in ("INITIALIZED", "STAGED", "VALIDATED"):
            raise SecurityError(
                f"Cannot recover staging in status {manifest['DEPLOYMENT_STATUS']!r}"
            )
        _safe_clean_children(ctx.stage_root, ctx.stage_base)
        _write_exclusive_json(ctx.stage_marker_path, marker_payload)
        update_manifest_atomic(ctx, {"DEPLOYMENT_STATUS": "STAGED"})
        return {"stage_root": ctx.stage_root, "recovered": True}

    try:
        os.mkdir(ctx.stage_root, 0o700)
    except FileExistsError as exc:
        raise SecurityError(f"Concurrent creation collision on staging dir: {ctx.stage_root}") from exc

    try:
        _write_exclusive_json(ctx.stage_marker_path, marker_payload)
        update_manifest_atomic(ctx, {"DEPLOYMENT_STATUS": "STAGED"})
    except Exception:
        try:
            _safe_clean_children(ctx.stage_root, ctx.stage_base)
            os.rmdir(ctx.stage_root)
        except OSError:
            pass
        raise

    return {"stage_root": ctx.stage_root, "recovered": False}


def _check_unguarded_heavy_imports(py_file: str) -> List[str]:
    """
    AST-verify that no Python file in staged src/api contains an unguarded
    import of torch, mpi4py, deblur_kernels, or src.inference.

    Permits imports enclosed inside a `try: ... except (ImportError|ModuleNotFoundError|Exception):`
    block (used intentionally by system_info.py, job_manager.py, and routes/jobs.py).
    """
    src = Path(py_file).read_text(encoding="utf-8")
    tree = ast.parse(src, filename=py_file)
    violations: List[str] = []

    def is_heavy(mod_name: Optional[str]) -> bool:
        if not mod_name:
            return False
        for heavy in HEAVY_MODULES:
            if mod_name == heavy or mod_name.startswith(heavy + "."):
                return True
        return False

    def catches_import_error(try_node: ast.Try) -> bool:
        for handler in try_node.handlers:
            if handler.type is None:
                return True
            if isinstance(handler.type, ast.Name) and handler.type.id in (
                "ImportError",
                "ModuleNotFoundError",
                "Exception",
            ):
                return True
            if isinstance(handler.type, ast.Tuple):
                for elt in handler.type.elts:
                    if isinstance(elt, ast.Name) and elt.id in (
                        "ImportError",
                        "ModuleNotFoundError",
                        "Exception",
                    ):
                        return True
        return False

    def visit(node: ast.AST, in_guarded_try: bool) -> None:
        if isinstance(node, ast.Try):
            guarded = in_guarded_try or catches_import_error(node)
            for child in node.body:
                visit(child, guarded)
            for handler in node.handlers:
                visit(handler, in_guarded_try)
            for child in node.orelse:
                visit(child, in_guarded_try)
            for child in node.finalbody:
                visit(child, in_guarded_try)
            return

        if isinstance(node, ast.Import):
            for alias in node.names:
                if is_heavy(alias.name) and not in_guarded_try:
                    violations.append(f"{py_file}:{node.lineno}: unguarded import {alias.name}")
            return

        if isinstance(node, ast.ImportFrom):
            if is_heavy(node.module) and not in_guarded_try:
                violations.append(f"{py_file}:{node.lineno}: unguarded from {node.module} import ...")
            return

        for child in ast.iter_child_nodes(node):
            visit(child, in_guarded_try)

    visit(tree, False)
    return violations


def validate_stage_artifacts(ctx: PathContext, *, remove_archives_after: bool = True) -> Dict[str, Any]:
    """
    Step 3 core validator:
      1. Validate manifest and staging ownership marker.
      2. Audit & safely extract api.tar.gz and dist.tar.gz BEFORE writing.
      3. Verify all 11 required API files, py_compile syntax, AST guarded imports.
      4. Verify dist/index.html, JS bundle presence, no localhost:8000 / 127.0.0.1:8000,
         and presence of required UI markers ('api_hub_only', 'Compute Worker').
      5. Persist STAGED_API_SHA256, STAGED_DIST_SHA256, DEPLOYMENT_STATUS=VALIDATED.
      6. ONLY AFTER all checks pass, optionally remove uploaded archives.
    """
    manifest = read_and_validate_manifest(ctx)
    _verify_stage_marker(ctx, manifest)

    api_tar = os.path.join(ctx.stage_root, "api.tar.gz")
    dist_tar = os.path.join(ctx.stage_root, "dist.tar.gz")
    for arc in (api_tar, dist_tar):
        assert_no_symlink_components(arc, ctx.root, label="staged_archive")
        assert_contained(arc, ctx.stage_root, label="staged_archive")
        assert_owner_and_mode(arc, must_be_file=True, label="staged_archive")

    api_res = safe_extract_archive(
        api_tar,
        ctx.stage_root,
        expected_root="api",
        required_entries=[f"api/{rel}" for rel in REQUIRED_STAGED_API_FILES],
        allowed_root=ctx.stage_base,
    )
    dist_res = safe_extract_archive(
        dist_tar,
        ctx.stage_root,
        expected_root="dist",
        required_entries=["dist/index.html"],
        allowed_root=ctx.stage_base,
    )

    # Validate staged API files: compile check + AST heavy-import guard check
    api_dir = api_res["extracted_root"]
    for rel in REQUIRED_STAGED_API_FILES:
        full = os.path.join(api_dir, *rel.split("/"))
        assert_owner_and_mode(full, must_be_file=True, label=f"staged_api:{rel}")

    with tempfile.TemporaryDirectory() as pyc_tmp:
        for dirpath, _, filenames in os.walk(api_dir, followlinks=False):
            for fn in sorted(filenames):
                if not fn.endswith(".py"):
                    continue
                py_path = os.path.join(dirpath, fn)
                cfile = os.path.join(pyc_tmp, hashlib.sha256(py_path.encode()).hexdigest() + ".pyc")
                try:
                    py_compile.compile(py_path, cfile=cfile, doraise=True)
                except py_compile.PyCompileError as exc:
                    raise SecurityError(f"Python syntax error in staged API: {exc}") from exc
                violations = _check_unguarded_heavy_imports(py_path)
                if violations:
                    raise SecurityError(
                        "Unguarded heavy dependency import(s) in staged API:\n" + "\n".join(violations)
                    )

    # Validate staged frontend dist
    dist_dir = dist_res["extracted_root"]
    assets_dir = os.path.join(dist_dir, "assets")
    if not os.path.isdir(assets_dir) or os.path.islink(assets_dir):
        raise SecurityError(f"Missing staged frontend assets directory: {assets_dir}")

    js_files = sorted(
        os.path.join(assets_dir, fn)
        for fn in os.listdir(assets_dir)
        if fn.endswith(".js") and os.path.isfile(os.path.join(assets_dir, fn)) and not os.path.islink(os.path.join(assets_dir, fn))
    )
    if not js_files:
        raise SecurityError(f"No .js bundles found in staged frontend assets: {assets_dir}")

    found_api_hub_only = False
    found_compute_worker = False
    bad_url_re = re.compile(r"localhost:8000|127\.0\.0\.1:8000")

    for js_path in js_files:
        content = Path(js_path).read_text(encoding="utf-8", errors="replace")
        if bad_url_re.search(content):
            raise SecurityError(f"Staged JS bundle contains hardcoded localhost/127.0.0.1:8000: {js_path}")
        if "api_hub_only" in content:
            found_api_hub_only = True
        if "Compute Worker" in content:
            found_compute_worker = True

    if not found_api_hub_only:
        raise SecurityError("Staged JS bundles missing required marker 'api_hub_only'")
    if not found_compute_worker:
        raise SecurityError("Staged JS bundles missing required marker 'Compute Worker'")

    # Update manifest BEFORE removing uploaded archives
    update_manifest_atomic(
        ctx,
        {
            "STAGED_API_SHA256": api_res["tree_fingerprint"],
            "STAGED_DIST_SHA256": dist_res["tree_fingerprint"],
            "DEPLOYMENT_STATUS": "VALIDATED",
        },
    )

    if remove_archives_after:
        os.unlink(api_tar)
        os.unlink(dist_tar)

    return {
        "staged_api_fingerprint": api_res["tree_fingerprint"],
        "staged_dist_fingerprint": dist_res["tree_fingerprint"],
        "js_bundle_count": len(js_files),
    }


# ==============================================================================
# Systemd Inspection, Non-Destructive Drop-in Planning & Best-Effort Verification
# ==============================================================================


def _parse_systemd_environment_property(env_str: str) -> List[Tuple[str, str]]:
    """
    Best-effort parser for `systemctl show -p Environment --value` output.

    LIMITATION (documented explicitly per Section 5.10):
      systemd's internal Environment= serializer uses C-style escaping and
      whitespace separation that is NOT 100% identical to POSIX `shlex`.
      This parser handles double-quoted tokens with C escapes and unquoted
      KEY=VALUE tokens, and fails closed on unmatched quotes. It does NOT
      reproduce full systemd specifier expansion (%i, %h) or manager-level
      DefaultEnvironment merging.
    """
    s = env_str.strip()
    if not s:
        return []

    tokens: List[str] = []
    i = 0
    n = len(s)
    while i < n:
        while i < n and s[i].isspace():
            i += 1
        if i >= n:
            break
        buf: List[str] = []
        in_quote: Optional[str] = None
        while i < n:
            ch = s[i]
            if in_quote:
                if ch == "\\" and in_quote == '"' and i + 1 < n:
                    nxt = s[i + 1]
                    esc_map = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"'}
                    buf.append(esc_map.get(nxt, nxt))
                    i += 2
                    continue
                if ch == in_quote:
                    in_quote = None
                    i += 1
                    continue
                buf.append(ch)
                i += 1
            else:
                if ch.isspace():
                    break
                if ch in ('"', "'"):
                    in_quote = ch
                    i += 1
                    continue
                if ch == "\\" and i + 1 < n:
                    buf.append(s[i + 1])
                    i += 2
                    continue
                buf.append(ch)
                i += 1
        if in_quote is not None:
            raise SecurityError(f"Unclosed quote in systemd Environment property: {env_str!r}")
        tokens.append("".join(buf))

    pairs: List[Tuple[str, str]] = []
    for tok in tokens:
        if "=" in tok:
            k, v = tok.split("=", 1)
            pairs.append((k, v))
    return pairs


def plan_systemd_dropin(
    ctx: PathContext,
    out_file: str,
    *,
    dropin_existed: bool,
    dropin_bak: str,
    dropin_orig_sha256: str,
) -> Dict[str, Any]:
    """
    Generate the drop-in file content WITHOUT rewriting existing administrator
    directives using `shlex`.

    - If drop-in did not exist: writes a minimal managed `[Service]` drop-in.
    - If drop-in already existed: verifies backup hash, preserves EVERY original
      byte verbatim, rejects hazardous trailing line-continuation or explicit
      UnsetEnvironment=HPC_WORKER_MODE, and appends a delimited `[Service]` block
      at the end (taking advantage of systemd's last-assignment-wins semantics).
    """
    assert_no_symlink_components(out_file, ctx.root, label="dropin_out_file")
    assert_contained(out_file, ctx.stage_root, label="dropin_out_file")

    ts = ctx.deploy_ts or "UNKNOWN"
    managed_block = (
        f"# BEGIN Cloud-HPC Phase 7.3.1 deployment ({ts})\n"
        f"[Service]\n"
        f'Environment="HPC_WORKER_MODE=1"\n'
        f"# END Cloud-HPC Phase 7.3.1 deployment ({ts})\n"
    )

    if not dropin_existed:
        content = managed_block
        action = "create"
    else:
        assert_no_symlink_components(dropin_bak, ctx.root, label="dropin_bak")
        assert_contained(dropin_bak, ctx.backup_root, label="dropin_bak")
        actual_bak_sha = file_sha256(dropin_bak)
        if actual_bak_sha != dropin_orig_sha256:
            raise SecurityError("Drop-in backup SHA-256 mismatch against manifest")
        orig_bytes = Path(dropin_bak).read_bytes()
        try:
            orig_text = orig_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SecurityError("Existing drop-in is not valid UTF-8; refusing to modify") from exc

        # Refuse if existing drop-in explicitly unsets HPC_WORKER_MODE or ends mid-continuation
        for line in orig_text.splitlines():
            s = line.strip()
            if s.startswith(("#", ";")):
                continue
            if re.match(r"^UnsetEnvironment\s*=.*\bHPC_WORKER_MODE\b", s):
                raise SecurityError(
                    "Existing drop-in contains UnsetEnvironment for HPC_WORKER_MODE; manual review required"
                )
        if orig_text.rstrip("\r\n").endswith("\\"):
            raise SecurityError(
                "Existing drop-in ends with a line continuation ('\\'); refusing to append"
            )

        sep = "" if (not orig_text or orig_text.endswith("\n")) else "\n"
        content = orig_text + sep + "\n" + managed_block
        action = "append_preserve"

    encoded = content.encode("utf-8")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | O_BINARY_FLAG | O_NOFOLLOW_FLAG
    fd = os.open(out_file, flags, 0o600)
    try:
        if _is_posix():
            os.fchmod(fd, 0o600)
        view = memoryview(encoded)
        total = 0
        while total < len(encoded):
            written = os.write(fd, view[total:])
            if written <= 0:
                raise OSError("Short write while writing planned drop-in")
            total += written
        os.fsync(fd)
    except Exception:
        os.close(fd)
        try:
            os.unlink(out_file)
        except OSError:
            pass
        raise
    else:
        os.close(fd)

    deployed_sha = hashlib.sha256(encoded).hexdigest()
    return {"action": action, "deployed_sha256": deployed_sha, "out_file": out_file}


def verify_systemd_effective_env(
    unit_name: str,
    dropin_file: str,
    *,
    env_str: str,
    env_files_str: str,
    unset_env_str: str,
    dropin_paths_str: str,
) -> Dict[str, Any]:
    """
    Verify systemd configuration after daemon-reload with fail-closed conflict checks:
      1. Reject if UnsetEnvironment contains HPC_WORKER_MODE.
      2. Reject if any drop-in listed in DropInPaths sorting lexicographically
         after basename(dropin_file) assigns or unsets HPC_WORKER_MODE.
      3. Inspect readable EnvironmentFiles for conflicting HPC_WORKER_MODE values
         (fail closed if an EnvironmentFile overrides HPC_WORKER_MODE != '1').
      4. Confirm best-effort parsed Environment property ends with HPC_WORKER_MODE=1.
    """
    unset_tokens = unset_env_str.split()
    for tok in unset_tokens:
        if tok == "HPC_WORKER_MODE" or tok.startswith("HPC_WORKER_MODE="):
            raise SecurityError(
                f"Unit {unit_name} UnsetEnvironment conflicts with HPC_WORKER_MODE: {unset_env_str!r}"
            )

    target_base = os.path.basename(dropin_file)
    dropin_paths = [p.strip() for p in dropin_paths_str.split() if p.strip()]
    for dp in dropin_paths:
        if os.path.basename(dp) > target_base and os.path.isfile(dp):
            txt = Path(dp).read_text(encoding="utf-8", errors="replace")
            for idx, line in enumerate(txt.splitlines(), 1):
                s = line.strip()
                if not s or s.startswith(("#", ";")):
                    continue
                if "HPC_WORKER_MODE" in s and re.match(
                    r"^(Environment|EnvironmentFile|UnsetEnvironment)\s*=", s
                ):
                    raise SecurityError(
                        f"Later drop-in {dp}:{idx} overrides/affects HPC_WORKER_MODE: {s}"
                    )

    pairs = _parse_systemd_environment_property(env_str)
    effective: Optional[str] = None
    for k, v in pairs:
        if k == "HPC_WORKER_MODE":
            effective = v

    # EnvironmentFile= is applied after Environment= in systemd execution order
    env_file_warnings: List[str] = []
    for raw in env_files_str.splitlines():
        raw = raw.strip()
        if not raw:
            continue
        path_part = raw.split(" (", 1)[0].strip()
        optional = path_part.startswith("-")
        if optional:
            path_part = path_part[1:]
        if not path_part:
            continue
        if not os.path.isfile(path_part):
            if not optional:
                env_file_warnings.append(f"Unreadable or missing EnvironmentFile: {path_part}")
            continue
        try:
            content = Path(path_part).read_text(encoding="utf-8", errors="replace")
        except OSError:
            raise SecurityError(
                f"Cannot read EnvironmentFile {path_part} to verify HPC_WORKER_MODE precedence"
            )
        for line in content.splitlines():
            s = line.strip()
            if not s or s.startswith(("#", ";")):
                continue
            if s.startswith("HPC_WORKER_MODE="):
                val = s.split("=", 1)[1].strip().strip("\"'")
                effective = val

    if effective != "1":
        raise SecurityError(
            f"Effective HPC_WORKER_MODE for {unit_name} is {effective!r}, expected '1'"
        )

    return {
        "unit_name": unit_name,
        "effective_hpc_worker_mode": effective,
        "warnings": env_file_warnings,
        "note": "Best-effort parser; runtime confirmation via /api/system is still required.",
    }


# ==============================================================================
# CLI Entrypoint
# ==============================================================================


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Phase 7.3.1 Hardened Deployment Helper")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("resolve-paths")
    sp.add_argument("--deploy-ts", required=False, default=None)

    sp = sub.add_parser("validate-ts")
    sp.add_argument("deploy_ts")

    sp = sub.add_parser("manifest-init")
    sp.add_argument("--deploy-ts", required=True)
    sp.add_argument("--www-orig-kind", required=True, choices=["dir", "symlink", "missing"])
    sp.add_argument("--www-orig-target", default="")
    sp.add_argument("--www-orig-mode", default="")
    sp.add_argument("--www-orig-owner", default="")
    sp.add_argument("--api-tar-sha256", required=True)
    sp.add_argument("--api-orig-fingerprint", required=True)
    sp.add_argument("--www-tar-sha256", default="")
    sp.add_argument("--www-orig-fingerprint", default="")
    sp.add_argument("--unit-bak", default="")
    sp.add_argument("--unit-bak-sha256", default="")
    sp.add_argument("--dropin-dir-existed", required=True, choices=["0", "1"])
    sp.add_argument("--dropin-existed", required=True, choices=["0", "1"])
    sp.add_argument("--dropin-orig-mode", default="644")
    sp.add_argument("--dropin-orig-uid", default="0")
    sp.add_argument("--dropin-orig-gid", default="0")
    sp.add_argument("--dropin-orig-sha256", default="")

    sp = sub.add_parser("manifest-validate")
    sp.add_argument("--deploy-ts", required=True)

    sp = sub.add_parser("manifest-export-nul")
    sp.add_argument("--deploy-ts", required=True)

    sp = sub.add_parser("manifest-update")
    sp.add_argument("--deploy-ts", required=True)
    sp.add_argument("--set", action="append", required=True, metavar="KEY=VALUE")

    sp = sub.add_parser("safe-backup")
    sp.add_argument("--deploy-ts", required=True)
    sp.add_argument("--src", required=True)
    sp.add_argument("--dest", required=True)
    sp.add_argument("--arc-root", required=True)
    sp.add_argument("--allow-root-symlink", action="store_true")
    sp.add_argument("--require", action="append", default=[])

    sp = sub.add_parser("safe-extract")
    sp.add_argument("--archive", required=True)
    sp.add_argument("--dest-parent", required=True)
    sp.add_argument("--expected-root", required=True)
    sp.add_argument("--expected-sha256", default=None)
    sp.add_argument("--allowed-root", default=None)
    sp.add_argument("--require", action="append", default=[])

    sp = sub.add_parser("stage-prepare")
    sp.add_argument("--deploy-ts", required=True)
    sp.add_argument("--recover-incomplete", action="store_true")

    sp = sub.add_parser("stage-validate")
    sp.add_argument("--deploy-ts", required=True)
    sp.add_argument("--keep-archives", action="store_true")

    sp = sub.add_parser("verify-stage-marker")
    sp.add_argument("--deploy-ts", required=True)

    sp = sub.add_parser("file-sha256")
    sp.add_argument("path")

    sp = sub.add_parser("tree-fingerprint")
    sp.add_argument("path")

    sp = sub.add_parser("systemd-plan-dropin")
    sp.add_argument("--deploy-ts", required=True)
    sp.add_argument("--out-file", required=True)

    sp = sub.add_parser("systemd-verify-effective")
    sp.add_argument("--unit-name", required=True)
    sp.add_argument("--dropin-file", required=True)
    sp.add_argument("--env-str", required=True)
    sp.add_argument("--env-files-str", default="")
    sp.add_argument("--unset-env-str", default="")
    sp.add_argument("--dropin-paths-str", default="")

    sp = sub.add_parser("systemd-inspect-env")
    sp.add_argument("--env-str", required=True)
    sp.add_argument("--unset-env-str", default="")
    sp.add_argument("--dropin-paths-str", default="")

    sp = sub.add_parser("check-paths")
    sp.add_argument("--deploy-ts", required=True)

    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.cmd == "validate-ts":
            print(validate_deploy_ts(args.deploy_ts))
            return 0

        if args.cmd == "resolve-paths":
            ctx = PathContext(args.deploy_ts)
            out = {
                "ROOT": ctx.root,
                "HOME_DIR": ctx.home_dir,
                "APP_DIR": ctx.app_dir,
                "SRC_DIR": ctx.src_dir,
                "API_DIR": ctx.api_dir,
                "WWW_PARENT": ctx.www_parent,
                "WWW_ROOT": ctx.www_root,
                "BACKUP_ROOT": ctx.backup_root,
                "MANIFEST_DIR": ctx.manifest_dir,
                "STAGE_BASE": ctx.stage_base,
                "SYSTEMD_DIR": ctx.systemd_dir,
                "UNIT_NAME": ctx.unit_name,
                "DROPIN_DIR": ctx.dropin_dir,
                "DROPIN_FILE": ctx.dropin_file,
            }
            if ctx.deploy_ts is not None:
                out.update(
                    {
                        "DEPLOY_TS": ctx.deploy_ts,
                        "API_PREV_DIR": ctx.api_prev_dir,
                        "WWW_PREV_DIR": ctx.www_prev_dir,
                        "WWW_NEXT_DIR": ctx.www_next_dir,
                        "STAGE_ROOT": ctx.stage_root,
                        "API_STAGE_DIR": ctx.api_stage_dir,
                        "WWW_STAGE_DIR": ctx.www_stage_dir,
                        "MANIFEST_PATH": ctx.manifest_path,
                        "API_TAR_BAK": ctx.api_tar_bak,
                        "WWW_TAR_BAK": ctx.www_tar_bak,
                        "SYSTEMD_BAK_DIR": ctx.systemd_bak_dir,
                        "UNIT_BAK": ctx.unit_bak,
                        "DROPIN_BAK": ctx.dropin_bak,
                    }
                )
            # NUL-delimited output for safe Bash consumption
            buf = sys.stdout.buffer
            for k, v in out.items():
                buf.write(k.encode("utf-8") + b"\x00" + v.encode("utf-8") + b"\x00")
            buf.flush()
            return 0

        if args.cmd == "check-paths":
            ctx = PathContext(args.deploy_ts)
            assert_no_symlink_components(ctx.api_dir, ctx.root, label="API_DIR")
            assert_owner_and_mode(ctx.api_dir, must_be_dir=True, label="API_DIR")
            assert_no_symlink_components(ctx.www_parent, ctx.root, label="WWW_PARENT")
            assert_no_symlink_components(ctx.www_root, ctx.root, allow_leaf_symlink=True, label="WWW_ROOT")
            assert_no_symlink_components(ctx.backup_root, ctx.root, label="BACKUP_ROOT")
            assert_no_symlink_components(ctx.manifest_dir, ctx.root, label="MANIFEST_DIR")
            assert_no_symlink_components(ctx.stage_base, ctx.root, label="STAGE_BASE")
            assert_no_symlink_components(ctx.dropin_dir, ctx.root, label="DROPIN_DIR")
            assert_no_symlink_components(ctx.dropin_file, ctx.root, label="DROPIN_FILE")
            print("OK")
            return 0

        if args.cmd == "manifest-init":
            ctx = PathContext(args.deploy_ts)
            op_id = secrets.token_hex(16)
            created_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            payload = {
                "MANIFEST_VERSION": MANIFEST_VERSION,
                "DEPLOY_TS": ctx.deploy_ts or "",
                "OPERATION_ID": op_id,
                "CREATED_AT_UTC": created_at,
                "DEPLOYMENT_STATUS": "INITIALIZED",
                "APP_DIR": ctx.app_dir,
                "API_DIR": ctx.api_dir,
                "API_PREV_DIR": ctx.api_prev_dir,
                "API_STAGE_DIR": ctx.api_stage_dir,
                "API_TAR_BAK": ctx.api_tar_bak,
                "API_TAR_BAK_SHA256": args.api_tar_sha256,
                "API_ORIG_FINGERPRINT": args.api_orig_fingerprint,
                "API_DEPLOYED_FINGERPRINT": "",
                "WWW_ROOT": ctx.www_root,
                "WWW_PREV_DIR": ctx.www_prev_dir,
                "WWW_NEXT_DIR": ctx.www_next_dir,
                "WWW_STAGE_DIR": ctx.www_stage_dir,
                "WWW_TAR_BAK": ctx.www_tar_bak,
                "WWW_TAR_BAK_SHA256": args.www_tar_sha256,
                "WWW_ORIG_KIND": args.www_orig_kind,
                "WWW_ORIG_TARGET": args.www_orig_target,
                "WWW_ORIG_MODE": args.www_orig_mode,
                "WWW_ORIG_OWNER": args.www_orig_owner,
                "WWW_ORIG_FINGERPRINT": args.www_orig_fingerprint,
                "WWW_DEPLOYED_FINGERPRINT": "",
                "BACKUP_ROOT": ctx.backup_root,
                "SYSTEMD_BAK_DIR": ctx.systemd_bak_dir,
                "STAGE_ROOT": ctx.stage_root,
                "UNIT_NAME": ctx.unit_name,
                "UNIT_BAK": args.unit_bak,
                "UNIT_BAK_SHA256": args.unit_bak_sha256,
                "DROPIN_DIR": ctx.dropin_dir,
                "DROPIN_FILE": ctx.dropin_file,
                "DROPIN_BAK": ctx.dropin_bak,
                "DROPIN_DIR_EXISTED": args.dropin_dir_existed,
                "DROPIN_EXISTED": args.dropin_existed,
                "DROPIN_CREATED_BY_DEPLOY": "0",
                "DROPIN_DIR_CREATED_BY_DEPLOY": "0",
                "DROPIN_ORIG_MODE": args.dropin_orig_mode,
                "DROPIN_ORIG_UID": args.dropin_orig_uid,
                "DROPIN_ORIG_GID": args.dropin_orig_gid,
                "DROPIN_ORIG_SHA256": args.dropin_orig_sha256,
                "DROPIN_DEPLOYED_SHA256": "",
                "STAGED_API_SHA256": "",
                "STAGED_DIST_SHA256": "",
                "STATE_SYSTEMD_DROPIN": "NOT_STARTED",
                "STATE_SYSTEMD_RELOAD": "NOT_STARTED",
                "STATE_API_SWAP": "NOT_STARTED",
                "STATE_API_RESTART": "NOT_STARTED",
                "STATE_FRONTEND_SWITCH": "NOT_STARTED",
                "STATE_NGINX_RELOAD": "NOT_STARTED",
            }
            init_manifest_no_clobber(ctx, payload)
            print(json.dumps({"manifest_path": ctx.manifest_path, "operation_id": op_id}))
            return 0

        if args.cmd == "manifest-validate":
            ctx = PathContext(args.deploy_ts)
            read_and_validate_manifest(ctx)
            print("OK")
            return 0

        if args.cmd == "manifest-export-nul":
            ctx = PathContext(args.deploy_ts)
            data = read_and_validate_manifest(ctx)
            buf = sys.stdout.buffer
            for k in sorted(data.keys()):
                buf.write(k.encode("utf-8") + b"\x00" + data[k].encode("utf-8") + b"\x00")
            buf.flush()
            return 0

        if args.cmd == "manifest-update":
            ctx = PathContext(args.deploy_ts)
            upd: Dict[str, str] = {}
            for item in args.set:
                if "=" not in item:
                    raise SecurityError(f"Expected KEY=VALUE for --set, got {item!r}")
                k, v = item.split("=", 1)
                upd[k] = v
            update_manifest_atomic(ctx, upd)
            print("OK")
            return 0

        if args.cmd == "safe-backup":
            ctx = PathContext(args.deploy_ts)
            res = safe_backup_dir(
                ctx,
                args.src,
                args.dest,
                args.arc_root,
                allow_root_symlink=args.allow_root_symlink,
                required_entries=args.require,
            )
            print(json.dumps(res))
            return 0

        if args.cmd == "safe-extract":
            res = safe_extract_archive(
                args.archive,
                args.dest_parent,
                args.expected_root,
                required_entries=args.require,
                expected_sha256=args.expected_sha256,
                allowed_root=args.allowed_root,
            )
            print(json.dumps(res))
            return 0

        if args.cmd == "stage-prepare":
            ctx = PathContext(args.deploy_ts)
            res = prepare_stage_dir(ctx, recover_incomplete=args.recover_incomplete)
            print(json.dumps(res))
            return 0

        if args.cmd == "stage-validate":
            ctx = PathContext(args.deploy_ts)
            res = validate_stage_artifacts(ctx, remove_archives_after=not args.keep_archives)
            print(json.dumps(res))
            return 0

        if args.cmd == "verify-stage-marker":
            ctx = PathContext(args.deploy_ts)
            m = read_and_validate_manifest(ctx)
            marker = _verify_stage_marker(ctx, m)
            print(json.dumps(marker))
            return 0

        if args.cmd == "file-sha256":
            print(file_sha256(args.path))
            return 0

        if args.cmd == "tree-fingerprint":
            print(tree_fingerprint(args.path))
            return 0

        if args.cmd == "systemd-plan-dropin":
            ctx = PathContext(args.deploy_ts)
            m = read_and_validate_manifest(ctx)
            res = plan_systemd_dropin(
                ctx,
                args.out_file,
                dropin_existed=(m["DROPIN_EXISTED"] == "1"),
                dropin_bak=m["DROPIN_BAK"],
                dropin_orig_sha256=m["DROPIN_ORIG_SHA256"],
            )
            print(json.dumps(res))
            return 0

        if args.cmd == "systemd-verify-effective":
            res = verify_systemd_effective_env(
                args.unit_name,
                args.dropin_file,
                env_str=args.env_str,
                env_files_str=args.env_files_str,
                unset_env_str=args.unset_env_str,
                dropin_paths_str=args.dropin_paths_str,
            )
            print(json.dumps(res))
            return 0

        if args.cmd == "systemd-inspect-env":
            pairs = _parse_systemd_environment_property(args.env_str)
            vals = [v for k, v in pairs if k == "HPC_WORKER_MODE"]
            print(
                "Effective Environment HPC_WORKER_MODE (best-effort diagnostic):",
                repr(vals[-1]) if vals else "UNSET",
            )
            if "HPC_WORKER_MODE" in args.unset_env_str.split():
                print("WARNING: UnsetEnvironment contains HPC_WORKER_MODE!")
            for dp in [p.strip() for p in args.dropin_paths_str.split() if p.strip()]:
                if os.path.isfile(dp):
                    for idx, line in enumerate(Path(dp).read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                        if "HPC_WORKER_MODE" in line:
                            print(f"Drop-in {dp}:{idx}: {line.rstrip()}")
            return 0

    except (SecurityError, OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
