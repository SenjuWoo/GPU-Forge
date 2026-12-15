"""The fleet bar this forge claims in AGENTS.md, each claim tested: usage errors under --json, bounded
listings, --help that starts nothing, version mirrors the release needs, the doctor's install picture,
files the docs name are in the release archive, and public text that names no person or machine.
Offline: no GPU, no admin, no network."""
import getpass
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "tools"))

from gpuforge import __version__, bench, cli, doctor, util, verify  # noqa: E402
from test_core import run_cli  # noqa: E402

import build_release  # noqa: E402

CEILING = cli.LISTING_CEILING


def cli_proc(*args, timeout=120):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONPATH=str(ROOT / "src"))
    return subprocess.run([sys.executable, "-m", "gpuforge", *args], cwd=ROOT, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)


def size(doc) -> int:
    return len((json.dumps(doc, default=str) + "\n").encode("utf-8"))


def _git_checkout():
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True).returncode == 0
    except OSError:
        return False


class UsageEnvelope(unittest.TestCase):
    def test_usage_errors_are_one_json_envelope_exit_2_stderr_empty(self):
        for argv, nxt in ((["docter", "--json"], "gpuforge doctor --help"),
                          (["no-such-thing-xyz", "--json"], "gpuforge capabilities"),
                          (["oc", "set", "--json"], "gpuforge oc set --help"),
                          (["tune", "--budget", "nan", "--json"], "gpuforge tune --help"),
                          (["preset", "firestorm", "--slot", "x", "--json"], "gpuforge preset firestorm --help"),
                          (["events", "--hours", "0", "--json"], "gpuforge events --help"),
                          (["--json"], "gpuforge --help")):
            r = cli_proc(*argv)
            self.assertEqual(r.returncode, 2, (argv, r.stdout))
            self.assertEqual(r.stderr, "", argv)
            self.assertEqual(len(r.stdout.strip().splitlines()), 1, argv)
            doc = json.loads(r.stdout)
            self.assertFalse(doc["ok"])
            self.assertTrue(doc["error"] and doc["fix"], argv)
            self.assertEqual(doc["next"], nxt, argv)
            self.assertEqual(doc["errors"][0]["next"], nxt)

    def test_help_and_version_start_nothing(self):
        r = cli_proc("--help")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        for flag in ("--json", "--pretty", "--elevate"):
            self.assertIn(flag, r.stdout)
        r = cli_proc("--version")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, f"gpuforge {__version__}"))
        for sub in (["tune", "--help"], ["unlock", "install", "--help"], ["oc", "set", "--help"]):
            r = cli_proc(*sub)
            self.assertEqual(r.returncode, 0, sub)
            self.assertIn("usage:", r.stdout)


