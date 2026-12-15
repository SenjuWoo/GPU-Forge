"""Offline tests for the command surface: the gate, the GPU lock, usage errors, elevation, doctor
and the truth rules of 0.2.0. No GPU, no admin, no network."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))   # sibling helpers, also under 'python -m unittest tests.test_cli'

from gpuforge import bench, cli, doctor, lock, persist, presets, setup, unlock, util, verify  # noqa: E402
from gpuforge.util import write_json  # noqa: E402
from test_core import run_cli  # noqa: E402
from test_safety import IDENT, Home  # noqa: E402


class Gate(Home):
    def test_quick_gate_is_clean_on_this_tree(self):
        r = verify.run(quick=True)
        self.assertEqual(r["failures"], [])
        self.assertGreater(next(c for c in r["checks"] if c["check"] == "docs-commands")["detail"]["commands_checked"], 30)

    def test_a_command_the_parser_does_not_have_is_a_failure(self):
        p = cli.build_parser()
        for good in ("doctor", "preset list | apply <id> | firestorm --slot 1=<id>", "tune --quick --budget 8", "<command>",
                     "unlock install --mode partition|usb [--drive E:] --confirm   # elevated", 'plan "<what the user asked for>"'):
            self.assertIsNone(verify.command_problem(p, good), good)
        for bad in ("tunes", "preset aply x", "tune --qick", "preset list | apply <id> --force"):
            self.assertTrue(verify.command_problem(p, bad), bad)
        self.assertEqual(verify.commands_in("run `gpuforge doctor` then\n```\ngpuforge tune  # long\nother\n```\n`not gpuforge x`"),
                         [(1, "doctor"), (3, "tune  # long")])

    def test_command_reports_failures_with_exit_1(self):
        real = verify.run
        verify.run = lambda quick=False: {"quick": quick, "checks": [], "skipped": [], "failures": [{"check": "x", "file": "f", "cause": "c"}]}
        try:
            code, doc = run_cli("verify", "--quick")
        finally:
            verify.run = real
        self.assertEqual((code, doc["ok"], doc["data"]["failures"][0]["file"]), (1, False, "f"))


class Usage(Home):
    def test_usage_errors_exit_2_and_name_the_subcommand(self):
        for argv in (["oc", "set"], ["oc", "set", "--mem", "100", "--mem-firestorm", "50"], ["tune", "--phases", "bogus"],
                     ["tune", "--budget", "-1"], ["tune", "--budget", "nan"], ["preset"], ["nope"]):
            code, doc = run_cli(*argv)
            self.assertEqual((code, doc["ok"]), (2, False), argv)
            self.assertTrue(doc["errors"][0]["fix"], argv)
        _, doc = run_cli("oc", "set", "--mem", "100", "--mem-firestorm", "50")
        self.assertIn("gpuforge oc set", doc["errors"][0]["fix"])

    def test_capabilities_list_what_the_parser_accepts(self):
        _, doc = run_cli("capabilities", "--full")
        cmds = {c["command"]: c for c in doc["data"]["commands"]}
        self.assertLessEqual({"--quick", "--budget", "--no-lock"}, set(cmds["tune"]["options"]))
        self.assertIn("--slot", cmds["preset"]["sub"]["firestorm"]["options"])
        self.assertIn("verify", cmds)

    def test_a_request_no_route_matches_says_so(self):
        _, doc = run_cli("plan", "make me a sandwich")
        self.assertFalse(doc["data"]["matched"])
        self.assertTrue(doc["gaps"])


class GpuLock(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("UABS_LOCK_DIR")
        os.environ["UABS_LOCK_DIR"] = self.tmp.name
        self.file = Path(self.tmp.name) / "gpu.json"

    def tearDown(self):
        if self.old is None:
            os.environ.pop("UABS_LOCK_DIR", None)
        else:
            os.environ["UABS_LOCK_DIR"] = self.old
        self.tmp.cleanup()

    def test_held_lock_refuses_a_second_load_and_is_released(self):
        with lock.gpu("first run") as held:
            self.assertTrue(held)
            self.assertEqual(util.load_json(self.file)["resource"], "gpu")
            with self.assertRaises(util.ForgeError) as cm:
                with lock.gpu("second run"):
                    self.fail("two loads on one GPU")
            self.assertEqual(cm.exception.code, 3)
            self.assertIn("first run", str(cm.exception))
            with lock.gpu("forced", enabled=False) as forced:
                self.assertFalse(forced)
            self.assertTrue(self.file.exists(), "--no-lock must not release the holder's lock")
        self.assertFalse(self.file.exists())

    def test_a_lock_being_written_is_not_taken_over(self):
        self.file.write_text("", encoding="utf-8")
        with self.assertRaises(util.ForgeError):
            with lock.gpu("second"):
                self.fail("took a lock another run was creating")
        os.utime(self.file, (time.time() - 60, time.time() - 60))
        with lock.gpu("later") as held:
            self.assertTrue(held)

    @unittest.skipUnless(os.name == "nt", "Windows process rights")
    def test_a_holder_this_process_may_not_query_is_alive(self):
        self.assertTrue(lock._alive(4), "the System process: OpenProcess is denied, which is not 'gone'")
        self.assertFalse(lock._alive(2 ** 22 + 12345))

    def test_stale_lock_is_taken_over(self):
        for rec in ({"holder": "expired", "pid": os.getpid(), "expires": time.time() - 5},
                    {"holder": "dead", "pid": 2 ** 22 + 12345, "expires": time.time() + 999}, "not json"):
            self.file.write_text(rec if isinstance(rec, str) else util.json.dumps(rec), encoding="utf-8")
            os.utime(self.file, (time.time() - 60, time.time() - 60))
            with lock.gpu("next") as held:
                self.assertTrue(held, rec)
                self.assertEqual(util.load_json(self.file)["holder"], "next")


class ElevatedEnvironment(unittest.TestCase):
    def test_forge_settings_reach_the_elevated_process(self):
        s = cli._elevated_script(["tune"], False, "T.json", {"GPUFORGE_TORCH_PYTHON": "C:\\a b\\python.exe", "UABS_LOCK_DIR": "L",
                                                              "PATH": "not-forwarded", "GPUFORGE_X;calc": "1", "GPUFORGE_EMPTY": ""})
        self.assertIn("$env:GPUFORGE_TORCH_PYTHON='C:\\a b\\python.exe'; ", s)
        self.assertIn("$env:UABS_LOCK_DIR='L'; ", s)
        for absent in ("not-forwarded", "calc", "GPUFORGE_EMPTY"):
            self.assertNotIn(absent, s)


class Truth(Home):
    def test_a_receipt_for_another_pin_is_not_a_reproduced_build(self):
        pin = unlock.lock()["ada-windows"]
        good = {"reproduced": True, "commit": pin["commit"], "built_sha256": pin["efi_sha256"]}
        for rec, ok in ((good, True), ({**good, "commit": "0" * 40}, False), ({**good, "built_sha256": "0" * 64}, False),
                        ({**good, "reproduced": False}, False), ([], False)):
            write_json(util.sub("build") / "receipt.json", rec)
            self.assertEqual(unlock.receipt_state()[0], ok, rec)
            self.assertEqual(setup.efi_ready(), ok)
        (util.sub("build") / "receipt.json").unlink()
        self.assertFalse(unlock.receipt_state()[0])

    def test_the_logon_task_must_run_an_absolute_existing_launcher(self):
        exe = persist._launcher().split('"')[1]
        self.assertTrue(os.path.isabs(exe), exe)
        here = str(Path(__file__).resolve())
        self.assertIsNone(persist.task_problem({"Task To Run": f'"{here}" persist run', "Last Result": "0"}))
        self.assertIsNone(persist.task_problem({}))
        for info in ({"Task To Run": '".\\gpuforge.cmd" persist run', "Last Result": "1"},
                     {"Task To Run": f'"{here}.gone" persist run', "Last Result": "0"},
                     {"Task To Run": f'"{here}" persist run', "Last Result": "1"}):
            self.assertTrue(persist.task_problem(info), info)

    def test_another_boards_presets_are_proposals(self):
        other = {"pci": {"device_id": "10de:2702", "subsystem": "ffff:ffff"}}
        mine = presets.match({"pci": {"device_id": "10de:2702", "subsystem": "19da:4702"}})
        theirs = presets.match(other)
        self.assertTrue(any(p["tier"] == "measured" for p in mine))
        self.assertEqual(len(theirs), len(mine))
        self.assertFalse([p["id"] for p in theirs if p["tier"] == "measured" or "validated" in p])
        self.assertTrue(all(p.get("measured_on_board") == "19da:4702" for p in theirs if p["tier"] == "proposed" and "measured on board" in p.get("note", "")))

    def test_a_quick_sweep_is_not_preset_evidence(self):
        rec = {"core": {"recommended": 200}, "mem": {"recommended_nvml": 2000}}
        self.earlier("tune-20000101-000000.json", [], recommendation=rec, quick=True)
        self.assertEqual(presets.latest_recommendations(IDENT)[0], {})
        self.earlier("tune-20000101-000001.json", [], recommendation=rec)
        self.assertEqual(presets.latest_recommendations(IDENT)[0], rec)
        cut = {"core": {"recommended": 0}, "mem": {"recommended_nvml": 500}}
        self.earlier("tune-20000101-000002.json", [], recommendation=cut, budget_min=1, skipped=["core +30 (time budget)", "mem +3000 (quick)"])
        os.utime(self.results / "tune-20000101-000002.json", (time.time() + 5, time.time() + 5))
        got = presets.latest_recommendations(IDENT)[0]
        self.assertEqual((got["core"], got["mem"]), (rec["core"], cut["mem"]), "only the phase the budget cut short is ignored")

    def test_the_log_rotates(self):
        f = util.sub("logs") / "gpuforge.jsonl"
        f.write_bytes(b"x" * util.LOG_MAX_BYTES)
        util.log("after")
        self.assertEqual(f.with_name("gpuforge.jsonl.1").stat().st_size, util.LOG_MAX_BYTES)
        self.assertIn("after", f.read_text(encoding="utf-8"))
        self.assertLess(f.stat().st_size, 200)

    @unittest.skipUnless(os.name == "nt", "Windows event log")
    def test_an_unreadable_event_log_is_an_error_not_an_empty_one(self):
        with self.assertRaises(util.ForgeError):
            util.win_events("LogName='gpuforge-no-such-log'")

    @unittest.skipUnless(os.name == "nt", "Windows system checks")
    def test_doctor_never_shows_an_unread_state_as_off(self):
        from gpuforge import system
        saved = (bench.find_torch_python, system.secure_boot, system.fast_startup, system.bitlocker_c)
        bench.find_torch_python = lambda: None
        system.secure_boot = system.fast_startup = lambda: None
        system.bitlocker_c = lambda: (_ for _ in ()).throw(util.ForgeError("no PowerShell"))
        try:
            r = doctor.run()
        finally:
            bench.find_torch_python, system.secure_boot, system.fast_startup, system.bitlocker_c = saved
        by = {c["name"]: c for c in r["checks"]}
        for name in ("secure-boot", "fast-startup", "bitlocker"):
            self.assertEqual(by[name]["status"], "warn", name)
            self.assertNotIn(" off", by[name]["detail"], name)
        real = system.powershell
        system.powershell = lambda *a, **k: ""   # what a timed-out or failed PowerShell start returns
        try:
            self.assertEqual(system.bitlocker_c()["state"], "unknown")
        finally:
            system.powershell = real
        self.assertEqual(by["torch-python"]["status"], "warn")
        self.assertEqual(set(r["groups"]), {c["group"] for c in r["checks"]})
        self.assertEqual(r["groups"]["system"], "warn")
