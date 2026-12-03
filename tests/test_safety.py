"""Offline safety tests for the tuner: fake NVML, fake worker, no GPU, no admin.

They pin the rules that a real sweep broke on the reference card: tuned values live only
under load, stock clocks before the event-log read, ramp ceilings, failure memory across
runs, crash journal, and the guarded logon apply. Each test is written so that removing
the behaviour it names makes it fail.
"""
import base64
import contextlib
import ctypes
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from gpuforge import bench, cli, nvml, persist, presets, tune, util  # noqa: E402
from gpuforge.util import load_json, write_json  # noqa: E402

IDENT = {"name": "Test GPU", "vbios": "0", "driver": "0", "vram_mib": 16000,
         "pci": {"device_id": "10de:2702", "device": "2702", "subsystem": "19da:4702"}}


class FakeNvml:
    def __init__(self, events, core=165, mem=500, busy=0.0, refuse=()):
        self.ev, self.core, self.mem, self.lock, self.power_w = events, core, mem, None, 320.0
        self.busy, self.refuse = busy, set(refuse)

    def status(self):
        return {"identity": IDENT, "core_offset": {"offset": self.core}, "mem_offset_nvml": {"offset": self.mem},
                "power": {"limit_w": self.power_w}}

    def power(self):
        return {"max_w": 352.0, "default_w": 320.0, "limit_w": self.power_w}

    def set_power(self, w):
        self.power_w = w

    def idle_utilization(self, seconds=2.0):
        self.ev.append(("idle-check", self.core, self.mem))
        return self.busy

    def apply(self, core=None, mem_nvml=None, power_w=None, lock_max=None, unlock=False):
        if mem_nvml is not None:
            if "mem" in self.refuse and mem_nvml == 0:
                raise util.ForgeError("NVML refused the memory write")
            self.mem = mem_nvml
        if core is not None:
            self.core = core
        if power_w is not None:
            self.power_w = power_w
        self.lock = lock_max or (None if unlock else self.lock)
        self.ev.append(("apply", self.core, self.mem, self.lock))
        return {}


def make_deps(events, mem_fail_at=None, core_fail_at=None, nvml=None, seen=None, runner_error=None, result=None, lower=True):
    n = nvml or FakeNvml(events)

    def runner(args, label, out, raise_fn, lower_fn, **kw):
        if seen is not None:
            seen.append({"args": list(args), "kw": kw, "journal": load_json(tune.journal_path())})
        events.append(("ready", n.core, n.mem))          # load is up, offsets still stock
        raise_fn()
        events.append(("test", n.core, n.mem, n.lock))
        if runner_error:
            raise runner_error                           # e.g. the worker process could not be started
        bad = (mem_fail_at is not None and n.mem >= mem_fail_at) or (core_fail_at is not None and n.core >= core_fail_at)
        res = result or {"fp16": 100.0, "membw": 600.0, "fp16_tel": {"power_avg_w": 250.0, "gr_mhz_avg": 2900},
                         "errors": {"gemm_mismatch": 5 if bad else 0, "mem_mismatch": 0}}
        if lower:
            lower_fn()
        events.append(("released", n.core, n.mem))
        return res

    def resets(epoch):
        events.append(("eventlog", n.core, n.mem))
        return []
    return {"nvml": n, "runner": runner, "resets": resets}


def tested(ev):
    return [e for e in ev if e[0] == "test"]


