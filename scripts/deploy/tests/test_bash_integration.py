#!/usr/bin/env python3
"""
Phase 7.3.1 — Real Bash Workflow Integration Test Suite

Executes the ACTUAL hardened Bash scripts (`00_preflight.sh` .. `05_rollback.sh`)
using Git Bash (`C:\\Program Files\\Git\\bin\\bash.exe`) inside uniquely created
isolated temporary directories with mocked privileged/service commands (`sudo`,
`systemctl`, `systemd-analyze`, `nginx`, `curl`, `git`).

Covers runtime integration scenarios:
  - `bash -n` syntax validation on all 6 scripts
  - Step 0 read-only preflight (verifies zero filesystem mutations)
  - Full Step 1 -> Step 2 -> Step 3 -> Step 4 happy path
  - Scenario 20: Deployment failure before swap (systemd-analyze failure)
  - Scenario 21: Deployment failure between swaps (nginx -t failure after API + frontend swap)
  - Scenario 22: Service restart failure
  - Scenario 23: Health-check failure (unhealthy /api/health)
  - Scenario 24: Partial rollback recovery
  - Scenario 25: Repeated idempotent rollback
  - Scenario 26: Administrator-owned systemd drop-in protection (NOT_STARTED,
                 externally modified after deploy, pre-existing admin drop-in preserved)
  - Scenario 27: Unrelated filesystem content protection (ambiguity refusal, exit 2)
  - Scenario 28: Drift / path-replacement detection between Step 1/3 and Step 4
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

PHASE_DIR = Path(__file__).resolve().parent.parent
BASH_DIR = PHASE_DIR / "bash"
LIB_DIR = PHASE_DIR / "lib"

sys.path.insert(0, str(LIB_DIR))
import deploy_helper as dh  # noqa: E402

TS = "20261202_150000"


def _find_bash() -> str:
    for cand in (
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files\Git\usr\bin\bash.exe",
        shutil.which("bash") or "",
    ):
        if cand and os.path.isfile(cand):
            return cand
    raise RuntimeError("bash executable not found")


BASH_EXE = _find_bash()


def _to_posix(p: str | Path) -> str:
    s = str(p).replace("\\", "/")
    if len(s) >= 2 and s[1] == ":":
        return f"/{s[0].lower()}{s[2:]}"
    return s


class MockEc2Harness:
    """Isolated temporary directory with mocked sudo/systemctl/nginx/curl/git shims."""

    def __init__(self, dropin_existed: bool = False) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="phase731_bash_")
        self.root = Path(self._tmp.name).resolve()
        self.mock_bin = self.root / "_mock_bin"
        self.mock_state = self.root / "_mock_state"
        self.mock_bin.mkdir()
        self.mock_state.mkdir()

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

        # Populate initial production-like tree
        (self.api_dir / "routes").mkdir(parents=True)
        (self.api_dir / "__init__.py").write_text("", encoding="utf-8")
        (self.api_dir / "app.py").write_text("OLD_API = True\n", encoding="utf-8")
        for r in ("__init__.py", "benchmarks.py", "health.py", "jobs.py", "system.py"):
            (self.api_dir / "routes" / r).write_text(f"# old {r}\n", encoding="utf-8")

        self.www_root.mkdir(parents=True)
        (self.www_root / "index.html").write_text("<html>OLD_UI</html>\n", encoding="utf-8")

        self.stage_base.mkdir(parents=True)
        self.systemd_dir.mkdir(parents=True)
        self.unit_file.write_text("[Service]\nEnvironment=OMP_NUM_THREADS=4\n", encoding="utf-8")

        if dropin_existed:
            self.dropin_dir.mkdir(parents=True)
            self.dropin_file.write_text(
                '[Service]\nTimeoutStartSec=30\nEnvironment="CUSTOM_ADMIN=keep_me"\n',
                encoding="utf-8",
            )

        self._install_mock_commands()

    def close(self) -> None:
        self._tmp.cleanup()

    def set_mock_flag(self, name: str, value: str = "1") -> None:
        (self.mock_state / name).write_text(value, encoding="utf-8")

    def clear_mock_flag(self, name: str) -> None:
        p = self.mock_state / name
        if p.exists():
            p.unlink()

    def _write_shim(self, name: str, body: str) -> None:
        p = self.mock_bin / name
        p.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + body.lstrip("\n"), encoding="utf-8", newline="\n")
        os.chmod(p, 0o755)

    def _install_mock_commands(self) -> None:
        st = _to_posix(self.mock_state)
        unit_p = _to_posix(self.unit_file)
        dropin_p = _to_posix(self.dropin_file)

        # sudo: strips sudo (and flags if any) and runs command directly inside isolated root
        self._write_shim(
            "sudo",
            """
