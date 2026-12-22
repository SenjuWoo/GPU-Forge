"""Offline tests: no GPU, no admin, no network. Run: python tests/run_tests.py"""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from gpuforge import __version__, bench, cli, knowledge, nvml, presets, setup, unlock  # noqa: E402
from gpuforge.util import load_json  # noqa: E402


def run_cli(*args):
    import io
    from contextlib import redirect_stdout
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = cli.main(list(args))
    return code, json.loads(buf.getvalue())


class Contract(unittest.TestCase):
    def test_version_flag_prints_plain_text_and_exits_zero(self):
        import io
        from contextlib import redirect_stdout
        for flag in ("--version", "-V"):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli.main([flag])
            self.assertEqual((code, buf.getvalue().strip()), (0, f"gpuforge {__version__}"), flag)

    def test_envelope_and_exit_codes(self):
        code, d = run_cli("version")
        self.assertEqual(code, 0)
        for k in ("ok", "command", "version", "data", "errors", "warnings", "gaps"):
            self.assertIn(k, d)
        code, d = run_cli("no-such-command")
        self.assertEqual(code, 2)
        self.assertFalse(d["ok"])
        self.assertTrue(d["errors"][0]["fix"])

    def test_capabilities_generated(self):
        code, d = run_cli("capabilities", "--full")
        names = {c["command"] for c in d["data"]["commands"]}
        self.assertTrue({"doctor", "plan", "facts", "oc", "tune", "preset", "unlock", "bench", "persist", "setup"} <= names)
        tn = next(c for c in d["data"]["commands"] if c["command"] == "tune")
        self.assertTrue({"--mem-max", "--core-max"} <= set(tn["options"]))
        unl = next(c for c in d["data"]["commands"] if c["command"] == "unlock")
        self.assertIn("trial", unl["subcommands"])

    def test_write_actions_need_confirm(self):
        with self.assertRaises(unlock.ForgeError) as cm:
            unlock.core("install", ["-Mode", "usb"], confirm=False)
        self.assertEqual(cm.exception.code, 2)


class Knowledge(unittest.TestCase):
    def test_plan_routes(self):
        """Requests as people type them. A fault report or an undo must never be answered with a sweep:
        tune drives the card up to a failure on purpose. A fault that is only named (doesn't crash, after a
        reboot) stays the tuning request it is."""
        for route, requests in {
            "unlock": ("unlock tensor cores on my 4080 super", "black screen after the unlock trial"),
            "unstable": ("my pc crashed while gaming", "my overclock crashes in one game", "driver reset in the event log",
                         "screen flickers, then the driver stopped responding", "games keep freezing",
                         "my pc restarts when I play games", "pc turned off during a game",
                         "computer shut down while gaming", "my game closes by itself", "the game keeps dying",
                         "pc rebooted after I applied the preset", "screen went black while gaming",
                         "system hard locks when gaming", "why does my game close",
                         "gpu fan screams and pc shuts off", "my gpu is overheating", "the pc reboots under load",
                         "games froze and I held the power button", "monitor loses signal in games",
                         "why does my pc turn off when I use the overclock", "kicked to desktop in every game",
                         "my pc won't stop crashing", "I can\u2019t overclock without my pc restarting",
                         "my pc does not crash, it reboots", "I restarted but games still crash"),
            "stock": ("restore stock clocks", "remove my overclock", "turn off my overclock", "undo the undervolt", "reset to default"),
            "slow": ("why is my fps low", "is my card throttling", "games stutter"),
            "tune": ("best stable overclock for gaming", "best overclock that doesn't crash", "undervolt my 4080 super",
                     "make my games run cooler", "best stable overclock for gaming and ComfyUI",
                     "overclock without crashing or freezing", "overclock without my pc restarting",
                     "keep my undervolt after a reboot", "more fps", "best settings for gaming"),
            "ai": ("generate images faster with flux", "is my gpu good for a local llm", "speed up stable diffusion"),
            "bench": ("benchmark tflops",),
            "status": ("how much vram do I have free", "what is applied on my card"),
        }.items():
            for request in requests:
                with self.subTest(request=request):
                    r = knowledge.plan(request)
                    self.assertEqual((r["route"], r["matched"]), (route, True))
                    if route in ("unstable", "stock", "slow"):
                        self.assertFalse([s for s in r["steps"] if s.startswith("gpuforge tune")])
        # no word list is complete: a fault told in words the list lacks still must not reach the sweep
        self.assertEqual(knowledge.plan("my game does something odd")["route"], "status")

    def test_facts_search_takes_words_in_any_order_and_a_miss_says_what_exists(self):
        _, doc = run_cli("facts", "--grep", "offset units memory")
        self.assertIn("mem-offset-units", [f["id"] for f in doc["data"]["facts"]])
        code, doc = run_cli("facts", "--grep", "zzz")
        self.assertEqual((code, doc["data"]["facts"]), (0, []))
        self.assertIn("mem-offset-units", doc["data"]["ids"])
        self.assertTrue(doc["gaps"])

    def test_4080s_admission(self):
        c = knowledge.card("10de:2702")
        self.assertEqual(c["chip"], "AD103")
        self.assertEqual(c["unlock"]["ada-windows"], "reported")
        self.assertEqual(c["unlock"]["windows-gpu-unlock"], "none")

    def test_cards_match_pinned_upstream_table(self):
        """The ada-windows admission list must equal the pinned EFI chip table (when the checkout exists)."""
        app = unlock.upstream_dir() / "efi" / "windows" / "uefi" / "app.c"
        if not app.exists():
            self.skipTest("pinned upstream not fetched")
        ids = set(re.findall(r"\{0x([0-9a-f]{4}),0x19[234]", app.read_text(encoding="utf-8", errors="replace")))
        ours = {c["pci"].split(":")[1] for c in knowledge.cards()["cards"] if c["unlock"].get("ada-windows") != "none"}
        self.assertEqual(ids, ours)