class Home(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("GPUFORGE_HOME")
        os.environ["GPUFORGE_HOME"] = self.tmp.name
        self.results = Path(self.tmp.name) / "results"
        self._shutdowns = persist.unclean_shutdowns_since
        persist.unclean_shutdowns_since = lambda epoch: []   # no test reads this machine's System log

    def dead_sweep(self, mem=3500, epoch=1.0):
        """The journal a sweep left behind when the system went down (epoch 1.0 = before this boot)."""
        self.results.mkdir(parents=True, exist_ok=True)
        write_json(tune.journal_path(), {"file": str(self.results / "tune-20000101-000000.json"), "label": "x", "identity": IDENT,
                                         "pid": 4, "epoch": epoch, "t": "2000-01-01T00:00:00",
                                         "pending": {"phase": "mem", "core": 0, "mem_nvml": mem, "lock_max": None}})

    def tearDown(self):
        persist.unclean_shutdowns_since = self._shutdowns
        if self.old is None:
            os.environ.pop("GPUFORGE_HOME", None)
        else:
            os.environ["GPUFORGE_HOME"] = self.old
        self.tmp.cleanup()

    def earlier(self, name, steps, **doc):
        self.results.mkdir(parents=True, exist_ok=True)
        write_json(self.results / name, {"identity": IDENT, "steps": steps, **doc})

    def earlier_failure(self, phase, **vals):
        self.earlier("tune-20000101-000000.json", [{"phase": phase, "core": 0, "mem_nvml": 0, "unstable": True, **vals}])


class LoadGating(Home):
    def test_tuned_values_only_under_load(self):
        ev = []
        r = tune.run(label="t", deps=make_deps(ev), wait_idle_min=0.1)
        self.assertTrue(r["restored"])
        # everything observed outside a test window must be at stock clocks
        for e in ev[:-1]:  # the last apply is the restore of the user's own values
            if e[0] in ("idle-check", "ready", "eventlog", "released"):
                self.assertEqual((e[1], e[2]), (0, 0), e)
        self.assertEqual(ev[-1][:3], ("apply", 165, 500), "the user's original offsets come back at the end")
        self.assertEqual(ev[0][0], "apply", "the card goes to stock before the first idle check")
        self.assertFalse(tune.journal_path().exists(), "a finished sweep leaves no journal")

    def test_step_lowers_even_when_the_runner_does_not(self):
        """Backstop: a runner that returns (or raises) with the values still raised."""
        for kw in ({"lower": False}, {"runner_error": OSError("could not start the worker")}):
            ev = []
            tune.run(phases=("core",), core_max=100, deps=make_deps(ev, **kw), wait_idle_min=0.1)
            for i, e in enumerate(ev):
                if e[0] == "eventlog":
                    self.assertEqual((e[1], e[2]), (0, 0), f"stock clocks before the System log is read ({kw})")

    def test_runner_failure_is_inconclusive_not_a_recorded_failure(self):
        ev = []
        r = tune.run(phases=("mem",), deps=make_deps(ev, runner_error=OSError("no worker")), wait_idle_min=0.1)
        d = load_json(r["file"])
        self.assertEqual(len(d["steps"]), 1, "the ramp stops at a step it could not judge")
        self.assertFalse(d["steps"][0]["unstable"])
        self.assertIn("OSError", d["steps"][0]["inconclusive"])
        self.assertTrue(any("inconclusive" in w for w in r["warnings"]))
        self.assertEqual(tune.known_limits(IDENT), {"mem_fail_nvml": None, "core_fail": None},
                         "an infrastructure failure must not lower later ceilings")
        oom = {"worker": {"error": "CUDA out of memory. Tried to allocate 4.00 GiB"}}
        r = tune.run(phases=("mem",), deps=make_deps([], result=oom), wait_idle_min=0.1)
        self.assertIn("out of GPU memory", load_json(r["file"])["steps"][0]["inconclusive"])
        self.assertIsNone(tune.known_limits(IDENT)["mem_fail_nvml"])

    def test_wrong_results_outrank_an_unreadable_event_log(self):
        """The log can take away a pass, never a failure the worker itself measured."""
        calls = []

        def log(epoch):
            calls.append(epoch)
            if len(calls) == 2:
                raise TimeoutError("the event log did not answer")
            return []
        deps = make_deps([], mem_fail_at=500)
        deps["resets"] = log
        r = tune.run(phases=("mem",), deps=deps, wait_idle_min=0.1)
        steps = load_json(r["file"])["steps"]
        self.assertEqual([(s["mem_nvml"], s["unstable"], s["inconclusive"]) for s in steps], [(0, False, None), (500, True, None)])
        self.assertEqual(tune.known_limits(IDENT)["mem_fail_nvml"], 500, "later ramps must stay below the corrupting value")

    def test_clean_step_with_an_unreadable_event_log_is_not_a_pass(self):
        def log(epoch):
            raise TimeoutError("the event log did not answer")
        deps = make_deps([])
        deps["resets"] = log
        r = tune.run(phases=("mem",), deps=deps, wait_idle_min=0.1)
        steps = load_json(r["file"])["steps"]
        self.assertEqual(len(steps), 1)
        self.assertFalse(steps[0]["unstable"])
        self.assertIn("unreadable", steps[0]["inconclusive"])
        self.assertEqual(r["recommendation"]["mem"]["recommended_nvml"], 0)

    def test_a_failure_at_stock_is_remembered(self):
        self.earlier_failure("core")   # the core ramp failed at +0
        self.assertEqual(tune.known_limits(IDENT), {"mem_fail_nvml": None, "core_fail": 0})

    def test_journal_is_on_disk_before_the_values_go_up(self):
        seen = []
        tune.run(phases=("mem",), mem_max=500, deps=make_deps([], seen=seen), wait_idle_min=0.1)
        self.assertEqual([s["journal"]["pending"]["mem_nvml"] for s in seen], [0, 500])
        self.assertEqual(seen[0]["journal"]["pid"], os.getpid())

    def test_steps_ask_for_precheck_and_first_error_stop(self):
        seen = []
        tune.soak({"id": "x", "core_offset": 100, "mem_offset_nvml": 0}, minutes=30, deps=make_deps([], seen=seen))
        a = seen[0]["args"]
        self.assertIn("--abort-on-error", a)
        self.assertGreater(float(a[a.index("--precheck") + 1]), 0)
        self.assertGreater(seen[0]["kw"]["timeout"], 30 * 60, "a long soak gets a timeout longer than itself")

    def test_memory_at_stock_core_and_default_ceiling(self):
        ev = []
        r = tune.run(phases=("mem",), deps=make_deps(ev), wait_idle_min=0.1)
        self.assertTrue(all(e[1] == 0 for e in tested(ev)), "memory is ramped at core +0")
        self.assertEqual(max(e[2] for e in tested(ev)), tune.MEM_MAX_DEFAULT)
        self.assertEqual(r["recommendation"]["mem"]["recommended_nvml"], 2000)

    def test_ramp_stops_at_first_failure(self):
        ev = []
        r = tune.run(phases=("mem", "core"), deps=make_deps(ev, mem_fail_at=2500, core_fail_at=240), wait_idle_min=0.1)
        mem_tests = [e[2] for e in tested(ev) if e[1] == 0 and e[2] > 0]
        self.assertEqual(max(mem_tests), 2500, "nothing above the first failing step is tried")
        self.assertEqual(r["recommendation"]["mem"]["recommended_nvml"], 500)   # min(2250-1000, 2500-2000)
        self.assertEqual(max(e[1] for e in tested(ev)), 240)
        self.assertEqual(r["recommendation"]["core"]["recommended"], 180)       # min(210-30, 240-60)

    def test_ceiling_stays_below_recorded_failures(self):
        self.earlier_failure("mem", mem_nvml=3000)
        ev = []
        r = tune.run(phases=("mem",), deps=make_deps(ev), wait_idle_min=0.1)
        self.assertEqual(r["ceilings"]["mem_nvml"], 2000)
        self.assertEqual(max(e[2] for e in tested(ev)), 2000)
        self.assertEqual(r["recommendation"]["mem"]["recommended_nvml"], 1000)  # min(2000-1000, 3000-2000)
        self.assertEqual(r["warnings"], [])

    def test_explicit_ceiling_past_a_failure_warns(self):
        self.earlier_failure("mem", mem_nvml=3000)
        r = tune.run(phases=("mem",), mem_max=2500, deps=make_deps([]), wait_idle_min=0.1)
        self.assertTrue(any("--mem-max 2500" in w and "failed before" in w for w in r["warnings"]))

    def test_core_ceiling_and_explicit_override_warns(self):
        self.earlier_failure("core", core=240)
        ev = []
        r = tune.run(phases=("core",), deps=make_deps(ev), wait_idle_min=0.1)
        self.assertEqual(max(e[1] for e in tested(ev)), 210)
        self.assertEqual(r["recommendation"]["core"]["recommended"], 180)
        r = tune.run(phases=("core",), core_max=240, deps=make_deps([]), wait_idle_min=0.1)
        self.assertTrue(any("failed before" in w for w in r["warnings"]), "going past a failure is allowed but said out loud")

    def test_busy_gpu_stops_the_sweep_and_restores(self):
        ev = []
        n = FakeNvml(ev, busy=60.0)
        with self.assertRaises(tune.ForgeError) as cm:
            tune.run(phases=("mem",), deps=make_deps(ev, nvml=n), wait_idle_min=0.01)
        self.assertEqual(cm.exception.code, 3)
        self.assertEqual(tested(ev), [], "nothing is tested while another program loads the GPU")
        self.assertEqual((n.core, n.mem), (165, 500))
        self.assertFalse(tune.journal_path().exists())

    def test_soak_tests_the_game_clock(self):
        ev = []
        r = tune.soak({"id": "gaming-max", "core_offset": 180, "mem_offset_nvml": 2000, "power_w": 352}, minutes=2, deps=make_deps(ev))
        t = tested(ev)
        self.assertEqual((t[0][1], t[0][2]), (180, 2500), "memory soaks 500 NVML above the preset (P2 vs P0)")
        self.assertTrue(r["passed"])
        self.assertTrue(Path(r["file"]).name.startswith("soak-"))

    def test_failed_soak_is_remembered_and_warned_about(self):
        r = tune.soak({"id": "g", "core_offset": 180, "mem_offset_nvml": 2000}, minutes=1, deps=make_deps([], core_fail_at=180))
        self.assertFalse(r["passed"])
        self.assertEqual(tune.known_limits(IDENT), {"mem_fail_nvml": 2500, "core_fail": 180})
        ev = []
        t = tune.run(phases=("mem", "core"), deps=make_deps(ev), wait_idle_min=0.1)
        self.assertEqual((t["ceilings"]["mem_nvml"], t["ceilings"]["core"]), (1500, 150))
        r = tune.soak({"id": "g", "core_offset": 180, "mem_offset_nvml": 2000}, minutes=1, deps=make_deps([]))
        self.assertEqual(len(r["warnings"]), 2, "soaking a value at a recorded failure is said out loud")


class QuickAndBudget(Home):
    def test_quick_runs_a_thinned_ramp_and_marks_the_file(self):
        full, quick = [], []
        tune.run(phases=("mem",), deps=make_deps(full), wait_idle_min=0.1)
        r = tune.run(phases=("mem",), quick=True, deps=make_deps(quick), wait_idle_min=0.1)
        self.assertLess(len(tested(quick)), len(tested(full)))
        self.assertTrue(r["quick"] and r["skipped"] and load_json(r["file"])["quick"])
        self.assertEqual(tested(quick)[-1][2], tested(full)[-1][2], "the top of the ramp is always tested")
        self.assertTrue(any("quick" in w for w in r["warnings"]))

    def test_a_spent_budget_runs_nothing_and_says_what_it_skipped(self):
        ev = []
        r = tune.run(budget_min=0, deps=make_deps(ev), wait_idle_min=0.1)
        self.assertEqual(tested(ev), [])
        self.assertTrue(r["restored"] and r["skipped"])
        self.assertEqual(ev[-1][:3], ("apply", 165, 500))
        self.assertTrue(any("time budget" in w for w in r["warnings"]))

    def test_undervolt_stops_at_the_first_cap_that_fails(self):
        ev = []
        deps = make_deps(ev)
        n, inner = deps["nvml"], deps["runner"]

        def runner(*a, **kw):
            res = inner(*a, **kw)
            capped = tested(ev)[-1][3] is not None
            return {**res, "errors": {"gemm_mismatch": 3 if capped else 0, "mem_mismatch": 0}}
        r = tune.run(phases=("uv",), deps={**deps, "runner": runner}, wait_idle_min=0.1)
        self.assertEqual(len([e for e in tested(ev) if e[3] is not None]), 1, "the failing offsets are not loaded at the next cap")
        self.assertIsNone(r["recommendation"]["uv"]["recommended_cap"])
        self.assertTrue(n.lock is None)


class LoweringFailure(Home):
    def test_each_value_is_lowered_on_its_own_and_the_journal_stays(self):
        ev = []
        n = FakeNvml(ev)
        deps = make_deps(ev, nvml=n)
        inner = deps["runner"]

        def runner(args, label, out, raise_fn, lower_fn, **kw):
            def raise_then_break():
                raise_fn()
                n.refuse.add("mem")      # from here on NVML refuses to lower the memory offset
            return inner(args, label, out, raise_then_break, lower_fn, **kw)
        deps["runner"] = runner
        with self.assertRaises(tune.ForgeError):
            tune.run(phases=("core",), core_steps=[100], deps=deps, wait_idle_min=0.1)
        self.assertEqual(n.core, 0, "a refused memory write must not leave the core offset raised")
        self.assertEqual(ev[-1][0], "apply", "no restore of the user's non-stock values is pushed at a card that would not go to stock")
        self.assertEqual(load_json(tune.journal_path())["pending"]["core"], 100, "the journal still names the step")
        alive, tune._alive = tune._alive, lambda j: False   # as seen once this process has exited
        self.addCleanup(setattr, tune, "_alive", alive)
        j = tune.interrupted()
        self.assertIsNotNone(j, "doctor and the logon guard must still see the unfinished sweep")
        self.assertIn("could not be put back", j["note"])
        self.assertIn("sweep", persist.guard({"preset": "daily"}, [], j))


class Rules(unittest.TestCase):
    def test_reference_card_crash_data(self):
        """The sweep that crashed the reference PC: clean to +3500, total corruption at +4000."""
        steps = [{"phase": "mem", "mem_nvml": m, "unstable": m >= 4000, "membw": 580 + m / 40}
                 for m in (0, 1000, 1500, 2000, 2500, 3000, 3500, 4000)]
        r = tune.recommend_mem(steps)
        self.assertEqual((r["last_pass_nvml"], r["first_fail_nvml"]), (3500, 4000))
        self.assertEqual(r["recommended_nvml"], 2000)
        # a later clean run to the default ceiling must not out-vote the recorded failure
        clean = [s for s in steps if s["mem_nvml"] <= 3000]
        self.assertEqual(tune.recommend_mem(clean, known_fail=4000)["recommended_nvml"], 2000)
        self.assertEqual(tune.recommend_mem(clean, known_fail=3250)["recommended_nvml"], 1250)
        self.assertEqual(tune.recommend_mem(clean)["recommended_nvml"], 2000, "last pass 3000 - 1000 with no failure known")

    def test_core_margins_are_independent(self):
        steps = [{"phase": "core", "core": c, "unstable": False} for c in (0, 100, 150, 180, 210)]
        self.assertEqual(tune.recommend_core(steps)["recommended"], 180)                 # last pass - 30
        self.assertEqual(tune.recommend_core(steps, known_fail=230)["recommended"], 170)  # failure - 60 wins
        self.assertEqual(tune.recommend_core(steps, known_fail=300)["recommended"], 180)

    def test_inconclusive_step_ends_the_passing_run(self):
        steps = [{"phase": "mem", "mem_nvml": 0, "unstable": False}, {"phase": "mem", "mem_nvml": 500, "unstable": False},
                 {"phase": "mem", "mem_nvml": 1000, "unstable": False, "inconclusive": "worker"},
                 {"phase": "mem", "mem_nvml": 1500, "unstable": False}]
        r = tune.recommend_mem(steps)
        self.assertEqual((r["last_pass_nvml"], r["first_fail_nvml"]), (500, None))

    def test_no_data_recommends_stock(self):
        self.assertEqual(tune.recommend_mem([])["recommended_nvml"], 0)
        self.assertEqual(tune.recommend_core([{"phase": "core", "core": 0, "unstable": True}])["recommended"], 0)

    def test_mem_steps(self):
        self.assertEqual(tune.mem_steps(2000), [0, 500, 1000, 1500, 2000])
        self.assertEqual(tune.mem_steps(3500)[-2:], [3250, 3500])

    def test_uv_caps_follow_the_measured_clock(self):
        self.assertEqual(tune.uv_caps({"fp16_tel": {"gr_mhz_avg": 2925}}), [2655, 2715, 2775, 2835])
        self.assertEqual(tune.uv_caps({}), tune.UV_CAPS)

    def test_uv_pick_keeps_ninety_percent_speed(self):
        ref = {"fp16": 110.0, "fp16_tel": {"power_avg_w": 330.0}, "core": 180, "mem_nvml": 2000}
        rows = [{"cap": 2640, "fp16": 93.0, "power_w": 220.0, "tflops_per_w": 0.4227},   # most efficient, too slow
                {"cap": 2760, "fp16": 100.0, "power_w": 262.0, "tflops_per_w": 0.3817},
                {"cap": 2820, "fp16": 106.0, "power_w": 288.0, "tflops_per_w": 0.3681}]
        r = tune.recommend_uv(ref, rows)
        self.assertEqual((r["recommended_cap"], r["core"]), (2760, 180))
        self.assertIsNone(tune.recommend_uv(ref, rows[:1])["recommended_cap"])

    def test_unstable_detection(self):
        self.assertFalse(bench.unstable({"fp16": 100.0, "errors": {"gemm_mismatch": 0, "mem_mismatch": 0}}))
        self.assertTrue(bench.unstable({"precheck": {"gemm_mismatch": 1, "mem_mismatch": 0}}))
        self.assertTrue(bench.unstable({"errors": {"gemm_mismatch": 0, "mem_mismatch": 3}}))
        self.assertTrue(bench.unstable({"worker": {"error": "CUDA error"}}))

    def test_durable_write_fsyncs_before_the_rename(self):
        calls, real_fsync, real_replace = [], os.fsync, os.replace
        os.fsync = lambda fd: (calls.append("fsync"), real_fsync(fd))[1]
        os.replace = lambda a, b: (calls.append("replace"), real_replace(a, b))[1]
        try:
            with tempfile.TemporaryDirectory() as d:
                write_json(Path(d) / "x.json", {"a": 1})
                self.assertEqual(load_json(Path(d) / "x.json"), {"a": 1})
        finally:
            os.fsync, os.replace = real_fsync, real_replace
        self.assertEqual(calls, ["fsync", "replace"])


class CrashJournal(Home):
    def journal(self, pending, epoch, pid=4, file=None):
        write_json(tune.journal_path(), {"file": str(file or self.results / "tune-20000101-000000.json"), "label": "x",
                                         "identity": IDENT, "pid": pid, "epoch": epoch, "t": "2000-01-01T00:00:00", "pending": pending})

    def test_crash_becomes_a_recorded_failure(self):
        self.results.mkdir(parents=True)
        tf = self.results / "tune-20000101-000000.json"
        tf.write_bytes(b"\x00" * 512)  # what a bugcheck left of the result file
        self.journal({"phase": "mem", "core": 0, "mem_nvml": 4000, "lock_max": None}, epoch=1.0)  # before this boot
        self.assertEqual(tune.interrupted()["pending"]["mem_nvml"], 4000)
        info = tune.absorb_crash()
        self.assertTrue(info["crashed"])
        self.assertTrue(tune.journal_path().exists(), "only a new sweep or 'oc reset' closes the journal")
        j = tune.interrupted()
        self.assertTrue(j["recorded"])
        self.assertEqual(j["pending"]["mem_nvml"], 4000, "doctor still names the step")
        self.assertEqual(tune.absorb_crash()["pending"]["mem_nvml"], 4000)
        d = load_json(tf)
        self.assertEqual(len(d["steps"]), 1, "a second look must not record the step twice")
        self.assertTrue(d["steps"][-1]["unstable"] and d["steps"][-1]["crash"])
        self.assertEqual(tune.known_limits(IDENT)["mem_fail_nvml"], 4000)
        self.assertTrue(tune.absorb_crash(clear=True)["crashed"])
        self.assertFalse(tune.journal_path().exists())
        self.assertEqual(tune.known_limits({"pci": {"device_id": "10de:2684", "subsystem": "0:0"}})["mem_fail_nvml"], None)

    def test_killed_sweep_is_inconclusive_not_a_failure(self):
        self.results.mkdir(parents=True)
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        real = tune._system_went_down
        tune._system_went_down = lambda epoch: False   # same boot, no unclean shutdown in the log
        try:
            self.journal({"phase": "mem", "core": 0, "mem_nvml": 500, "lock_max": None}, epoch=time.time(), pid=dead.pid)
            info = tune.absorb_crash()
        finally:
            tune._system_went_down = real
        self.assertFalse(info["crashed"])
        step = load_json(self.results / "tune-20000101-000000.json")["steps"][-1]
        self.assertFalse(step["unstable"])
        self.assertTrue(step["inconclusive"])
        self.assertIsNone(tune.known_limits(IDENT)["mem_fail_nvml"])

    def test_offsets_found_after_an_unfinished_sweep_are_not_restored(self):
        """The card may still hold the values the dead sweep was testing: never put those back at idle."""
        self.results.mkdir(parents=True)
        self.journal({"phase": "mem", "core": 0, "mem_nvml": 3500, "lock_max": None}, epoch=1.0)
        ev = []
        n = FakeNvml(ev, core=0, mem=3500)
        r = tune.run(phases=("core",), core_max=100, deps=make_deps(ev, nvml=n), wait_idle_min=0.1)
        self.assertEqual((n.core, n.mem), (0, 0))
        self.assertTrue(r["previous_sweep"]["crashed"])
        self.assertIn("original_not_restored", load_json(r["file"]))

    def test_a_sweep_that_cannot_start_keeps_the_distrust(self):
        """Not elevated, no torch, NVML down: whatever stops the next sweep, the unfinished one stays on record."""
        self.dead_sweep(3500)

        class Down(FakeNvml):
            def status(self):
                raise util.ForgeError("NVML is not available")
        with self.assertRaises(util.ForgeError):
            tune.run(phases=("core",), deps=make_deps([], nvml=Down([])), wait_idle_min=0.1)
        self.assertIsNotNone(tune.interrupted(), "the logon guard and doctor still see it")
        ev = []
        n = FakeNvml(ev, core=0, mem=3500)
        r = tune.run(phases=("core",), core_max=100, deps=make_deps(ev, nvml=n), wait_idle_min=0.1)
        self.assertEqual((n.core, n.mem), (0, 0), "the stale +3500 is not put back")
        self.assertIn("original_not_restored", load_json(r["file"]))
        self.assertTrue(r["previous_sweep"]["crashed"])
        self.assertIsNone(tune.interrupted(), "a finished sweep closes it")
        self.assertEqual(tune.known_limits(IDENT)["mem_fail_nvml"], 3500)

    def test_soak_reports_the_unfinished_sweep(self):
        self.dead_sweep(3500)
        n = FakeNvml([], core=0, mem=3500)
        r = tune.soak({"id": "daily", "core_offset": 100, "mem_offset_nvml": 0}, minutes=1, deps=make_deps([], nvml=n))
        self.assertTrue(r["previous_sweep"]["crashed"])
        self.assertEqual((n.core, n.mem), (0, 0))

    def test_unreadable_log_counts_as_a_crash(self):
        def down(epoch):
            raise OSError("the event log service is down")
        persist.unclean_shutdowns_since = down
        self.assertTrue(tune._system_went_down(time.time()))
        persist.unclean_shutdowns_since = lambda epoch: []
        self.assertFalse(tune._system_went_down(time.time()))
        self.assertTrue(tune._system_went_down(1.0), "a journal from before this boot needs no log")

    def test_running_sweep_is_not_absorbed(self):
        write_json(tune.journal_path(), {"file": "x", "pid": os.getpid(), "epoch": time.time(), "pending": None})
        self.assertIsNone(tune.interrupted())
        with self.assertRaises(tune.ForgeError):
            tune.absorb_crash()

    def test_reused_pid_is_not_a_running_sweep(self):
        write_json(tune.journal_path(), {"file": "x", "pid": os.getpid(), "pstart": 12345, "epoch": time.time(), "pending": None})
        self.assertIsNotNone(tune.interrupted(), "same pid, different process start time = a different process")

    def test_recommendations_skip_unreadable_contended_and_clamp(self):
        self.results.mkdir(parents=True)
        (self.results / "tune-20000101-000001.json").write_bytes(b"\x00" * 64)
        (self.results / "tune-20000101-000000.json").write_text("[1, 2]", encoding="utf-8")   # JSON, but not a result
        self.earlier("tune-20000101-000002.json", [{"phase": "mem", "core": 210, "mem_nvml": 4000, "unstable": True},
                                                   {"phase": "core", "core": 240, "mem_nvml": 0, "unstable": True}])
        self.earlier("tune-20000101-000003.json", [], recommendation={"mem": {"recommended_nvml": 3000}, "core": {"recommended": 210}})
        self.earlier("tune-20000101-000004.json", [], contended="GPU 60% busy",
                     recommendation={"mem": {"recommended_nvml": 500}, "core": {"recommended": 90}})
        rec, src = presets.latest_recommendations(IDENT, sorted(self.results.glob("tune-*.json")))
        self.assertEqual(src["mem"], "tune-20000101-000003.json", "a contended sweep is not evidence")
        self.assertEqual(rec["mem"]["recommended_nvml"], 2000)   # 4000 - 2000
        self.assertEqual(rec["core"]["recommended"], 180)        # 240 - 60
        self.assertIn("clamped", rec["mem"])
        self.assertIn("clamped", rec["core"])


class LogonGuard(Home):
    def test_guard(self):
        self.assertIsNone(persist.guard({"preset": "daily"}, [], None))
        self.assertIn("unclean", persist.guard({"preset": "daily"}, [{"ProviderName": "EventLog", "Id": 6008, "t": "x"}], None))
        self.assertIn("sweep", persist.guard({"preset": "daily"}, [], {"pending": {}}))
        self.assertIn("tripped", persist.guard({"preset": "daily", "tripped": {"reason": "r"}}, [], None))

    def test_crash_trips_and_stays_tripped_until_rearmed(self):
        write_json(persist.state_path(), {"preset": "gaming-max", "armed_epoch": 1.0, "tripped": None})
        applied = []
        fake = lambda name: applied.append(name) or {"preset": name}
        r = persist.run(nvml_apply=fake, shutdowns=[{"ProviderName": "Microsoft-Windows-Kernel-Power", "Id": 41, "t": "x"}], journal=False)
        self.assertFalse(r["applied"])
        self.assertEqual(applied, [])
        r = persist.run(nvml_apply=fake, shutdowns=[], journal=False)   # the next clean boot must not re-arm by itself
        self.assertFalse(r["applied"])
        self.assertEqual(applied, [])
        before = time.time()
        st = persist.arm("gaming-max")                                   # what 'persist install' does
        self.assertIsNone(st["tripped"])
        self.assertGreaterEqual(st["armed_epoch"], before)
        self.assertTrue(persist.run(nvml_apply=fake, shutdowns=[], journal=False)["applied"])
        self.assertEqual(applied, ["gaming-max"])

    def test_unfinished_sweep_blocks_the_logon_apply(self):
        persist.arm("daily")
        applied = []
        r = persist.run(nvml_apply=lambda n: applied.append(n), shutdowns=[], journal={"pending": None})
        self.assertFalse(r["applied"])
        self.assertEqual(applied, [])
        self.assertIn("oc reset", r["fix"], "the way out must not need a full sweep")

    def test_unreadable_log_applies_nothing_and_does_not_trip(self):
        persist.arm("daily")
        applied = []
        fake = lambda name: applied.append(name) or {"preset": name}

        def down(epoch):
            raise OSError("the event log service is down")
        persist.unclean_shutdowns_since = down
        r = persist.run(nvml_apply=fake, journal=False)
        self.assertFalse(r["applied"])
        self.assertEqual(applied, [])
        self.assertIsNone(persist.state()["tripped"], "one unreadable log is not a crash")
        persist.unclean_shutdowns_since = lambda epoch: []
        self.assertTrue(persist.run(nvml_apply=fake, journal=False)["applied"])


class StockAndRestore(Home):
    def sweep(self, record):
        ev = []
        n = FakeNvml(ev, core=165, mem=500)
        presets.forget_applied()
        if record:
            presets.record_applied("x", record)
        tune.run(phases=("core",), core_max=100, deps=make_deps(ev, nvml=n), wait_idle_min=0.1)
        return n, ev

    def test_a_capped_preset_gets_its_cap_back(self):
        n, ev = self.sweep({"core": 165, "mem_nvml": 500, "lock_max": 2655})
        self.assertEqual((n.core, n.mem, n.lock), (165, 500, 2655))
        self.assertTrue(all(e[3] is None for e in tested(ev)), "the ramp itself runs uncapped")

    def test_a_cap_is_not_invented(self):
        for record in (None, {"core": 100, "mem_nvml": 500, "lock_max": 2655}):   # nothing on record / other offsets on the card
            n, _ = self.sweep(record)
            self.assertEqual((n.core, n.mem, n.lock), (165, 500, None), record)

    def test_nothing_from_before_an_unfinished_sweep_is_put_back(self):
        self.dead_sweep(3500)
        n = FakeNvml([], core=0, mem=3500)
        presets.record_applied("x", {"core": 0, "mem_nvml": 3500, "lock_max": 2655})
        tune.run(phases=("core",), core_max=100, deps=make_deps([], nvml=n), wait_idle_min=0.1)
        self.assertEqual((n.core, n.mem, n.lock), (0, 0, None))

    def test_reset_writes_every_value_and_closes_a_dead_sweep(self):
        self.dead_sweep(3500)
        n = FakeNvml([], core=180, mem=3500)
        n.lock, n.power_w = 2655, 352.0
        presets.record_applied("x", {"core": 180, "mem_nvml": 3500, "lock_max": 2655})
        done, closed = tune.reset_to_stock(n)
        self.assertEqual((n.core, n.mem, n.lock, n.power_w), (0, 0, None, 320.0))
        self.assertTrue(closed["crashed"])
        self.assertFalse(tune.journal_path().exists(), "the card provably holds stock clocks: the logon task may run again")
        self.assertIsNone(presets.last_applied())
        self.assertEqual(tune.known_limits(IDENT)["mem_fail_nvml"], 3500, "closing the sweep still records its step")

    def test_reset_with_a_refused_write_lowers_the_rest_and_keeps_the_journal(self):
        self.dead_sweep(3500)
        n = FakeNvml([], core=180, mem=3500, refuse=("mem",))
        with self.assertRaises(util.ForgeError):
            tune.reset_to_stock(n)
        self.assertEqual(n.core, 0, "a refused memory write must not keep the core offset raised")
        self.assertTrue(tune.journal_path().exists())


class EventLogReader(unittest.TestCase):
    def read(self, stdout):
        real = util.subprocess
        util.subprocess = types.SimpleNamespace(run=lambda *a, **k: types.SimpleNamespace(stdout=stdout, stderr="", returncode=0))
        try:
            return util.powershell_list("Get-Something")
        finally:
            util.subprocess = real

    def test_no_answer_is_an_error_not_an_empty_log(self):
        for out in ("", "a banner and nothing else\n"):
            with self.assertRaises(util.ForgeError):
                self.read(out)

    def test_answers(self):
        self.assertEqual(self.read("GPUFORGE-RESULT:[]\n"), [])
        self.assertEqual(self.read('noise\nGPUFORGE-RESULT:{"Id":41}\n'), [{"Id": 41}])
        self.assertEqual(self.read('GPUFORGE-RESULT:{"value":[{"Id":1},{"Id":2}],"Count":2}'), [{"Id": 1}, {"Id": 2}])


class Elevation(unittest.TestCase):
    def test_exit_code_follows_the_relayed_document(self):
        self.assertEqual(cli._relay_code('{"ok": true}', 0), 0)
        self.assertEqual(cli._relay_code('{"ok": false}', 5), 5)
        self.assertEqual(cli._relay_code('{"ok": false}', 0), 1)
        self.assertEqual(cli._relay_code("not a document", 0), 1)

    def test_powershell_literal(self):
        self.assertEqual(cli._psq("a'b"), "'a''b'")
        self.assertEqual(cli._psq("a\u2019b"), "'a\u2019\u2019b'", "PowerShell ends a literal at a typographic quote too")

    def test_arguments_reach_the_elevated_child_unchanged(self):
        packed = base64.b64encode(json.dumps(["version"]).encode()).decode()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.main(["--argv-b64", packed])
        doc = json.loads(buf.getvalue())
        self.assertEqual((code, doc["ok"], doc["command"]), (0, True, "version"))


def load_worker():
    """The real worker module with a stand-in for torch (the tests never touch a GPU)."""
    fake = types.SimpleNamespace(__version__="0", version=types.SimpleNamespace(cuda="0"),
                                 cuda=types.SimpleNamespace(get_device_name=lambda i: "fake", synchronize=lambda: None))
    had, old = "torch" in sys.modules, sys.modules.get("torch")
    sys.modules["torch"] = fake
    try:
        sys.modules.pop("gpuforge.bench_worker", None)
        import gpuforge.bench_worker as w
    finally:
        if had:
            sys.modules["torch"] = old
        else:
            sys.modules.pop("torch", None)
    return w


class FakeLib:
    def __init__(self):
        self.calls = []

    def nvmlDeviceSetClockOffsets(self, dev, ref):
        o = ref._obj
        self.calls.append(("offset", o.version, o.type, o.pstate, o.clockOffsetMHz))
        return 0

    def nvmlDeviceResetGpuLockedClocks(self, dev):
        self.calls.append(("unlock",))
        return 0


class FakeTel:
    def __init__(self):
        self.lib, self.dev, self.mark, self.running = FakeLib(), None, None, True

    def start(self):
        pass

    def summary(self, mark):
        return {}


STOCK_WRITES = [("offset", nvml._CLOCK_OFFSET_V1, nvml.CLOCK_MEM, nvml.PSTATE_0, 0),
                ("offset", nvml._CLOCK_OFFSET_V1, nvml.CLOCK_GRAPHICS, nvml.PSTATE_0, 0), ("unlock",)]


class WorkerSwitch(Home):
    """The worker's own side of the dead-man's switch, run for real with torch and NVML replaced."""

    def setUp(self):
        super().setUp()
        self.w = load_worker()
        self.tel = FakeTel()
        self.gate = str(Path(self.tmp.name) / "g")
        self.started = []

    def main(self, script, parent=True):
        """Run the worker's main(); script = what each wait returns (given the flag paths it waits for)."""
        w, tel, started, flag = self.w, self.tel, self.started, threading.Event()

        class FakeHold:
            def until(self, paths, timeout):
                return script.pop(0)(paths)

        def watch(*args):
            started.append(args)
            flag.set()
        w.Telemetry, w.Hold, w.watch_parent = (lambda: tel), FakeHold, watch
        w.parent_probe = lambda pid: ((lambda: False), "test")
        argv = ["worker", "--gate", self.gate, "--json", self.gate + ".json", "--only", "none"] + (["--parent", "123"] if parent else [])
        old = sys.argv
        sys.argv = argv
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                code = w.main()
        finally:
            sys.argv = old
        if parent:
            self.assertTrue(flag.wait(5), "the watchdog thread must be started before the worker reports ready")
        return code

    def test_struct_matches_the_parents(self):
        self.assertEqual(self.w._ClockOffset._fields_, nvml._ClockOffset._fields_)
        self.assertEqual(ctypes.sizeof(self.w._ClockOffset), ctypes.sizeof(nvml._ClockOffset))
        self.w.emergency_stock(self.tel)
        self.assertEqual(self.tel.lib.calls, STOCK_WRITES, "memory first, then core, then the clock cap")

    def test_watchdog_restores_stock_and_exits_when_the_parent_is_gone(self):
        answers = [False, False, True]
        note = Path(self.gate + ".parent-gone.json")

        def leave(code):
            raise SystemExit(code)
        real = os._exit
        os._exit = leave
        try:
            with self.assertRaises(SystemExit) as e:
                self.w.watch_parent(lambda: answers.pop(0), 123, self.tel, str(note))
        finally:
            os._exit = real
        self.assertEqual(e.exception.code, 5)
        self.assertEqual(self.tel.lib.calls, STOCK_WRITES)
        self.assertEqual(load_json(note)["parent_gone"], 123)

    def test_probe_follows_a_real_process(self):
        if sys.platform != "win32":
            self.assertFalse(self.w.parent_probe(os.getppid())[0]())
            return
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            gone, how = self.w.parent_probe(p.pid)
            self.assertEqual(how, "handle")
            self.assertFalse(gone())
        finally:
            p.kill()
            p.wait()
        end = time.time() + 5
        while not gone() and time.time() < end:
            time.sleep(0.05)
        self.assertTrue(gone())

    def test_normal_step_writes_nothing_itself(self):
        code = self.main([lambda p: p[0], lambda p: None, lambda p: p[0]])   # go, settle, release
        self.assertEqual(code, 0)
        self.assertEqual(self.tel.lib.calls, [], "the parent lowers the clocks; the worker only acts when it is gone")
        self.assertEqual(self.started[0][1], 123)
        self.assertEqual(load_json(Path(self.gate + ".json"))["watchdog"], "test")
        self.assertTrue(Path(self.gate + ".ready").exists() and Path(self.gate + ".done").exists())

    def test_no_release_after_the_result_means_stock_clocks(self):
        self.main([lambda p: p[0], lambda p: None, lambda p: None])            # go, settle, the release never comes
        self.assertEqual(self.tel.lib.calls, STOCK_WRITES)

    def test_silent_parent_before_go_means_stock_clocks(self):
        code = self.main([lambda p: None])                                      # neither go nor release
        self.assertEqual(code, 4)
        self.assertEqual(self.tel.lib.calls, STOCK_WRITES)
        self.assertTrue(load_json(Path(self.gate + ".json"))["worker"]["infra"])

    def test_release_before_go_leaves_at_once(self):
        code = self.main([lambda p: p[1]])                                      # the parent gave up before raising anything
        self.assertEqual(code, 4)
        self.assertEqual(self.tel.lib.calls, [])
        self.assertFalse(Path(self.gate + ".done").exists())

    def test_without_a_parent_there_is_no_switch(self):
        self.main([lambda p: p[0], lambda p: None, lambda p: None], parent=False)
        self.assertEqual((self.started, self.tel.lib.calls), ([], []))


STUB = '''
import argparse, json, os, sys, time
ap = argparse.ArgumentParser()
for f in ("--json", "--label", "--gate", "--parent", "--only", "--seconds", "--errsec", "--precheck", "--loops", "--mode"):
    ap.add_argument(f)
ap.add_argument("--abort-on-error", action="store_true")
a = ap.parse_args()
if a.mode == "noready":
    t = time.time()
    while not os.path.exists(a.gate + ".release") and time.time() - t < 20:
        time.sleep(0.01)
    sys.exit(8)
open(a.gate + ".ready", "w").close()
t = time.time()
while not os.path.exists(a.gate + ".go"):
    if os.path.exists(a.gate + ".release") or time.time() - t > 20:
        sys.exit(4)
    time.sleep(0.01)
if a.mode == "crash":
    os._exit(7)
json.dump({"fp16": 1.0, "errors": {"gemm_mismatch": 0, "mem_mismatch": 0}}, open(a.json, "w"))
open(a.gate + ".done", "w").close()
t = time.time()
while not os.path.exists(a.gate + ".release") and time.time() - t < 10:
    time.sleep(0.01)
sys.exit(0 if os.path.exists(a.gate + ".release") else 9)
'''


class GatedRunner(Home):
    """The real parent side of the handshake against a stub worker (no torch)."""

    def setUp(self):
        super().setUp()
        self.stub = Path(self.tmp.name) / "stub_worker.py"
        self.stub.write_text(STUB, encoding="utf-8")
        self._worker, self._find = bench.WORKER, bench.find_torch_python
        bench.WORKER = self.stub
        bench.find_torch_python = lambda: {"python": sys.executable, "source": "test"}
        self.out = Path(self.tmp.name) / "s" / "step.json"
        self.flag = lambda k: Path(str(self.out.with_suffix("")) + "." + k)

    def tearDown(self):
        bench.WORKER, bench.find_torch_python = self._worker, self._find
        super().tearDown()

    def test_order(self):
        calls = []
        snap = lambda what: calls.append((what, {k: self.flag(k).exists() for k in ("ready", "go", "done", "release")}))
        r = bench.run_gated(["--mode", "ok"], "x", self.out, lambda: snap("raise"), lambda: snap("lower"))
        self.assertEqual([c[0] for c in calls], ["raise", "lower"])
        self.assertEqual(calls[0][1], {"ready": True, "go": False, "done": False, "release": False},
                         "values go up only after the load is up and before the worker is told to test")
        self.assertEqual(calls[1][1], {"ready": True, "go": True, "done": True, "release": False},
                         "values come down after the result exists and BEFORE the worker is released")
        self.assertEqual(r["_exit"], 0, "the worker was still running (holding load) when the values came down")
        self.assertFalse(bench.unstable(r))

    def test_worker_crash_lowers_and_reports(self):
        calls = []
        r = bench.run_gated(["--mode", "crash"], "x", self.out, lambda: calls.append("raise"), lambda: calls.append("lower"))
        self.assertEqual(calls, ["raise", "lower"])
        self.assertTrue(bench.unstable(r))
        self.assertEqual((r["worker"]["stage"], r["worker"]["infra"]), ("test", False), "a worker lost mid-test is evidence")
        self.assertIsNone(tune.inconclusive_reason(r))

    def test_worker_that_never_starts_is_infrastructure(self):
        calls = []
        r = bench.run_gated(["--mode", "noready"], "x", self.out, lambda: calls.append("raise"), lambda: calls.append("lower"),
                            ready_timeout=1)
        self.assertEqual(calls, ["lower"], "nothing is raised for a worker that never reported ready")
        self.assertTrue(r["worker"]["infra"])
        self.assertTrue(tune.inconclusive_reason(r))

    def test_raise_failure_still_lowers(self):
        calls = []

        def boom():
            raise bench.ForgeError("NVML refused")
        t0 = time.time()
        with self.assertRaises(bench.ForgeError):
            bench.run_gated(["--mode", "ok"], "x", self.out, boom, lambda: calls.append("lower"))
        self.assertEqual(calls, ["lower"])
        self.assertLess(time.time() - t0, 15, "the worker leaves on release without waiting for a go that never comes")

    def test_lower_failing_twice_still_releases_the_worker(self):
        calls = []

        def stuck():
            calls.append("lower")
            raise bench.ForgeError("NVML refused")
        with self.assertRaises(bench.ForgeError):
            bench.run_gated(["--mode", "ok"], "x", self.out, lambda: None, stuck)
        self.assertEqual(calls, ["lower", "lower"], "one retry")
        self.assertTrue(self.flag("release").exists(), "the worker is released and reaped even when lowering failed")


if __name__ == "__main__":
    unittest.main()