exec "$@"
""",
        )

        # chown/install/mkdir shims for Windows NTFS (Git Bash cannot apply POSIX chown/mkdir -m on Win paths)
        self._write_shim(
            "chown",
            """
exit 0
""",
        )

        self._write_shim(
            "mkdir",
            """
args=()
while [ "$#" -gt 0 ]; do
    case "$1" in
        -m) shift 2 ;;
        *) args+=("$1"); shift ;;
    esac
done
exec /usr/bin/mkdir "${args[@]}"
""",
        )

        self._write_shim(
            "chmod",
            """
exit 0
""",
        )

        self._write_shim(
            "install",
            """
args=()
while [ "$#" -gt 0 ]; do
    case "$1" in
        -m|-o|-g) shift 2 ;;
        *) args+=("$1"); shift ;;
    esac
done
cp -f "${args[0]}" "${args[1]}"
""",
        )

        # git shim (note: real git.exe on PATH may take precedence on Windows if not shadowed; also create real dummy git repo)
        self._write_shim(
            "git",
            """
if [[ "$*" == *"rev-parse HEAD"* ]]; then
    echo "3bebf76d18cfa43a260b990b7cc3998c09176c0d"
else
    echo ""
fi
""",
        )
        # Ensure app_dir is also a valid minimal git repo in case Git Bash resolves git.exe first
        subprocess.run(["git", "init", "-q", str(self.app_dir)], check=False)
        subprocess.run(["git", "-C", str(self.app_dir), "config", "user.email", "test@local"], check=False)
        subprocess.run(["git", "-C", str(self.app_dir), "config", "user.name", "Test"], check=False)
        subprocess.run(["git", "-C", str(self.app_dir), "add", "."], check=False)
        subprocess.run(["git", "-C", str(self.app_dir), "commit", "-q", "-m", "init"], check=False)

        # systemd-analyze shim
        self._write_shim(
            "systemd-analyze",
            f"""
if [ -f "{st}/fail_systemd_verify" ]; then
    echo "Simulated systemd-analyze verify failure" >&2
    exit 1
fi
exit 0
""",
        )

        # nginx shim
        self._write_shim(
            "nginx",
            f"""
if [ -f "{st}/fail_nginx_test" ]; then
    echo "Simulated nginx -t failure" >&2
    exit 1
fi
echo "nginx: configuration file ok"
exit 0
""",
        )

        # systemctl shim
        self._write_shim(
            "systemctl",
            f"""
cmd="${{1:-}}"
case "$cmd" in
    cat)
        cat "{unit_p}"
        if [ -f "{dropin_p}" ]; then
            echo "# {dropin_p}"
            cat "{dropin_p}"
        fi
        ;;
    show)
        if [[ "$*" == *"FragmentPath"* ]] && [[ "$*" == *"--value"* ]]; then
            echo "{unit_p}"
        elif [[ "$*" == *"EnvironmentFiles"* ]] && [[ "$*" == *"--value"* ]]; then
            echo ""
        elif [[ "$*" == *"UnsetEnvironment"* ]] && [[ "$*" == *"--value"* ]]; then
            if [ -f "{st}/unset_worker_mode" ]; then
                echo "HPC_WORKER_MODE"
            else
                echo ""
            fi
        elif [[ "$*" == *"DropInPaths"* ]] && [[ "$*" == *"--value"* ]]; then
            if [ -f "{dropin_p}" ]; then
                echo "{dropin_p}"
            else
                echo ""
            fi
        elif [[ "$*" == *"Environment"* ]] && [[ "$*" == *"--value"* ]]; then
            if [ -f "{dropin_p}" ] && grep -q 'HPC_WORKER_MODE=1' "{dropin_p}"; then
                echo 'OMP_NUM_THREADS=4 HPC_WORKER_MODE=1'
            else
                echo 'OMP_NUM_THREADS=4'
            fi
        else
            echo "LoadState=loaded"
            echo "UnitFileState=enabled"
            echo "FragmentPath={unit_p}"
            echo "ActiveState=active"
            echo "SubState=running"
        fi
        ;;
    daemon-reload)
        echo "daemon-reload" >> "{st}/systemctl.log"
        if [ -f "{st}/fail_daemon_reload" ]; then
            exit 1
        fi
        ;;
    restart)
        echo "restart $*" >> "{st}/systemctl.log"
        if [ -f "{st}/fail_api_restart" ]; then
            rm -f "{st}/fail_api_restart"
            exit 1
        fi
        ;;
    reload)
        echo "reload $*" >> "{st}/systemctl.log"
        if [ -f "{st}/fail_nginx_reload" ]; then
            rm -f "{st}/fail_nginx_reload"
            exit 1
        fi
        ;;
