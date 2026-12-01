"""Offline tests: no GPU, no admin, no network. Run: python tests/run_tests.py"""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from gpuforge import __version__, cli, knowledge, presets, unlock  # noqa: E402
from gpuforge.util import load_json  # noqa: E402


def run_cli(*args):
    import io
    from contextlib import redirect_stdout
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = cli.main(list(args))
    return code, json.loads(buf.getvalue())


class Version(unittest.TestCase):
    def test_mirrors_agree(self):
        self.assertEqual((ROOT / "VERSION").read_text().strip(), __version__)
        cl = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertRegex(cl, rf"## \[?{re.escape(__version__)}\]?")
        comp = load_json(ROOT / "uabs-companion.json")
        self.assertEqual(comp["id"], "gpu-forge")


class Contract(unittest.TestCase):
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
        code, d = run_cli("capabilities")
        names = {c["command"] for c in d["data"]["commands"]}
        self.assertTrue({"doctor", "plan", "facts", "oc", "tune", "preset", "unlock", "bench", "persist"} <= names)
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
        self.assertEqual(knowledge.plan("unlock tensor cores on my 4080 super")["route"], "unlock")
        self.assertEqual(knowledge.plan("best stable overclock for gaming")["route"], "tune")
        self.assertEqual(knowledge.plan("benchmark tflops")["route"], "bench")

    def test_4080s_admission(self):
        c = knowledge.card("10de:2702")
        self.assertEqual(c["chip"], "AD103")
        self.assertEqual(c["unlock"]["ada-windows"], "reported")
        self.assertEqual(c["unlock"]["windows-gpu-unlock"], "none")

    def test_facts_have_tier_and_source(self):
        for f in knowledge.facts():
            self.assertIn(f["tier"], ("measured", "source", "reported", "doc"), f["id"])
            self.assertTrue(f["source"], f["id"])

    def test_cards_match_pinned_upstream_table(self):
        """The ada-windows admission list must equal the pinned EFI chip table (when the checkout exists)."""
        app = unlock.upstream_dir() / "efi" / "windows" / "uefi" / "app.c"
        if not app.exists():
            self.skipTest("pinned upstream not fetched")
        ids = set(re.findall(r"\{0x([0-9a-f]{4}),0x19[234]", app.read_text(encoding="utf-8", errors="replace")))
        ours = {c["pci"].split(":")[1] for c in knowledge.cards()["cards"] if c["unlock"].get("ada-windows") != "none"}
        self.assertEqual(ids, ours)


class Presets(unittest.TestCase):
    def test_preset_files_valid(self):
        for f in presets.files():
            d = load_json(f)
            self.assertRegex(d["card"], r"^[0-9a-f]{4}:[0-9a-f]{4}$")
            ids = [p["id"] for p in d["presets"]]
            self.assertEqual(len(ids), len(set(ids)))
            for p in d["presets"]:
                self.assertIn(p["tier"], ("measured", "proposed", "stock"), p["id"])
                if p["tier"] == "measured":
                    self.assertTrue(p.get("evidence"), p["id"])
                if p.get("mem_offset_nvml") is not None:
                    self.assertEqual(p["mem_offset_nvml"] % 2, 0, "NVML memory offset must map to whole FireStorm MHz")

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


if __name__ == "__main__":
    unittest.main()