class Listings(unittest.TestCase):
    def test_capabilities_is_brief_by_default_and_full_on_request(self):
        code, brief = run_cli("capabilities")
        self.assertEqual(code, 0)
        self.assertLess(size(brief), CEILING)
        self.assertGreaterEqual(len(brief["data"]["commands"]), 14)
        self.assertNotIn("sub", brief["data"]["commands"][0])
        self.assertIn("--full", brief["data"]["next"])
        _, full = run_cli("capabilities", "--full")
        tune = next(c for c in full["data"]["commands"] if c["command"] == "tune")
        self.assertIn("--budget", tune["options"])
        self.assertEqual({c["command"] for c in brief["data"]["commands"]}, {c["command"] for c in full["data"]["commands"]})

    def test_facts_plan_and_results_stay_under_the_ceiling(self):
        _, facts = run_cli("facts")
        self.assertLess(size(facts), CEILING)
        self.assertTrue(all("source" not in f for f in facts["data"]["facts"]))
        _, full = run_cli("facts", "--full")
        self.assertTrue(all(f["source"] for f in full["data"]["facts"]))
        self.assertEqual(len(full["data"]["facts"]), len(facts["data"]["facts"]))
        for argv in (["plan", "unlock tensor cores"], ["plan", "overclock and undervolt for games"], ["card", "--pci", "10de:2702"],
                     ["preset", "list", "--all"]):
            _, doc = run_cli(*argv)
            self.assertLess(size(doc), CEILING, argv)

    def test_events_default_listing_is_bounded_even_at_its_worst(self):
        worst = [{"TimeCreated": "2026-12-15T01:18:31", "ProviderName": "Microsoft-Windows-WER-SystemErrorReporting",
                  "Id": 1001, "LevelDisplayName": "Error", "Message": "x" * 200} for _ in range(cli.EVENTS_FULL + 1)]
        seen = []

        def fake(filter_ht, pipeline="", timeout=60):
            seen.append(pipeline)
            n = int(re.search(r"Select-Object -First (\d+)", pipeline).group(1))
            return worst[:n]
        real = util.win_events
        util.win_events = fake
        try:
            _, brief = run_cli("events", "--hours", "24")
            _, full = run_cli("events", "--hours", "24", "--full")
        finally:
            util.win_events = real
        self.assertLess(size(brief), CEILING)
        self.assertEqual(len(brief["data"]["events"]), cli.EVENTS_BRIEF)
        self.assertTrue(brief["data"]["truncated"])
        self.assertIn("--limit", brief["data"]["next"])
        self.assertEqual(len(full["data"]["events"]), cli.EVENTS_FULL)
        self.assertEqual(len(full["data"]["events"][0]["Message"]), 200)

    def test_doctor_stays_under_the_ceiling(self):
        saved = bench.find_torch_python
        bench.find_torch_python = lambda: None
        try:
            _, doc = run_cli("doctor")
        finally:
            bench.find_torch_python = saved
        self.assertLess(size(doc), CEILING)


class VersionMirrors(unittest.TestCase):
    def fails(self, files, version="9.9.9"):
        with tempfile.TemporaryDirectory() as d:
            for name, text in files.items():
                (Path(d) / name).write_text(text, encoding="utf-8")
            out = []
            verify._check_version(Path(d), lambda check, file, cause: out.append((check, file)), version)
            return out

    def test_the_mirrors_the_release_needs(self):
        good = {"VERSION": "9.9.9\n", "CHANGELOG.md": "# Changelog\n\n## [9.9.9] - 2026-01-01\n\nx\n",
                "STATE.md": "# STATE\n\n- **Version:** 9.9.9 (x)\n", "QUALITY.md": "# Quality\n\nVersion: 9.9.9\n"}
        self.assertEqual(self.fails(good), [])
        self.assertEqual(self.fails({**good, "CHANGELOG.md": "## 9.9.9 - 2026-01-01\n"}), [("version", "CHANGELOG.md")])
        self.assertEqual(self.fails({**good, "STATE.md": "- **Version:** 9.9.8\n"}), [("version", "STATE.md")])
        self.assertEqual(self.fails({**good, "QUALITY.md": "Version: 9.9.8\n"}), [("version", "QUALITY.md")])
        self.assertEqual(self.fails({**good, "STATE.md": "no version line\n"}), [("version", "STATE.md")])
        files = dict(good)
        del files["STATE.md"], files["QUALITY.md"]
        self.assertEqual(self.fails(files), [], "an installed archive has no STATE.md or QUALITY.md")

    def test_verify_and_the_release_builder_read_the_same_heading(self):
        for text, found in (("## [9.9.9] - 2026-01-01\nbody\n", True), ("## 9.9.9 - 2026-01-01\nbody\n", False),
                            ("## [9.9.90] - x\nbody\n", False), ("## [9.9.9]\nbody\n", True)):
            self.assertEqual(bool(re.search(verify.changelog_heading("9.9.9"), text, re.M)), found, text)
            self.assertEqual(build_release.changelog_section(text, "9.9.9") is not None, found, text)