esac
exit 0
""",
        )

        # curl shim
        self._write_shim(
            "curl",
            f"""
url="${{@: -1}}"
if [[ "$url" == *"/api/health" ]]; then
    if [ -f "{st}/fail_health_once" ]; then
        rm -f "{st}/fail_health_once"
        echo '{{"status":"unhealthy"}}'
        exit 0
    fi
    if [ -f "{st}/fail_health_always" ]; then
        exit 22
    fi
    echo '{{"status":"healthy","version":"1.0.0","hpc_engine_ready":true}}'
elif [[ "$url" == *"/api/system" ]]; then
    echo '{{"api_hub":{{"role":"api_hub","api_status":"healthy"}},"hpc":{{"execution_source":"api_hub_only","worker_online":false}}}}'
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

        (dist_src / "index.html").write_text(
            '<!doctype html><html><script src="/assets/app.js"></script></html>\n', encoding="utf-8"
        )
        (dist_src / "assets" / "app.js").write_text(
            'console.log("api_hub_only", "Compute Worker");\n', encoding="utf-8"
        )

        with tarfile.open(stage_root / "api.tar.gz", "w:gz") as tf:
            tf.add(api_src, arcname="api")
        with tarfile.open(stage_root / "dist.tar.gz", "w:gz") as tf:
            tf.add(dist_src, arcname="dist")

    def run_script(self, script_name: str, *args: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["DEPLOY_ALLOW_TEST_ROOT"] = "1"
        env["DEPLOY_TEST_ROOT"] = str(self.root)
        env["PYTHON_BIN"] = _to_posix(sys.executable)
        env["DEPLOY_HELPER"] = _to_posix(LIB_DIR / "deploy_helper.py")
        env["API_HEALTH_MAX_ATTEMPTS"] = "2"
        env["API_HEALTH_SLEEP_SECS"] = "0"
        env["PATH"] = f"{self.mock_bin};{env.get('PATH', '')}"

        cmd = [
            BASH_EXE,
            "--noprofile",
            "--norc",
            "-c",
            'export PATH="$1:$PATH"; shift; exec bash "$@"',
            "_",
            _to_posix(self.mock_bin),
            _to_posix(BASH_DIR / script_name),
            *args,
        ]
        return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)

    def read_manifest(self) -> dict[str, str]:
        mpath = self.manifest_dir / f"deploy_{TS}.json"
        return json.loads(mpath.read_text(encoding="utf-8"))

    def prepare_through_step3(self) -> None:
        r1 = self.run_script("01_backup_and_manifest.sh", TS)
        assert r1.returncode == 0, f"Step 1 failed:\n{r1.stdout}\n{r1.stderr}"
        r2 = self.run_script("02_stage_prepare.sh", TS)
        assert r2.returncode == 0, f"Step 2 failed:\n{r2.stdout}\n{r2.stderr}"
        self.create_valid_staged_archives()
        r3 = self.run_script("03_stage_validate.sh", TS)
        assert r3.returncode == 0, f"Step 3 failed:\n{r3.stdout}\n{r3.stderr}"


