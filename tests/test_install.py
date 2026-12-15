"""Installer and release-archive tests. Offline; nothing touches the real install, user PATH or logon task.

Every installer run sets GPUFORGE_INSTALL_STATE to a temp folder, GPUFORGE_INSTALL_NO_VENV=1 (no venv, pip
or gpuforge calls), GPUFORGE_INSTALL_NO_PATH=1, USERPROFILE to a temp home and GPUFORGE_TASK_NAME to a task
that cannot run anything, and works on a temp root holding only the installer files.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INSTALLER_FILES = ("Install.ps1", "Uninstall.ps1", "VERSION", "tools/packaged-guard.ps1", "skills/gpu-forge/SKILL.md")
CACHE_LINE = "is inside an app's package cache"
CONTAINER_LINE = "outside the app container"


def _redirected_here():
    """Independent check: does a write to %LOCALAPPDATA% from this process land in an MSIX package's
    LocalCache instead (an agent shell started by a packaged desktop app)?"""
    import ctypes
    n = ctypes.c_uint32(0)
    if ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(n), None) != 15700:
        return True
    la = Path(os.environ["LOCALAPPDATA"])
    probe = la / f"gpuforge-test-probe-{uuid.uuid4().hex}.tmp"
    probe.write_text("x", encoding="ascii")
    try:
        return any((d / "LocalCache" / "Local" / probe.name).exists() for d in (la / "Packages").glob("*"))
    finally:
        probe.unlink(missing_ok=True)


def _user_path_raw():
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
        try:
            return winreg.QueryValueEx(k, "Path")
        except OSError:
            return None


def _real_exists(path):
    """Existence as seen by a WMI-started process (outside any package container)."""
    out = Path(tempfile.gettempdir()) / f"gpuforge-test-real-{uuid.uuid4().hex}.txt"
    cmd = f'cmd.exe /d /v:off /c if exist "{path}" (echo yes>"{out}") else (echo no>"{out}")'
    ps = "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $env:GF_CMD }; exit [int]$r.ReturnValue"
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=dict(os.environ, GF_CMD=cmd),
                   capture_output=True, timeout=60, check=True)
    import time
    for _ in range(100):
        try:
            text = out.read_text(encoding="ascii").strip()
            if text:
                out.unlink(missing_ok=True)
                return text == "yes"
        except OSError:
            pass
        time.sleep(0.1)
    raise AssertionError(f"no answer from the WMI-started check for {path}")


@unittest.skipUnless(sys.platform == "win32", "Windows installer")
class InstallerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gf-inst-")).resolve()   # long form: CI temp is an 8.3 short path
        self.state = self.tmp / "state"
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.path_before = _user_path_raw()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.assertEqual(_user_path_raw(), self.path_before, "the user PATH changed")

    def make_root(self, name):
        root = self.tmp / name
        for f in INSTALLER_FILES:
            (root / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / f, root / f)
        return root

    def env(self, **extra):
        e = dict(os.environ, GPUFORGE_INSTALL_STATE=str(self.state), GPUFORGE_INSTALL_NO_VENV="1",
                 GPUFORGE_INSTALL_NO_PATH="1", USERPROFILE=str(self.home),
                 GPUFORGE_TASK_NAME=f"GPU-Forge test absent {uuid.uuid4().hex}")
        e.pop("GPUFORGE_HOME", None)
        for k in [k for k in e if k.upper() == "PSMODULEPATH"]:   # Windows PowerShell 5.1 as START-HERE.bat starts it
            del e[k]
        e.update(extra)
        return e

    def run_ps(self, script, *args, env=None):
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script), *args],
                           capture_output=True, text=True, env=env or self.env(), timeout=300)
        r.out = r.stdout + r.stderr
        return r

    def install(self, root, *args, ok=0, **env):
        r = self.run_ps(root / "Install.ps1", "-SkipTests", *args, env=self.env(**env))
        self.assertEqual(r.returncode, ok, r.out[-1500:])
        return r

    def manifest(self):
        return json.loads((self.state / "install.json").read_text(encoding="utf-8-sig"))

    @staticmethod
    def put(path, text="x"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


class PackagedGuard(InstallerCase):
    """A packaged (MSIX) shell redirects new AppData folders: the installers create them outside the container,
    and still refuse a state folder that itself lies inside a package cache."""

    def test_state_folder_inside_a_package_cache_is_refused_before_any_write(self):
        root = self.make_root("root")
        state = self.tmp / "Packages" / "Claude_test" / "LocalCache" / "Local" / "GPUForge"
        for script, args in (("Install.ps1", ["-SkipTests"]), ("Uninstall.ps1", [])):
            r = self.run_ps(root / script, *args, env=self.env(GPUFORGE_INSTALL_STATE=str(state)))
            self.assertEqual(r.returncode, 1, (script, r.out[-600:]))
            self.assertIn(CACHE_LINE, r.out, script)
            self.assertFalse(state.exists(), f"{script} wrote into the package cache")

    def test_dry_run_reports_and_writes_nothing(self):
        state = Path(os.environ["LOCALAPPDATA"]) / f"GPUForge-test-{uuid.uuid4().hex[:8]}"
        r = self.run_ps(ROOT / "Install.ps1", "-DryRun", env=self.env(GPUFORGE_INSTALL_STATE=str(state)))
        self.assertEqual(r.returncode, 0, r.out[-600:])
        self.assertIn("Dry run", r.out)
        self.assertFalse(state.exists(), "the dry run created the install folder")
        if _redirected_here():
            self.assertIn(CONTAINER_LINE, r.out)
        else:
            self.assertNotIn("packaged shell detected", r.out)

    @unittest.skipUnless(sys.platform == "win32" and _redirected_here(), "needs a packaged (redirected) shell")
    def test_new_top_level_folder_is_created_outside_the_container(self):
        la = Path(os.environ["LOCALAPPDATA"])
        leaf = f"GPUForge-test-{uuid.uuid4().hex[:8]} (a&b!)"
        state = la / leaf
        root = self.make_root("root")
        try:
            self.install(root, GPUFORGE_INSTALL_STATE=str(state))
            launcher = state / "bin" / "gpuforge.cmd"
            self.assertTrue(_real_exists(launcher), "the launcher is not visible outside the container")
            self.assertFalse(list(la.glob(f"Packages/*/LocalCache/Local/{leaf}")), "a redirected copy appeared")
            r = self.run_ps(root / "Uninstall.ps1", "-KeepTask", env=self.env(GPUFORGE_INSTALL_STATE=str(state)))
            self.assertEqual(r.returncode, 0, r.out[-600:])
            self.assertIn("launcher is gone", r.out)
            self.assertFalse(_real_exists(launcher))
        finally:
            shutil.rmtree(state, ignore_errors=True)
        self.assertFalse(_real_exists(state), "the test folder is left outside the container")


class StateMove(InstallerCase):
    def test_update_moves_state_once_and_converges(self):
        a, b = self.make_root("old version"), self.make_root("new version")
        self.install(a)
        self.put(a / ".gpuforge" / "results" / "marker.json", "{}")
        (b / ".gpuforge" / "logs").mkdir(parents=True)   # an empty tree counts as no state
        r = self.install(b)
        self.assertIn("state moved", r.out)
        self.assertTrue((b / ".gpuforge" / "results" / "marker.json").exists())
        self.assertFalse((a / ".gpuforge").exists())
        m = self.manifest()
        self.assertEqual((Path(m["root"]), Path(m["previous_root"]), m["state_moved"]), (b, a, True))
        r = self.install(b)
        self.assertNotIn("state moved", r.out)
        self.assertFalse(self.manifest()["state_moved"])
        self.assertEqual(sorted(p.name for p in (self.state / "bin").iterdir()), ["gpuforge.cmd"])
        self.assertIn(str(b), (self.state / "bin" / "gpuforge.cmd").read_text(encoding="utf-8"))

    def test_nothing_moves_when_both_hold_state(self):
        a, b = self.make_root("a"), self.make_root("b")
        self.install(a)
        self.put(a / ".gpuforge" / "results" / "old.json")
        self.put(b / ".gpuforge" / "results" / "new.json")
        r = self.install(b)
        self.assertIn(str(a / ".gpuforge"), r.out)
        self.assertNotIn("state moved", r.out)
        self.assertTrue((a / ".gpuforge" / "results" / "old.json").exists())
        self.assertFalse((b / ".gpuforge" / "results" / "old.json").exists())
        self.assertFalse(self.manifest()["state_moved"])

    def test_no_state_move_opts_out(self):
        a, b = self.make_root("a"), self.make_root("b")
        self.install(a)
        self.put(a / ".gpuforge" / "results" / "old.json")
        r = self.install(b, "-NoStateMove")
        self.assertIn("-NoStateMove", r.out)
        self.assertTrue((a / ".gpuforge" / "results" / "old.json").exists())
        self.assertFalse((b / ".gpuforge").exists())

    def test_dry_run_names_the_move_and_moves_nothing(self):
        a, b = self.make_root("a"), self.make_root("b")
        self.install(a)
        self.put(a / ".gpuforge" / "results" / "old.json")
        r = self.install(b, "-DryRun")
        self.assertIn("would move", r.out)
        self.assertTrue((a / ".gpuforge" / "results" / "old.json").exists())
        self.assertEqual(Path(self.manifest()["root"]), a)


class SkillsAndUninstall(InstallerCase):
    def test_skill_backups_keep_the_newest_per_agent_home(self):
        root = self.make_root("root")
        skills = self.home / ".claude" / "skills"
        self.put(skills / "gpu-forge" / "SKILL.md", "---\nname: gpu-forge\n---\nprevious copy\n")
        backups = self.state / "skill-backup"
        for old in (".claude-20200101-000000", ".claude-20210101-000000", ".agents-20200101-000000"):
            self.put(backups / old / "gpu-forge" / "SKILL.md")
        r = self.install(root, "-Skills")
        self.assertIn("older skill backup removed", r.out)
        left = sorted(p.name for p in backups.iterdir())
        self.assertEqual(len(left), 2, left)
        self.assertIn(".agents-20200101-000000", left, "another agent home's backup was touched")
        newest = [n for n in left if n.startswith(".claude-")][0]
        self.assertGreater(newest, ".claude-20210101-000000")
        self.assertIn("previous copy", (backups / newest / "gpu-forge" / "SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual(self.manifest()["skills"], [str(skills / "gpu-forge")])

        r = self.run_ps(root / "Uninstall.ps1", "-KeepTask")
        self.assertEqual(r.returncode, 0, r.out[-600:])
        self.assertFalse((skills / "gpu-forge").exists())

    def test_uninstall_removes_launcher_and_install_json(self):
        root = self.make_root("root")
        self.install(root)
        self.assertTrue((self.state / "bin" / "gpuforge.cmd").exists())
        for args in (["-KeepTask"], []):   # the second run looks for a task that does not exist
            r = self.run_ps(root / "Uninstall.ps1", *args)
            self.assertEqual(r.returncode, 0, r.out[-600:])
            self.assertNotIn("UAC", r.out)
            self.assertFalse((self.state / "bin").exists())
            self.assertFalse((self.state / "install.json").exists())

    def test_a_task_that_cannot_be_removed_gives_the_manual_command(self):
        # A built-in task stands in for 'GPU-Forge preset'. The launcher points at a venv that does not exist,
        # so it exits before any elevation; 'persist remove' only ever names the GPU-Forge task anyway.
        task = r"\Microsoft\Windows\Defrag\ScheduledDefrag"
        if subprocess.run(["schtasks", "/Query", "/TN", task], capture_output=True).returncode:
            self.skipTest("no built-in task to stand in for the logon task")
        root = self.make_root("root")
        self.install(root)
        r = self.run_ps(root / "Uninstall.ps1", env=self.env(GPUFORGE_TASK_NAME=task))
        self.assertEqual(r.returncode, 2, r.out[-600:])
        self.assertIn("UAC prompt is coming", r.out)
        self.assertIn(f'schtasks /Delete /TN "{task}" /F', r.out)
        self.assertFalse((self.state / "bin").exists())


def _git_checkout():
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True).returncode == 0
    except OSError:
        return False


@unittest.skipUnless(_git_checkout(), "needs the git checkout")
class ReleaseArchive(unittest.TestCase):
    def test_build_manifest_sums_and_prune(self):
        with tempfile.TemporaryDirectory() as d:
            dist = Path(d)
            for v in ("0.0.1", "0.0.2", "99.0.0"):
                (dist / f"gpu-forge-v{v}.zip").write_bytes(b"x")
                (dist / f"gpu-forge-v{v}.manifest.json").write_text("{}")
            (dist / "RELEASE-NOTES.md").write_text("keep")
            (dist / "other.txt").write_text("keep")
            r = subprocess.run([sys.executable, str(ROOT / "tools" / "build_release.py"), "--dist", str(dist)],
                               capture_output=True, text=True, timeout=300)
            doc = json.loads(r.stdout)
            self.assertEqual(r.returncode, 0, doc["problems"])
            self.assertTrue(doc["ok"] and doc["reproducible"], doc)
            self.assertEqual(doc["pruned"], ["gpu-forge-v0.0.1.manifest.json", "gpu-forge-v0.0.1.zip"])
            names = sorted(p.name for p in dist.iterdir())
            name = f"gpu-forge-v{doc['version']}"
            self.assertEqual(names, sorted(["RELEASE-NOTES.md", "SHA256SUMS", "other.txt", "gpu-forge-v0.0.2.manifest.json",
                                            "gpu-forge-v0.0.2.zip", "gpu-forge-v99.0.0.manifest.json", "gpu-forge-v99.0.0.zip",
                                            f"{name}.zip", f"{name}.manifest.json"]))
            self.assertEqual((dist / "RELEASE-NOTES.md").read_text(), "keep")

            zip_bytes = (dist / f"{name}.zip").read_bytes()
            m_bytes = (dist / f"{name}.manifest.json").read_bytes()
            self.assertNotIn(b"\r\n", m_bytes)
            m = json.loads(m_bytes)
            self.assertEqual((m["schema"], m["version"], m["commit"]), (1, doc["version"], doc["commit"]))
            self.assertEqual(m["archive"], {"name": f"{name}.zip", "bytes": len(zip_bytes),
                                            "sha256": hashlib.sha256(zip_bytes).hexdigest()})
            self.assertTrue(m["git"].startswith("git version"))
            paths = [f["path"] for f in m["files"]]
            self.assertEqual(paths, sorted(paths))
            with zipfile.ZipFile(dist / f"{name}.zip") as z:
                vfile = z.read(f"{name}/VERSION")
            entry = next(f for f in m["files"] if f["path"] == "VERSION")
            self.assertEqual((entry["bytes"], entry["sha256"]), (len(vfile), hashlib.sha256(vfile).hexdigest()))
            self.assertFalse(any(p.startswith(("tests/", ".github/", "lesson-inbox/")) for p in paths))
            sums = (dist / "SHA256SUMS").read_bytes().decode()
            self.assertEqual(sums, f"{hashlib.sha256(zip_bytes).hexdigest()}  {name}.zip\n"
                                   f"{hashlib.sha256(m_bytes).hexdigest()}  {name}.manifest.json\n")


if __name__ == "__main__":
    unittest.main()