class InstallPicture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.root, self.state, self.home = t / "root", t / "state", t / "home"
        (self.root / "skills" / "gpu-forge").mkdir(parents=True)
        (self.root / "skills" / "gpu-forge" / "SKILL.md").write_bytes(b"skill v2\n")
        self.state.mkdir()
        self.copy = self.home / ".claude" / "skills" / "gpu-forge"
        self.copy.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def checks(self, record=None, environ=None):
        if record is not None:
            (self.state / "install.json").write_text(json.dumps(record), encoding="utf-8-sig")
        return {(c["name"], c["status"]): c for c in
                doctor.install_checks(self.state, self.home, self.root, environ=environ or {})}

    def test_skill_drift_is_found_by_content_not_by_version(self):
        (self.copy / "SKILL.md").write_bytes(b"skill v1\n")
        rec = {"root": str(self.root), "version": __version__,
               "launcher": str(self.root / "SKILL-launcher.cmd"), "skills": [str(self.copy)]}
        (self.root / "SKILL-launcher.cmd").write_text("x")
        c = self.checks(rec)
        self.assertIn(("skill-drift", "warn"), c)
        self.assertIn("SKILL.md", c[("skill-drift", "warn")]["detail"])
        self.assertIn("-Skills", c[("skill-drift", "warn")]["fix"])
        self.assertIn(("install-record", "pass"), c)
        (self.copy / "SKILL.md").write_bytes(b"skill v2\n")
        self.assertIn(("skill-drift", "pass"), self.checks())
        (self.copy / "extra.md").write_bytes(b"left over\n")
        self.assertIn(("skill-drift", "warn"), self.checks())

    def test_paths_that_are_gone_and_a_stale_record_are_named(self):
        c = self.checks({"root": str(self.root / "moved-away"), "launcher": str(self.root / "gone.cmd"), "version": "0.0.1"})
        self.assertIn("configured path no longer exists", c[("install-record", "warn")]["detail"])
        (self.root / "l.cmd").write_text("x")
        c = self.checks({"root": str(self.root), "launcher": str(self.root / "l.cmd"), "version": "0.0.1"})
        self.assertIn("install record says 0.0.1", c[("install-record", "warn")]["detail"])
        c = self.checks(environ={"GPUFORGE_ZIG": str(self.root / "no-zig.exe")})
        self.assertIn(("configured-path", "warn"), c)
        self.assertFalse([k for k in c if k[1] == "fail"], "the install picture never turns the forge red")

    def test_no_record_is_information_not_a_warning(self):
        c = self.checks()
        self.assertIn(("install-record", "info"), c)


