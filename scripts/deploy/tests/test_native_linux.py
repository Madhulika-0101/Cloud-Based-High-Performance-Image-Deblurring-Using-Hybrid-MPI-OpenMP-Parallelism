#!/usr/bin/env python3
"""
Phase 7.3.2 — Native Ubuntu 24.04 Linux Kernel Security & Workflow Test Suite

MUST run on a real POSIX/Linux kernel (e.g. Ubuntu 24.04 WSL2) using a native
Linux ext4 filesystem under `/tmp` (NOT `/mnt/c` DrvFs!).

Exercises native kernel guarantees that cannot be verified on Windows:
  - O_NOFOLLOW kernel symlink rejection (leaf & ancestor symlinks)
  - O_CREAT | O_EXCL exclusive file/directory creation
  - Strict 0600 file permissions & 0700 directory permissions enforcement
  - fcntl.flock real cross-process manifest locking concurrency
  - Real POSIX os.link + os.unlink atomic no-clobber publication (inode preserved)
  - Real directory fsync on Linux ext4
  - Archive file-vs-directory prefix collision rejection pre-extraction
  - Real POSIX symlink web-root (WWW_ORIG_KIND=symlink) atomic mv -Tf deploy + rollback
  - Fallback tar extraction & tree-fingerprint under 0700 temp restore dir
  - Real Ubuntu 24.04 Bash execution of ALL 6 scripts using real GNU coreutils
    (real mkdir -m 700, chmod, install, mv -T, mv -Tf, ln -s, stat -c '%a', readlink)
"""

from __future__ import annotations

import io
import json
import multiprocessing
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

assert os.name == "posix", "test_native_linux.py must run on native Linux/POSIX"

PHASE_DIR = Path(__file__).resolve().parent.parent
LIB_DIR = PHASE_DIR / "lib"
BASH_DIR = PHASE_DIR / "bash"

sys.path.insert(0, str(LIB_DIR))
import deploy_helper as dh  # noqa: E402

TS = "20261202_160000"


def _make_tar_gz(dest: Path, entries: list[tuple[str, bytes | None, int, str | None]]) -> None:
    with tarfile.open(dest, "w:gz") as tf:
        for name, data, ttype, linkname in entries:
            ti = tarfile.TarInfo(name=name)
            ti.type = ttype
            if linkname is not None:
                ti.linkname = linkname
            if ttype == tarfile.REGTYPE:
                payload = data or b""
                ti.size = len(payload)
                tf.addfile(ti, io.BytesIO(payload))
            else:
                ti.size = 0
                tf.addfile(ti)


def _worker_manifest_update(root_str: str, key: str, value: str, q: multiprocessing.Queue) -> None:
    try:
        os.environ["DEPLOY_ALLOW_TEST_ROOT"] = "1"
        os.environ["DEPLOY_TEST_ROOT"] = root_str
        ctx = dh.PathContext(TS)
        dh.update_manifest_atomic(ctx, {key: value})
        q.put(("ok", key))
    except Exception as exc:
        q.put(("err", repr(exc)))