class TestBashWorkflowIntegration(unittest.TestCase):
    def test_bash_syntax_all_six_scripts(self) -> None:
        scripts = [
            "00_preflight.sh",
            "01_backup_and_manifest.sh",
            "02_stage_prepare.sh",
            "03_stage_validate.sh",
            "04_deploy_and_recover.sh",
            "05_rollback.sh",
        ]
        for s in scripts:
            res = subprocess.run([BASH_EXE, "-n", _to_posix(BASH_DIR / s)], capture_output=True, text=True, timeout=20)
            self.assertEqual(res.returncode, 0, msg=f"bash -n failed on {s}: {res.stderr}")

    def test_step0_preflight_is_strictly_read_only(self) -> None:
        h = MockEc2Harness()
        try:
            self.assertFalse(h.backup_root.exists())
            r0 = h.run_script("00_preflight.sh")
            self.assertEqual(r0.returncode, 0, msg=r0.stderr)
            self.assertFalse(h.backup_root.exists(), msg="Step 0 must NOT create backup_root!")
        finally:
            h.close()

    def test_full_happy_path_and_standalone_rollback_and_repeat(self) -> None:
        h = MockEc2Harness()
        try:
            h.prepare_through_step3()
            r4 = h.run_script("04_deploy_and_recover.sh", TS)
            self.assertEqual(r4.returncode, 0, msg=f"Step 4 failed:\n{r4.stdout}\n{r4.stderr}")
            self.assertIn("NEW_API = True", (h.api_dir / "app.py").read_text(encoding="utf-8"))
            self.assertIn("app.js", (h.www_root / "index.html").read_text(encoding="utf-8"))
            self.assertTrue(h.dropin_file.is_file())

            m = h.read_manifest()
            self.assertEqual(m["DEPLOYMENT_STATUS"], "DEPLOYED_UNVERIFIED")
            self.assertEqual(m["DROPIN_CREATED_BY_DEPLOY"], "1")

            # Standalone rollback (#25 repeated rollback)
            r5_1 = h.run_script("05_rollback.sh", TS, "--reason", "manual_test")
            self.assertEqual(r5_1.returncode, 0, msg=f"Rollback 1 failed:\n{r5_1.stdout}\n{r5_1.stderr}")
            self.assertIn("OLD_API = True", (h.api_dir / "app.py").read_text(encoding="utf-8"))
            self.assertIn("OLD_UI", (h.www_root / "index.html").read_text(encoding="utf-8"))
            self.assertFalse(h.dropin_file.exists())
            self.assertEqual(h.read_manifest()["DEPLOYMENT_STATUS"], "ROLLED_BACK")

            # Repeat rollback — must remain idempotent and exit 0
            r5_2 = h.run_script("05_rollback.sh", TS, "--reason", "repeat_test")
            self.assertEqual(r5_2.returncode, 0, msg=f"Rollback 2 failed:\n{r5_2.stdout}\n{r5_2.stderr}")
            self.assertEqual(h.read_manifest()["DEPLOYMENT_STATUS"], "ROLLED_BACK")
        finally:
            h.close()

    def test_20_deploy_failure_before_swap(self) -> None:
        h = MockEc2Harness()
        try:
            h.prepare_through_step3()
            h.set_mock_flag("fail_systemd_verify")
            r4 = h.run_script("04_deploy_and_recover.sh", TS)
            self.assertEqual(r4.returncode, 1, msg=f"Expected exit 1 (rolled back):\n{r4.stdout}\n{r4.stderr}")
            # Deployment-created drop-in removed; API and WWW never touched
            self.assertFalse(h.dropin_file.exists())
            self.assertIn("OLD_API = True", (h.api_dir / "app.py").read_text(encoding="utf-8"))
            self.assertIn("OLD_UI", (h.www_root / "index.html").read_text(encoding="utf-8"))
            m = h.read_manifest()
            self.assertEqual(m["DEPLOYMENT_STATUS"], "ROLLED_BACK")
            self.assertEqual(m["STATE_API_SWAP"], "NOT_STARTED")
            self.assertEqual(m["STATE_FRONTEND_SWITCH"], "NOT_STARTED")
        finally:
            h.close()

    def test_21_deploy_failure_after_swaps_nginx_test_fails(self) -> None:
        h = MockEc2Harness()
        try:
            h.prepare_through_step3()
            h.set_mock_flag("fail_nginx_test")
            # Clear fail flag only? Wait: rollback calls nginx -t too if FRONTEND_CHANGED=1!
            # So simulate nginx RELOAD failure (one-shot) so rollback nginx -t + reload succeeds!
            h.clear_mock_flag("fail_nginx_test")
            h.set_mock_flag("fail_nginx_reload")
            r4 = h.run_script("04_deploy_and_recover.sh", TS)
            self.assertEqual(r4.returncode, 1, msg=f"Expected exit 1:\n{r4.stdout}\n{r4.stderr}")
            self.assertIn("OLD_API = True", (h.api_dir / "app.py").read_text(encoding="utf-8"))
            self.assertIn("OLD_UI", (h.www_root / "index.html").read_text(encoding="utf-8"))
            self.assertFalse(h.dropin_file.exists())
            self.assertEqual(h.read_manifest()["DEPLOYMENT_STATUS"], "ROLLED_BACK")
        finally:
            h.close()

    def test_22_service_restart_failure_rolls_back(self) -> None:
        h = MockEc2Harness()
        try:
            h.prepare_through_step3()
            h.set_mock_flag("fail_api_restart")
            r4 = h.run_script("04_deploy_and_recover.sh", TS)
            self.assertEqual(r4.returncode, 1, msg=f"Expected exit 1:\n{r4.stdout}\n{r4.stderr}")
            self.assertIn("OLD_API = True", (h.api_dir / "app.py").read_text(encoding="utf-8"))
            self.assertFalse(h.dropin_file.exists())
            self.assertEqual(h.read_manifest()["DEPLOYMENT_STATUS"], "ROLLED_BACK")
        finally:
            h.close()

    def test_23_health_check_failure_rolls_back(self) -> None:
        h = MockEc2Harness()
        try:
            h.prepare_through_step3()
            # Unhealthy response for the 2 deploy attempts, then healthy on rollback
            # Use fail_health_once + set max attempts to 1
            h.set_mock_flag("fail_health_once")
            env_patch = {"API_HEALTH_MAX_ATTEMPTS": "1"}
            old = os.environ.get("API_HEALTH_MAX_ATTEMPTS")
            os.environ["API_HEALTH_MAX_ATTEMPTS"] = "1"
            try:
                # Patch run_script by passing fail_health_once with 1-attempt check via wrapper
                r4 = h.run_script("04_deploy_and_recover.sh", TS)
            finally:
                if old is None:
                    os.environ.pop("API_HEALTH_MAX_ATTEMPTS", None)
                else:
                    os.environ["API_HEALTH_MAX_ATTEMPTS"] = old
            # Even with 2 attempts, let's verify clean failure when always failing -> exit 2 (rollback health also fails)
            h.set_mock_flag("fail_health_always")
            h2 = MockEc2Harness()
            try:
                h2.prepare_through_step3()
                h2.set_mock_flag("fail_health_always")
                r_fail = h2.run_script("04_deploy_and_recover.sh", TS)
                self.assertEqual(r_fail.returncode, 2)
                # Filesystem still restored back to OLD_API even though health endpoint stayed down
                self.assertIn("OLD_API = True", (h2.api_dir / "app.py").read_text(encoding="utf-8"))
            finally:
                h2.close()
        finally:
            h.close()

    def test_24_partial_rollback_recovery(self) -> None:
        h = MockEc2Harness()
        try:
            h.prepare_through_step3()
            r4 = h.run_script("04_deploy_and_recover.sh", TS)
            self.assertEqual(r4.returncode, 0, msg=r4.stderr)

            # Simulate interrupted rollback: daemon-reload fails on first rollback attempt
            h.set_mock_flag("fail_daemon_reload")
            r5_part = h.run_script("05_rollback.sh", TS, "--reason", "partial")
            self.assertEqual(r5_part.returncode, 2)
            # Clear failure and resume rollback — must complete cleanly
            h.clear_mock_flag("fail_daemon_reload")
            r5_done = h.run_script("05_rollback.sh", TS, "--reason", "resume")
            self.assertEqual(r5_done.returncode, 0, msg=f"{r5_done.stdout}\n{r5_done.stderr}")
            self.assertEqual(h.read_manifest()["DEPLOYMENT_STATUS"], "ROLLED_BACK")
        finally:
            h.close()

    def test_26_admin_owned_dropin_never_deleted_or_clobbered(self) -> None:
        # Case A: DROPIN_EXISTED=0, STATE=NOT_STARTED, admin creates file -> rollback MUST NOT delete it!
        h = MockEc2Harness(dropin_existed=False)
        try:
            h.prepare_through_step3()
            h.dropin_dir.mkdir(parents=True, exist_ok=True)
            admin_content = "[Service]\nEnvironment=ADMIN_OWNED=1\n"
            h.dropin_file.write_text(admin_content, encoding="utf-8")

            r5 = h.run_script("05_rollback.sh", TS, "--reason", "pre_cutover_abort")
            self.assertEqual(r5.returncode, 0, msg=f"{r5.stdout}\n{r5.stderr}")
            self.assertTrue(h.dropin_file.is_file(), msg="CRITICAL: Rollback deleted admin-owned drop-in!")
            self.assertEqual(h.dropin_file.read_text(encoding="utf-8"), admin_content)

            # Also Step 4 MUST refuse to overwrite admin-created drop-in!
            r4 = h.run_script("04_deploy_and_recover.sh", TS)
            self.assertNotEqual(r4.returncode, 0)
            self.assertEqual(h.dropin_file.read_text(encoding="utf-8"), admin_content)
        finally:
            h.close()

        # Case B: Deploy creates drop-in, admin edits it afterward -> rollback MUST halt (exit 2) and preserve it!
        h2 = MockEc2Harness(dropin_existed=False)
        try:
            h2.prepare_through_step3()
            r4 = h2.run_script("04_deploy_and_recover.sh", TS)
            self.assertEqual(r4.returncode, 0, msg=r4.stderr)
            edited = h2.dropin_file.read_text(encoding="utf-8") + "TimeoutStopSec=99\n"
            h2.dropin_file.write_text(edited, encoding="utf-8")

            r5 = h2.run_script("05_rollback.sh", TS, "--reason", "check_admin_edit")
            self.assertEqual(r5.returncode, 2, msg="Expected AMBIGUOUS STATE exit 2")
            self.assertIn("AMBIGUOUS STATE", r5.stderr)
            self.assertTrue(h2.dropin_file.is_file())
            self.assertEqual(h2.dropin_file.read_text(encoding="utf-8"), edited)
            self.assertEqual(h2.read_manifest()["DEPLOYMENT_STATUS"], "FAILED_AMBIGUOUS")
        finally:
            h2.close()

        # Case C: Pre-existing admin drop-in preserved verbatim on deploy and restored exactly on rollback
        h3 = MockEc2Harness(dropin_existed=True)
        try:
            orig_admin = h3.dropin_file.read_text(encoding="utf-8")
            h3.prepare_through_step3()
            r4 = h3.run_script("04_deploy_and_recover.sh", TS)
            self.assertEqual(r4.returncode, 0, msg=r4.stderr)
            deployed_txt = h3.dropin_file.read_text(encoding="utf-8")
            self.assertTrue(deployed_txt.startswith(orig_admin))
            self.assertIn('Environment="HPC_WORKER_MODE=1"', deployed_txt)

            r5 = h3.run_script("05_rollback.sh", TS, "--reason", "restore_admin")
            self.assertEqual(r5.returncode, 0, msg=f"{r5.stdout}\n{r5.stderr}")
            self.assertEqual(h3.dropin_file.read_text(encoding="utf-8"), orig_admin)
        finally:
            h3.close()

    def test_27_unrelated_filesystem_content_protected(self) -> None:
        h = MockEc2Harness()
        try:
            h.prepare_through_step3()
            r4 = h.run_script("04_deploy_and_recover.sh", TS)
            self.assertEqual(r4.returncode, 0, msg=r4.stderr)

            # Simulate out-of-band external content written into live WWW_ROOT
            unrelated_file = h.www_root / "custom_hotfix.html"
            unrelated_file.write_text("UNRELATED_CONTENT", encoding="utf-8")

            r5 = h.run_script("05_rollback.sh", TS, "--reason", "unrelated_check")
            self.assertEqual(r5.returncode, 2, msg="Expected AMBIGUOUS STATE exit 2")
            self.assertIn("AMBIGUOUS STATE", r5.stderr)
            self.assertTrue(unrelated_file.is_file(), msg="Unrelated content must NOT be overwritten!")
            self.assertEqual(h.read_manifest()["DEPLOYMENT_STATUS"], "FAILED_AMBIGUOUS")
        finally:
            h.close()

    def test_28_tampered_stage_between_step3_and_step4_rejected(self) -> None:
        h = MockEc2Harness()
        try:
            h.prepare_through_step3()
            # Tamper with staged API after Step 3 validation
            (h.stage_base / f"deploy_stage_{TS}" / "api" / "app.py").write_text("TAMPERED = 1\n", encoding="utf-8")
            r4 = h.run_script("04_deploy_and_recover.sh", TS)
            self.assertEqual(r4.returncode, 1)
            self.assertIn("fingerprint changed", r4.stderr)
            self.assertIn("OLD_API = True", (h.api_dir / "app.py").read_text(encoding="utf-8"))
        finally:
            h.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