class LiveReading(unittest.TestCase):
    """What 'oc status' says about the running workload, through the real Nvml class on a stand-in driver."""

    def card(self, missing=(), reasons_rc=0):
        import ctypes as C

        def reasons(dev, out):
            out._obj.value = 0x4 | 0x20 | 1 << 40 if reasons_rc == 0 else 0
            return reasons_rc

        def memory(dev, out):
            out._obj.total, out._obj.used, out._obj.free = (n << 20 for n in (16376, 15000, 1376))
            return 0

        def util(dev, out):
            out._obj.gpu = 97
            return 0
        calls = {"nvmlDeviceGetCurrentClocksEventReasons": reasons, "nvmlDeviceGetCurrentClocksThrottleReasons": reasons,
                 "nvmlDeviceGetMemoryInfo": memory, "nvmlDeviceGetUtilizationRates": util}

        class Lib:
            def __getattr__(self, name):
                if name in missing or name not in calls:
                    raise AttributeError(name)
                return calls[name]
        n = nvml.Nvml.__new__(nvml.Nvml)
        n.lib, n.dev = Lib(), C.c_void_p()
        return n

    def test_limits_load_and_vram(self):
        want = {"gpu_percent": 97, "limited_by": ["sw_power_cap", "sw_thermal", hex(1 << 40)],
                "vram_used_mib": 15000, "vram_free_mib": 1376}
        self.assertEqual(self.card().live(), want)
        old = "nvmlDeviceGetCurrentClocksEventReasons"
        self.assertEqual(self.card(missing=(old,)).live(), want, "an older driver only has the ThrottleReasons name")
        gone = self.card(missing=(old, "nvmlDeviceGetCurrentClocksThrottleReasons"))
        self.assertIsNone(gone.live()["limited_by"], "not readable is not 'nothing limits it'")
        refused = self.card(reasons_rc=3)   # NVML_ERROR_NOT_SUPPORTED
        self.assertIsNone(refused.live()["limited_by"], "a refused call is not 'nothing limits it'")

    def test_oc_status_shows_it(self):
        """The command itself: the block has to reach the envelope, not only exist on the class."""
        from unittest import mock
        n = self.card()
        with mock.patch.object(nvml, "Nvml", lambda *a: n), mock.patch.multiple(
                n, identity=dict, offset=lambda clock: {"offset": 0}, power=dict, clocks=dict):
            code, doc = run_cli("oc", "status")
        self.assertEqual((code, doc["data"].get("live")), (0, n.live()))