class LinuxNativeHarness:
    """Isolated ext4 /tmp fake EC2 host using REAL GNU coreutils on Ubuntu 24.04."""

    def __init__(self, www_kind: str = "dir", dropin_existed: bool = False) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="phase732_linux_", dir="/tmp")
        self.root = Path(self._tmp.name).resolve()
        self.mock_bin = self.root / "_mock_bin"
        self.mock_state = self.root / "_mock_state"
        self.mock_bin.mkdir(mode=0o755)
        self.mock_state.mkdir(mode=0o755)

        self.home_dir = self.root / "home" / "ubuntu"
        self.app_dir = self.home_dir / "Cloud-HPC-Image-Deblurring"
        self.api_dir = self.app_dir / "src" / "api"
        self.www_parent = self.root / "var" / "www"
        self.www_root = self.www_parent / "cloud-hpc-deblur"
        self.backup_root = self.home_dir / "backups"
        self.manifest_dir = self.backup_root / "manifests"
        self.stage_base = self.root / "tmp"
        self.systemd_dir = self.root / "etc" / "systemd" / "system"
        self.dropin_dir = self.systemd_dir / "cloud-hpc-deblur.service.d"
        self.dropin_file = self.dropin_dir / "99-hpc-worker-mode.conf"
        self.unit_file = self.systemd_dir / "cloud-hpc-deblur.service"

        (self.api_dir / "routes").mkdir(parents=True)
        (self.api_dir / "__init__.py").write_text("", encoding="utf-8")
        (self.api_dir / "app.py").write_text("OLD_API = True\n", encoding="utf-8")
        for r in ("__init__.py", "benchmarks.py", "health.py", "jobs.py", "system.py"):
            (self.api_dir / "routes" / r).write_text(f"# old {r}\n", encoding="utf-8")

        self.www_parent.mkdir(parents=True)
        self.orig_symlink_target: Path | None = None
        if www_kind == "dir":
            self.www_root.mkdir(mode=0o755)
            (self.www_root / "index.html").write_text("<html>OLD_DIR_UI</html>\n", encoding="utf-8")
        elif www_kind == "symlink":
            rel_v1 = self.www_parent / "releases" / "v1"
            rel_v1.mkdir(parents=True)
            (rel_v1 / "index.html").write_text("<html>OLD_SYMLINK_UI</html>\n", encoding="utf-8")
            os.symlink(str(rel_v1), str(self.www_root))
            self.orig_symlink_target = rel_v1
        elif www_kind == "missing":
            pass

        self.stage_base.mkdir(parents=True, mode=0o1777)
        self.systemd_dir.mkdir(parents=True)
        self.unit_file.write_text("[Service]\nEnvironment=OMP_NUM_THREADS=4\n", encoding="utf-8")

        if dropin_existed:
            self.dropin_dir.mkdir(parents=True, mode=0o755)
            self.dropin_file.write_text(
                '[Service]\nTimeoutStartSec=30\nEnvironment="CUSTOM_ADMIN=keep_me"\n',
                encoding="utf-8",
            )
            os.chmod(self.dropin_file, 0o640)

        # Minimal git repo so real git works in Step 0
        subprocess.run(["git", "init", "-q", str(self.app_dir)], check=True)
        subprocess.run(["git", "-C", str(self.app_dir), "config", "user.email", "test@local"], check=True)
        subprocess.run(["git", "-C", str(self.app_dir), "config", "user.name", "Test"], check=True)
        subprocess.run(["git", "-C", str(self.app_dir), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.app_dir), "commit", "-q", "-m", "init"], check=True)

        self._install_service_mocks()

    def close(self) -> None:
        self._tmp.cleanup()

    def _write_shim(self, name: str, body: str) -> None:
        p = self.mock_bin / name
        p.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + body.lstrip("\n"), encoding="utf-8")
        os.chmod(p, 0o755)

    def _install_service_mocks(self) -> None:
        st = str(self.mock_state)
        unit_p = str(self.unit_file)
        dropin_p = str(self.dropin_file)
        uid = os.geteuid()
        gid = os.getegid()

        # Mock ONLY privileged/daemon boundaries (NOT mkdir, chmod, mv, ln, stat, readlink, tar!)
        # sudo strips sudo and runs command as current unprivileged user;
        # chown & install -o/-g map uid 0 to current uid/gid so unprivileged Linux tests succeed.
        self._write_shim("sudo", 'exec "$@"\n')
        self._write_shim("chown", "exit 0\n")
        self._write_shim(
            "install",
            f"""
args=()
while [ "$#" -gt 0 ]; do
    case "$1" in
        -o) args+=("-o" "{uid}"); shift 2 ;;
        -g) args+=("-g" "{gid}"); shift 2 ;;
        *) args+=("$1"); shift ;;
    esac
done
exec /usr/bin/install "${{args[@]}}"
""",
        )
        self._write_shim(
            "systemd-analyze",
            f"""
if [ -f "{st}/fail_systemd_verify" ]; then exit 1; fi
exit 0
""",
        )
        self._write_shim(
            "nginx",
            f"""
if [ -f "{st}/fail_nginx_test" ]; then exit 1; fi
exit 0
""",
        )
        self._write_shim(
            "systemctl",
            f"""
cmd="${{1:-}}"
case "$cmd" in
    is-active) echo "active" ;;
    cat)
        cat "{unit_p}"
        if [ -f "{dropin_p}" ]; then cat "{dropin_p}"; fi
        ;;
    show)
        if [[ "$*" == *"FragmentPath"* ]] && [[ "$*" == *"--value"* ]]; then echo "{unit_p}"
        elif [[ "$*" == *"EnvironmentFiles"* ]] && [[ "$*" == *"--value"* ]]; then echo ""
        elif [[ "$*" == *"UnsetEnvironment"* ]] && [[ "$*" == *"--value"* ]]; then echo ""
        elif [[ "$*" == *"DropInPaths"* ]] && [[ "$*" == *"--value"* ]]; then
            [ -f "{dropin_p}" ] && echo "{dropin_p}" || echo ""
        elif [[ "$*" == *"Environment"* ]] && [[ "$*" == *"--value"* ]]; then
            if [ -f "{dropin_p}" ] && grep -q 'HPC_WORKER_MODE=1' "{dropin_p}"; then
                echo 'OMP_NUM_THREADS=4 HPC_WORKER_MODE=1'
            else
                echo 'OMP_NUM_THREADS=4'
            fi
        else
            echo "LoadState=loaded"
            echo "ActiveState=active"
        fi
        ;;
    daemon-reload) [ -f "{st}/fail_daemon_reload" ] && exit 1 || true ;;
    restart)
        if [ -f "{st}/fail_api_restart" ]; then rm -f "{st}/fail_api_restart"; exit 1; fi
        ;;
    reload)
        if [ -f "{st}/fail_nginx_reload" ]; then rm -f "{st}/fail_nginx_reload"; exit 1; fi
        ;;
esac
exit 0
""",
        )
        self._write_shim(
            "curl",
            """
url="${@: -1}"
if [[ "$url" == *"/api/health" ]]; then
    echo '{"status":"healthy","version":"1.0.0","hpc_engine_ready":true}'
elif [[ "$url" == *"/api/system" ]]; then
    echo '{"api_hub":{"role":"api_hub","api_status":"healthy"},"hpc":{"execution_source":"api_hub_only","worker_online":false}}'
else
    echo "<html>OK</html>"
fi
""",
        )

    def create_valid_staged_archives(self) -> None:
        stage_root = self.stage_base / f"deploy_stage_{TS}"
        api_src = self.root / "_build_src" / "api"
        dist_src = self.root / "_build_src" / "dist"
        (api_src / "routes").mkdir(parents=True, exist_ok=True)
        (dist_src / "assets").mkdir(parents=True, exist_ok=True)

        for rel in dh.REQUIRED_STAGED_API_FILES:
            p = api_src / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            if rel == "system_info.py":
                p.write_text("try:\n    import torch\nexcept ImportError:\n    torch = None\nNEW_API = True\n", encoding="utf-8")
            else:
                p.write_text(f"# NEW {rel}\nNEW_API = True\n", encoding="utf-8")

        (dist_src / "index.html").write_text('<!doctype html><html><script src="/assets/app.js"></script></html>\n', encoding="utf-8")
        (dist_src / "assets" / "app.js").write_text('console.log("api_hub_only", "Compute Worker");\n', encoding="utf-8")

        with tarfile.open(stage_root / "api.tar.gz", "w:gz") as tf:
            tf.add(api_src, arcname="api")
        with tarfile.open(stage_root / "dist.tar.gz", "w:gz") as tf:
            tf.add(dist_src, arcname="dist")

    def run_script(self, script_name: str, *args: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["DEPLOY_ALLOW_TEST_ROOT"] = "1"
        env["DEPLOY_TEST_ROOT"] = str(self.root)
        env["PYTHON_BIN"] = sys.executable
        env["DEPLOY_HELPER"] = str(LIB_DIR / "deploy_helper.py")
        env["API_HEALTH_MAX_ATTEMPTS"] = "2"
        env["API_HEALTH_SLEEP_SECS"] = "0"
        env["PATH"] = f"{self.mock_bin}:/usr/bin:/bin"
        return subprocess.run(["bash", str(BASH_DIR / script_name), *args], env=env, capture_output=True, text=True, timeout=60)

    def read_manifest(self) -> dict[str, str]:
        return json.loads((self.manifest_dir / f"deploy_{TS}.json").read_text(encoding="utf-8"))


class TestNativeLinuxKernelSecurity(unittest.TestCase):
    def setUp(self) -> None:
        self.h = LinuxNativeHarness(www_kind="dir", dropin_existed=True)
        self._old_env = {
            "DEPLOY_ALLOW_TEST_ROOT": os.environ.get("DEPLOY_ALLOW_TEST_ROOT"),
            "DEPLOY_TEST_ROOT": os.environ.get("DEPLOY_TEST_ROOT"),
        }
        os.environ["DEPLOY_ALLOW_TEST_ROOT"] = "1"
        os.environ["DEPLOY_TEST_ROOT"] = str(self.h.root)
        self.ctx = dh.PathContext(TS)

    def tearDown(self) -> None:
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.h.close()

    def test_01_bash_syntax_native_ubuntu(self) -> None:
        for p in sorted(BASH_DIR.glob("*.sh")):
            r = subprocess.run(["bash", "-n", str(p)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, msg=f"bash -n failed on {p.name}: {r.stderr}")

    def test_02_strict_posix_permissions_0600_and_0700_enforced(self) -> None:
        r1 = self.h.run_script("01_backup_and_manifest.sh", TS)
        self.assertEqual(r1.returncode, 0, msg=f"{r1.stdout}\n{r1.stderr}")

        # Verify exact POSIX modes created by Step 1
        self.assertEqual(stat.S_IMODE(os.lstat(self.ctx.backup_root).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.lstat(self.ctx.manifest_dir).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.lstat(self.ctx.systemd_bak_dir).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.lstat(self.ctx.manifest_path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.lstat(self.ctx.api_tar_bak).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.lstat(self.ctx.www_tar_bak).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.lstat(self.ctx.unit_bak).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.lstat(self.ctx.dropin_bak).st_mode), 0o600)

        # Relaxing manifest mode to 0644 MUST be rejected by kernel fstat/lstat check
        os.chmod(self.ctx.manifest_path, 0o644)
        with self.assertRaisesRegex(dh.SecurityError, "expected 0o600"):
            dh.read_and_validate_manifest(self.ctx)
        os.chmod(self.ctx.manifest_path, 0o600)

        # Relaxing manifest_dir mode to 0755 MUST be rejected
        os.chmod(self.ctx.manifest_dir, 0o755)
        with self.assertRaisesRegex(dh.SecurityError, "expected 0o700"):
            dh.read_and_validate_manifest(self.ctx)
        os.chmod(self.ctx.manifest_dir, 0o700)

        # Stage root 0700 and marker 0600 enforced
        r2 = self.h.run_script("02_stage_prepare.sh", TS)
        self.assertEqual(r2.returncode, 0, msg=r2.stderr)
        self.assertEqual(stat.S_IMODE(os.lstat(self.ctx.stage_root).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.lstat(self.ctx.stage_marker_path).st_mode), 0o600)

        os.chmod(self.ctx.stage_root, 0o755)
        m = dh.read_and_validate_manifest(self.ctx)
        with self.assertRaisesRegex(dh.SecurityError, "expected 0o700"):
            dh._verify_stage_marker(self.ctx, m)

    def test_03_real_kernel_symlinks_and_onofollow_rejected(self) -> None:
        r1 = self.h.run_script("01_backup_and_manifest.sh", TS)
        self.assertEqual(r1.returncode, 0, msg=r1.stderr)

        # Real symlink replacing manifest MUST be rejected
        decoy = self.h.root / "decoy.json"
        shutil.copy2(self.ctx.manifest_path, decoy)
        os.chmod(decoy, 0o600)
        os.unlink(self.ctx.manifest_path)
        os.symlink(str(decoy), self.ctx.manifest_path)
        with self.assertRaisesRegex(dh.SecurityError, "symlink"):
            dh.read_and_validate_manifest(self.ctx)

        # Real symlink ancestor directory MUST be rejected
        os.unlink(self.ctx.manifest_path)
        shutil.copy2(decoy, self.ctx.manifest_path)
        os.chmod(self.ctx.manifest_path, 0o600)
        real_bak = self.h.root / "relocated_backups"
        shutil.move(self.ctx.backup_root, str(real_bak))
        os.symlink(str(real_bak), self.ctx.backup_root)
        with self.assertRaisesRegex(dh.SecurityError, "Unexpected symlink component"):
            dh.read_and_validate_manifest(self.ctx)

        # Nested symlink inside backup source tree MUST be rejected by safe_backup_dir
        os.unlink(self.ctx.backup_root)
        shutil.move(str(real_bak), self.ctx.backup_root)
        evil_sym = Path(self.ctx.api_dir) / "evil_link.py"
        os.symlink("/etc/passwd", str(evil_sym))
        with self.assertRaisesRegex(dh.SecurityError, "nested symlink"):
            dh.safe_backup_dir(self.ctx, self.ctx.api_dir, str(Path(self.ctx.backup_root) / "nested_test.tar.gz"), "api")

    def test_04_posix_os_link_no_clobber_and_dir_fsync(self) -> None:
        r1 = self.h.run_script("01_backup_and_manifest.sh", TS)
        self.assertEqual(r1.returncode, 0, msg=r1.stderr)
        orig_ino = os.lstat(self.ctx.manifest_path).st_ino
        m = dh.read_and_validate_manifest(self.ctx)

        # Second init MUST fail atomically via POSIX os.link EEXIST, preserving original inode
        with self.assertRaisesRegex(dh.SecurityError, "Refusing to overwrite existing manifest"):
            dh.init_manifest_no_clobber(self.ctx, m)
        self.assertEqual(os.lstat(self.ctx.manifest_path).st_ino, orig_ino)

        # Directory fsync succeeds cleanly on ext4
        dh._fsync_dir(self.ctx.manifest_dir)

    def test_05_real_fcntl_flock_concurrent_manifest_updates(self) -> None:
        r1 = self.h.run_script("01_backup_and_manifest.sh", TS)
        self.assertEqual(r1.returncode, 0, msg=r1.stderr)

        q: multiprocessing.Queue = multiprocessing.Queue()
        p1 = multiprocessing.Process(target=_worker_manifest_update, args=(str(self.h.root), "STATE_SYSTEMD_DROPIN", "IN_PROGRESS", q))
        p2 = multiprocessing.Process(target=_worker_manifest_update, args=(str(self.h.root), "STATE_API_SWAP", "IN_PROGRESS", q))
        p1.start()
        p2.start()
        p1.join(timeout=15)
        p2.join(timeout=15)
        self.assertEqual(p1.exitcode, 0)
        self.assertEqual(p2.exitcode, 0)
        res = [q.get(), q.get()]
        self.assertTrue(all(status == "ok" for status, _ in res), msg=f"Concurrent update failed: {res}")

        final = dh.read_and_validate_manifest(self.ctx)
        self.assertEqual(final["STATE_SYSTEMD_DROPIN"], "IN_PROGRESS")
        self.assertEqual(final["STATE_API_SWAP"], "IN_PROGRESS")

    def test_06_archive_file_vs_dir_prefix_collision_rejected_pre_extract(self) -> None:
        arc = self.h.root / "prefix_collision.tar.gz"
        _make_tar_gz(
            arc,
            [
                ("api/foo", b"i am a file", tarfile.REGTYPE, None),
                ("api/foo/bar.py", b"x=1", tarfile.REGTYPE, None),
            ],
        )
        dest = self.h.stage_base / "extract_prefix_test"
        dest.mkdir()
        with self.assertRaisesRegex(dh.SecurityError, "prefix collision"):
            dh.safe_extract_archive(str(arc), str(dest), expected_root="api", allowed_root=str(self.h.stage_base))
        self.assertEqual(list(dest.iterdir()), [])

    def test_07_real_linux_symlink_webroot_deploy_and_atomic_rollback(self) -> None:
        hs = LinuxNativeHarness(www_kind="symlink", dropin_existed=False)
        try:
            r0 = hs.run_script("00_preflight.sh")
            self.assertEqual(r0.returncode, 0, msg=r0.stderr)
            self.assertIn("WWW_ROOT_KIND=symlink", r0.stdout)
            self.assertFalse(hs.backup_root.exists())

            r1 = hs.run_script("01_backup_and_manifest.sh", TS)
            self.assertEqual(r1.returncode, 0, msg=f"{r1.stdout}\n{r1.stderr}")
            r2 = hs.run_script("02_stage_prepare.sh", TS)
            self.assertEqual(r2.returncode, 0, msg=r2.stderr)
            hs.create_valid_staged_archives()
            r3 = hs.run_script("03_stage_validate.sh", TS)
            self.assertEqual(r3.returncode, 0, msg=r3.stderr)
            r4 = hs.run_script("04_deploy_and_recover.sh", TS)
            self.assertEqual(r4.returncode, 0, msg=f"{r4.stdout}\n{r4.stderr}")

            # Verify WWW_ROOT is STILL a symlink pointing to WWW_NEXT_DIR!
            self.assertTrue(os.path.islink(hs.www_root))
            self.assertEqual(os.readlink(hs.www_root), str(hs.www_parent / f"cloud-hpc-deblur.next_{TS}"))
            self.assertIn("app.js", (hs.www_root / "index.html").read_text(encoding="utf-8"))

            # Rollback must atomically restore WWW_ROOT symlink to original v1 target!
            r5 = hs.run_script("05_rollback.sh", TS, "--reason", "linux_symlink_test")
            self.assertEqual(r5.returncode, 0, msg=f"{r5.stdout}\n{r5.stderr}")
            self.assertTrue(os.path.islink(hs.www_root))
            self.assertEqual(os.readlink(hs.www_root), str(hs.orig_symlink_target))
            self.assertIn("OLD_SYMLINK_UI", (hs.www_root / "index.html").read_text(encoding="utf-8"))
            self.assertEqual(hs.read_manifest()["DEPLOYMENT_STATUS"], "ROLLED_BACK")
        finally:
            hs.close()

    def test_08_real_linux_tar_fallback_rollback_and_admin_dropin_protection(self) -> None:
        r1 = self.h.run_script("01_backup_and_manifest.sh", TS)
        self.assertEqual(r1.returncode, 0, msg=f"{r1.stdout}\n{r1.stderr}")
        r2 = self.h.run_script("02_stage_prepare.sh", TS)
        self.assertEqual(r2.returncode, 0, msg=r2.stderr)
        self.h.create_valid_staged_archives()
        r3 = self.h.run_script("03_stage_validate.sh", TS)
        self.assertEqual(r3.returncode, 0, msg=r3.stderr)
        r4 = self.h.run_script("04_deploy_and_recover.sh", TS)
        self.assertEqual(r4.returncode, 0, msg=f"{r4.stdout}\n{r4.stderr}")

        # Remove *_PREV_DIR to force validated tar-backup fallback restoration on Linux!
        shutil.rmtree(self.ctx.www_prev_dir)
        shutil.rmtree(self.ctx.api_prev_dir)

        r5 = self.h.run_script("05_rollback.sh", TS, "--reason", "linux_tar_fallback")
        self.assertEqual(r5.returncode, 0, msg=f"{r5.stdout}\n{r5.stderr}")
        self.assertIn("OLD_API = True", (self.h.api_dir / "app.py").read_text(encoding="utf-8"))
        self.assertIn("OLD_DIR_UI", (self.h.www_root / "index.html").read_text(encoding="utf-8"))
        # Pre-existing admin drop-in restored with exact original mode 0640!
        self.assertEqual(stat.S_IMODE(os.lstat(self.h.dropin_file).st_mode), 0o640)
        self.assertEqual(self.h.read_manifest()["DEPLOYMENT_STATUS"], "ROLLED_BACK")


if __name__ == "__main__":
    unittest.main(verbosity=2)