class AgentSurface(unittest.TestCase):
    def test_agents_md_is_the_one_home(self):
        self.assertEqual((ROOT / "CLAUDE.md").read_text(encoding="utf-8").strip(), "@AGENTS.md")
        self.assertLess(len((ROOT / "AGENTS.md").read_bytes()), 6 * 1024)
        skill = (ROOT / "skills" / "gpu-forge" / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("Agent contract (all forges)", skill)
        self.assertNotIn("``", skill)
        self.assertIn("AGENTS.md", skill)
        self.assertIn("gpuforge capabilities", skill)


class WindowsRules(unittest.TestCase):
    def test_a_powershell_7_module_path_does_not_reach_windows_powershell(self):
        env = util.ps_env({"PSModulePath": "C:\\pwsh7\\Modules", "PATH": "p", "psmodulepath": "x"})
        self.assertEqual(env, {"PATH": "p"})

    def test_replace_waits_out_a_short_hold_on_the_target(self):
        calls = []
        real = util.os.replace

        def flaky(src, dst):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError(5, "Access is denied")
            return real(src, dst)
        with tempfile.TemporaryDirectory() as d:
            util.os.replace = flaky
            try:
                util.write_json(Path(d) / "x.json", {"a": 1})
            finally:
                util.os.replace = real
            self.assertEqual(util.load_json(Path(d) / "x.json"), {"a": 1})
        self.assertEqual(len(calls), 3)


@unittest.skipUnless(_git_checkout(), "needs the git checkout")
class PublicText(unittest.TestCase):
    """Public tracked text names only SenjuWoo: no person, user name, home folder or drive layout."""

    def needles(self):
        out = set()
        user = (os.environ.get("USERNAME") or os.environ.get("USER") or getpass.getuser() or "").strip()
        if len(user) >= 3 and user.lower() not in {"runner", "runneradmin", "root", "user", "admin", "administrator"}:
            out.add(re.compile(rf"(?i)(?<![A-Za-z0-9]){re.escape(user)}(?![A-Za-z0-9])"))
        for p in {str(Path.home()), str(ROOT.parent)}:
            if len(p) > 4:
                for form in {p, p.replace("\\", "/")}:
                    out.add(re.compile(re.escape(form), re.I))
        out.add(re.compile(r"(?i)\b[A-Z]:\\Users\\(?!<|%|\{|\$)[A-Za-z0-9._ -]+"))
        out.add(re.compile(r"(?i)/(?:c|mnt/c)/Users/[A-Za-z0-9._-]+"))
        return out

    def test_tracked_text_leaks_no_person_or_machine(self):
        files = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True).stdout.decode("utf-8").split("\0")
        needles = self.needles()
        hits = []
        for rel in filter(None, files):
            p = ROOT / rel
            try:
                data = p.read_bytes()
            except OSError:
                continue
            if b"\0" in data[:4096]:
                continue   # binary (images)
            text = data.decode("utf-8", "replace")
            for rx in needles:
                m = rx.search(text)
                if m:
                    hits.append(f"{rel}: {m.group(0)!r}")
        self.assertEqual(hits, [])


@unittest.skipUnless(_git_checkout(), "needs the git checkout")
class DocumentedFilesShip(unittest.TestCase):
    """Every repository file AGENTS.md, README.md, the skill or docs/ name is in the release archive,
    except the maintainer records that build_release refuses to ship (they are named as checkout-only)."""
    DOCS = ("AGENTS.md", "README.md", "skills/gpu-forge/SKILL.md", "SECURITY.md", "docs/TUNING.md", "docs/UNLOCK.md")
    REPO_ONLY = ("STATE.md", "PLAN.md", "VALIDATION.md", "QUALITY.md", "tests/", ".github/", "tools/build_release.py",
                 "WORKSPACE_OWNERSHIP.md")

    def named(self):
        tracked = set(subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split())
        out = {}
        for doc in self.DOCS:
            for tok in re.findall(r"`([^`\s]+)`|\]\(([^)\s#]+)", (ROOT / doc).read_text(encoding="utf-8")):
                rel = (tok[0] or tok[1]).strip().lstrip("./").replace("\\", "/").rstrip(":,.")
                if rel in tracked or any(t.startswith(rel.rstrip("/") + "/") for t in tracked if rel.endswith("/")):
                    out.setdefault(rel, doc)
        return out

    def test_named_files_are_not_export_ignored(self):
        named = self.named()
        self.assertIn("forge_mcp.py", named)
        for rel in self.REPO_ONLY:
            self.assertTrue(any(rel == m or rel.startswith(m) or m.startswith(rel) for m in build_release.MUST_NOT),
                            f"{rel} is called checkout-only but build_release does not refuse to ship it")
        r = subprocess.run(["git", "check-attr", "export-ignore", "--", *named], cwd=ROOT, capture_output=True, text=True)
        ignored = {line.split(":")[0] for line in r.stdout.splitlines() if line.endswith(": set")}
        bad = sorted(f"{rel} (named in {named[rel]})" for rel in ignored
                     if not any(rel == x or rel.startswith(x) for x in self.REPO_ONLY))
        self.assertEqual(bad, [])
        must = set(build_release.MUST_HAVE)
        self.assertIn("forge_mcp.py", must)
        self.assertIn("AGENTS.md", must)