class Presets(unittest.TestCase):
    def test_build_from_tune_margins(self):
        rec = {"mem": {"recommended_nvml": 2000}, "core": {"recommended": 210},
               "uv": {"recommended_cap": 2835, "caps": [{"cap": 2655, "fp16": 98.6, "power_w": 216.8},
                                                       {"cap": 2835, "fp16": 106.0, "power_w": 255.0}]}}
        pre = {p["id"]: p for p in presets.build_from_tune({}, {"max_w": 352, "default_w": 320}, rec, {"core": "t.json"})}
        self.assertEqual((pre["gaming-max"]["core_offset"], pre["gaming-max"]["mem_offset_nvml"]), (210, 2000))
        self.assertEqual((pre["daily"]["core_offset"], pre["daily"]["mem_offset_nvml"]), (165, 1000))
        self.assertEqual((pre["ai-image"].get("lock_max_mhz"), pre["ai-image"]["mem_offset_nvml"], pre["ai-image"]["core_offset"]), (None, 1000, 210))
        self.assertEqual((pre["ai-cool"]["lock_max_mhz"], pre["ai-cool"]["mem_offset_nvml"], pre["ai-cool"]["tier"]), (2835, 1000, "measured"))
        moved = presets.build_from_tune({}, {"max_w": 352, "default_w": 320}, {**rec, "uv": {**rec["uv"], "core": 180}}, {})
        self.assertEqual({p["id"]: p["tier"] for p in moved}["ai-cool"], "proposed", "caps measured at another core offset are a proposal")
        self.assertEqual((pre["efficient"]["lock_max_mhz"], pre["efficient"]["power_w"]), (2655, 320))
        self.assertEqual(pre["stock"]["core_offset"], 0)
        with self.assertRaises(presets.ForgeError):
            presets.build_from_tune({}, {"max_w": 352, "default_w": 320}, {"core": rec["core"]}, {})

    def test_firestorm_units(self):
        fs = presets.to_firestorm({"id": "x", "core_offset": 150, "mem_offset_nvml": 1000, "power_w": 352}, 320)
        self.assertEqual(fs, {"CoreOffset": 150, "MemOffset": 500, "Power": 110, "TempTarget": 88, "OverVolt": 0})
        with self.assertRaises(presets.ForgeError):
            presets.to_firestorm({"id": "uv", "lock_max_mhz": 2715}, 320)


class Unlock(unittest.TestCase):
    def test_lock_pins(self):
        lk = unlock.lock()
        self.assertRegex(lk["ada-windows"]["commit"], r"^[0-9a-f]{40}$")
        self.assertRegex(lk["ada-windows"]["efi_sha256"], r"^[0-9a-f]{64}$")
        self.assertRegex(lk["zig"]["sha256"], r"^[0-9a-f]{64}$")

    def test_installer_json_parse(self):
        txt = "INFO x\nINFO y\n[\n {\"name\": \"gpu\", \"status\": \"pass\"}\n]\n"
        self.assertEqual(unlock.parse_json_tail(txt)[0]["status"], "pass")
        real = '14:31:00 [INFO] analysing S:...\n@@JSON@@[{"name":"Secure Boot off","status":"fail","detail":"on"}]\n'
        self.assertEqual(unlock.parse_json_tail(real)[0]["name"], "Secure Boot off")



class Setup(unittest.TestCase):
    """The optional-parts installer with pip and the CUDA probe replaced: no network, no GPU."""

    def setUp(self):
        import os
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("GPUFORGE_HOME")
        os.environ["GPUFORGE_HOME"] = self.tmp.name
        os.environ.pop("GPUFORGE_TORCH_INDEX", None)
        self.calls = []
        bench.find_torch_python.cache_clear()

    def tearDown(self):
        import os
        if self.old is None:
            os.environ.pop("GPUFORGE_HOME", None)
        else:
            os.environ["GPUFORGE_HOME"] = self.old
        bench.find_torch_python.cache_clear()
        self.tmp.cleanup()

    def runner(self, fail_pip=()):
        import types

        def run(cmd, **kw):
            self.calls.append(cmd)
            if "venv" in cmd:
                py = bench.forge_torch_python()
                py.parent.mkdir(parents=True)
                py.write_text("", encoding="utf-8")
                return types.SimpleNamespace(returncode=0)
            return types.SimpleNamespace(returncode=1 if cmd[-1].rsplit("/", 1)[-1] in fail_pip or cmd[cmd.index("--index-url") + 1].rsplit("/", 1)[-1] in fail_pip else 0)
        return run

    def pips(self):
        return [c for c in self.calls if "pip" in c]

    def test_first_working_build_wins(self):
        r = setup.install_torch(run=self.runner(), has=lambda py: len(self.pips()) > 0, gpu_name="NVIDIA GeForce RTX 4080 SUPER")
        self.assertTrue(r["installed"])
        self.assertTrue(r["index"].endswith("/cu126"))
        self.assertEqual(len(self.pips()), 1)
        self.assertNotIn("--force-reinstall", self.pips()[0])
        self.assertEqual(r["python"], str(bench.forge_torch_python()))

    def test_next_build_when_pip_fails_or_cuda_is_not_seen(self):
        r = setup.install_torch(run=self.runner(fail_pip={"cu126"}), has=lambda py: len(self.pips()) >= 3, gpu_name="x")
        self.assertEqual([t["index"].rsplit("/", 1)[-1] for t in r["tried"]], ["cu126", "cu130", "cu132"])
        self.assertEqual([(t["pip_exit"], t["cuda"]) for t in r["tried"]], [(1, False), (0, False), (0, True)])
        self.assertIn("--force-reinstall", self.pips()[2], "a build that is in place but does not work must be replaced")

    def test_no_working_build_is_an_error_with_a_way_out(self):
        with self.assertRaises(setup.ForgeError) as e:
            setup.install_torch(run=self.runner(), has=lambda py: False, gpu_name="x")
        self.assertIn("GPUFORGE_TORCH_PYTHON", e.exception.fix)

    def test_build_order_follows_the_card_and_the_override(self):
        import os
        self.assertEqual(setup.index_order("NVIDIA GeForce RTX 5090")[0], "cu130")
        self.assertEqual(setup.index_order("NVIDIA GeForce RTX 3080")[0], "cu126")
        os.environ["GPUFORGE_TORCH_INDEX"] = "cu134"
        try:
            self.assertEqual(setup.index_order("NVIDIA GeForce RTX 3080"), ("cu134",))
        finally:
            os.environ.pop("GPUFORGE_TORCH_INDEX")

    def test_present_environment_is_left_alone(self):
        py = bench.forge_torch_python()
        py.parent.mkdir(parents=True)
        py.write_text("", encoding="utf-8")
        r = setup.install_torch(run=self.runner(), has=lambda p: True, gpu_name="x")
        self.assertEqual((r["installed"], self.calls), (False, []))

    def test_forge_environment_is_found_before_other_pythons(self):
        py = bench.forge_torch_python()
        py.parent.mkdir(parents=True)
        py.write_text("", encoding="utf-8")
        real = bench._has_torch
        bench._has_torch = lambda p: True
        try:
            self.assertEqual(bench.find_torch_python(), {"python": str(py), "source": "forge"})
        finally:
            bench._has_torch = real

    def test_status_and_dry_run(self):
        real_find, real_card = bench.find_torch_python, setup._card
        bench.find_torch_python = lambda: None
        setup._card = lambda: ({"name": "NVIDIA GeForce RTX 4080 SUPER", "pci": {"device_id": "10de:2702"}}, "reported")
        try:
            code, d = run_cli("setup", "--all", "--dry-run")
            feats = {f["feature"]: f for f in d["data"]["features"]}
            self.assertEqual((code, d["data"]["would"]), (0, ["torch", "unlock"]))
            self.assertFalse(feats["torch"]["ready"] or feats["unlock"]["ready"])
            self.assertIn("setup --torch", feats["torch"]["get"])
            setup._card = lambda: ({"name": "NVIDIA GeForce GTX 1080", "pci": {"device_id": "10de:1b80"}}, None)
            code, d = run_cli("setup", "--all", "--dry-run")
            self.assertEqual(d["data"]["would"], ["torch"], "the unlock build is only prepared for a card a route admits")
        finally:
            bench.find_torch_python, setup._card = real_find, real_card


if __name__ == "__main__":
    unittest.main()
