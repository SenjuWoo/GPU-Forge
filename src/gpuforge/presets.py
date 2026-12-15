"""Tuning presets: data files, apply through NVML, export to Zotac FireStorm profile slots.

A preset file (src/gpuforge/presets/<card-board>.json) holds several named presets for one
card + board identity, each with its evidence tier: measured (from a gpuforge tune file),
proposed (not load-tested here), stock.
"""
from __future__ import annotations

import configparser
import io
import os
import shutil
import time
from pathlib import Path

from .nvml import Nvml
from .util import PRESETS, ForgeError, home, load_json, log, replace_retry, require_admin, sub, write_json

FIRESTORM_DIRS = [Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "ZotacFireStorm"]


def local_dir():
    return sub("presets")


def applied_path():
    return home() / "applied.json"


def last_applied():
    """What 'preset apply' wrote last, or None. NVML cannot read a clock cap back from the card."""
    try:
        d = load_json(applied_path())
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def record_applied(preset_id, plan: dict):
    write_json(applied_path(), {"preset": preset_id, "core": plan.get("core"), "mem_nvml": plan.get("mem_nvml"),
                                "lock_max": plan.get("lock_max"), "epoch": time.time(),
                                "t": time.strftime("%Y-%m-%dT%H:%M:%S")})


def forget_applied():
    """Manual clock changes ('oc set/lock/reset') make the record stale."""
    applied_path().unlink(missing_ok=True)


def files():
    """Local (measured on this PC) first, then the shipped ones; the first preset id per card wins."""
    return sorted(local_dir().glob("*.json")) + sorted(PRESETS.glob("*.json"))


def identity_or_none():
    """This card's identity, or None when the driver cannot be asked (no card, no NVML)."""
    try:
        return Nvml().identity()
    except ForgeError:
        return None


def all_presets():
    out, seen = [], set()
    for f in files():
        try:
            d = load_json(f)
            d["card"], d["presets"]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise ForgeError(f"preset file {f} is not readable ({type(e).__name__}: {e})",
                             "delete it and run 'gpuforge preset from-tune' (a file in src/gpuforge/presets: reinstall the forge)") from e
        for p in d["presets"]:
            key = (d["card"], d.get("board"), p["id"])
            if key in seen:
                continue
            seen.add(key)
            out.append({**p, "card": d["card"], "board": d.get("board"), "file": f.name,
                        "source": "local" if f.parent == local_dir() else "shipped"})
    return out


def latest_recommendations(identity: dict, tune_files: list[Path] | None = None):
    """Newest recommendation per phase (mem, core, uv) among tune files for this card + board."""
    pci = identity["pci"]
    cands = tune_files or sorted(sub("results").glob("tune-*.json"), key=lambda p: p.stat().st_mtime)
    rec, src = {}, {}
    for f in cands:
        try:
            d = load_json(f)
        except (OSError, ValueError):  # a file a system crash left unreadable is not evidence
            continue
        if not isinstance(d, dict):
            continue
        if d.get("contended"):  # another app loaded the GPU during the sweep: readings are not evidence
            continue
        if d.get("quick"):  # short checks on a thinned ramp: for iterating, not for a 'measured' preset
            continue
        ip = (d.get("identity") or {}).get("pci") or {}
        if ip.get("device_id") != pci.get("device_id") or ip.get("subsystem") != pci.get("subsystem"):
            continue
        # A phase the time budget cut short has a pick made from the part that ran: not evidence either.
        cut = {str(x).split(" ")[0] for x in d.get("skipped") or [] if "time budget" in str(x)}
        for phase, r in (d.get("recommendation") or {}).items():
            if phase in cut or (phase == "uv" and not r.get("recommended_cap")):
                continue
            rec[phase], src[phase] = r, f.name
    # a failure recorded in ANY file for this card outranks a newer file that never went that far
    from . import tune
    known = tune.known_limits(identity, cands[0].parent if cands else None)
    if "mem" in rec and known["mem_fail_nvml"] is not None:
        cap = max(0, known["mem_fail_nvml"] - tune.MEM_FAIL_GAP_NVML)
        if rec["mem"].get("recommended_nvml", 0) > cap:
            rec["mem"] = {**rec["mem"], "recommended_nvml": cap, "recommended_firestorm": cap // 2,
                          "clamped": f"a +{known['mem_fail_nvml']} step failed on this card"}
    if "core" in rec and known["core_fail"] is not None:
        cap = max(0, known["core_fail"] - tune.CORE_FAIL_GAP)
        if rec["core"].get("recommended", 0) > cap:
            rec["core"] = {**rec["core"], "recommended": cap, "clamped": f"a +{known['core_fail']} step failed on this card"}
    return rec, src


def build_from_tune(identity: dict, power: dict, rec: dict, src: dict):
    """Derive the preset set from measured recommendations. Margins are documented per preset."""
    if not {"mem", "core"} <= rec.keys():
        raise ForgeError("need memory and core results from 'gpuforge tune' first", "run 'gpuforge tune' (elevated)", 3)
    core, mem = rec["core"]["recommended"], rec["mem"]["recommended_nvml"]
    pmax, pdef = power["max_w"], power["default_w"]
    ev = ", ".join(f"{k}: {v}" for k, v in sorted(src.items()))
    daily_core, daily_mem = max(0, core - 45), max(0, mem // 2 // 250 * 250)
    out = [
        {"id": "daily", "tier": "measured", "use": "everyday gaming, extra margin",
         "core_offset": daily_core, "mem_offset_nvml": daily_mem, "power_w": pmax,
         "note": "core 45 MHz below the measured pick, memory at half the measured pick: the long-term setting", "evidence": ev},
        {"id": "gaming-max", "tier": "measured", "use": "highest measured-stable clocks for games",
         "core_offset": core, "mem_offset_nvml": mem, "power_w": pmax,
         "note": "core = last pass -30 (60 below any failure); memory = last pass -1000 NVML (2000 below any failure)",
         "evidence": ev},
    ]
    uv = rec.get("uv") or {}
    caps = [c for c in uv.get("caps", []) if isinstance(c.get("fp16"), (int, float))]
    # the caps are evidence for this core offset only; numbers taken at another offset are a proposal
    uv_tier = "measured" if uv.get("core") in (None, core) else "proposed"
    at = "" if uv_tier == "measured" else f" (caps measured at +{uv.get('core')}, not re-measured at +{core})"
    # AI work gets the daily memory offset: a wrong bit in a long render is silent, and memory speed buys it nothing
    out.append({"id": "ai-image", "tier": "measured", "use": "ComfyUI / SDXL / Flux / training at full speed",
                "core_offset": core, "mem_offset_nvml": daily_mem, "power_w": pmax,
                "note": "tensor throughput follows the core clock: gaming-max core with the daily memory offset", "evidence": ev})
    ref_tf, ref_w = uv.get("uncapped_fp16"), uv.get("uncapped_power_w")

    def share(c):
        if not (ref_tf and ref_w and c.get("power_w")):
            return ""
        return f" ({round(100 * c['fp16'] / ref_tf)} % of the speed for {round(100 * c['power_w'] / ref_w)} % of the power)"
    if uv.get("recommended_cap"):
        c = next(x for x in caps if x["cap"] == uv["recommended_cap"])
        out.append({"id": "ai-cool", "tier": uv_tier, "use": "long AI runs, cooler and quieter: best TFLOPS per watt that keeps 90 % of the speed",
                    "core_offset": core, "mem_offset_nvml": daily_mem, "power_w": pmax, "lock_max_mhz": c["cap"],
                    "note": f"flat-curve undervolt: clock cap {c['cap']} MHz at +{core}: {c['fp16']} TFLOPS at {c['power_w']} W{share(c)}{at}",
                    "evidence": ev})
    if caps:
        low = min(caps, key=lambda c: c["cap"])
        if low["cap"] != uv.get("recommended_cap"):
            out.append({"id": "efficient", "tier": uv_tier, "use": "lowest power: quiet desktop, light games, overnight renders",
                        "core_offset": core, "mem_offset_nvml": daily_mem, "power_w": pdef, "lock_max_mhz": low["cap"],
                        "note": f"cap {low['cap']} MHz at +{core}: {low['fp16']} TFLOPS at {low['power_w']} W{share(low)}{at}", "evidence": ev})
    out.append({"id": "stock", "tier": "stock", "use": "factory behaviour", "core_offset": 0, "mem_offset_nvml": 0,
                "power_w": pdef, "note": "no offsets, default power, clocks unlocked"})
    return out


VALUE_KEYS = ("core_offset", "mem_offset_nvml", "power_w", "lock_max_mhz")


def _keep_validation(new: list, old_doc: dict | None):
    """A soak result stays attached only while the preset's values are unchanged."""
    old = {p["id"]: p for p in (old_doc or {}).get("presets", [])}
    for p in new:
        o = old.get(p["id"])
        if o and o.get("validated") and all(o.get(k) == p.get(k) for k in VALUE_KEYS):
            p["validated"] = o["validated"]
    return new


def mark_validated(name: str, identity: dict, result: dict):
    """Record a passed soak on the local preset entry (copies the shipped file to local first if needed)."""
    from .util import write_json
    pci = identity["pci"]
    fname = f"{pci['device_id'].replace(':', '-')}_{pci['subsystem'].replace(':', '-')}.json"
    path = local_dir() / fname
    src = path if path.exists() else next((f for f in files() if f.name == fname), None)
    if not src:
        return None
    doc = load_json(src)
    for p in doc["presets"]:
        if p["id"] == name:
            p["validated"] = {"date": time.strftime("%Y-%m-%d"), "minutes": result.get("minutes"),
                              "mem_nvml_tested": result.get("mem_nvml_tested"), "file": Path(result["file"]).name}
    write_json(path, doc)
    return str(path)


def firestorm_autorun():
    """True when FireStorm starts with Windows (it re-applies its own profile, so it owns the logon state)."""
    for d in FIRESTORM_DIRS:
        for f in d.glob("FireStorm_DID*.cfg") if d.exists() else []:
            cp = configparser.RawConfigParser()
            try:
                cp.read_string(f.read_text(encoding="latin-1"))
                return cp.get("FireStorm", "AutoRun", fallback="0").strip() == "1"
            except configparser.Error:
                return None
    return None


def from_tune(publish=False):
    from .util import write_json
    n = Nvml()
    ident = n.identity()
    rec, src = latest_recommendations(ident)
    pci = ident["pci"]
    fname = f"{pci['device_id'].replace(':', '-')}_{pci['subsystem'].replace(':', '-')}.json"
    path = (PRESETS if publish else local_dir()) / fname
    old = None
    for cand in (local_dir() / fname, path):
        if cand.exists():
            try:
                old = load_json(cand)
                break
            except ValueError:
                pass
    pre = _keep_validation(build_from_tune(ident, n.power(), rec, src), old)
    doc = {"schema": 1, "card": pci["device_id"], "board": pci["subsystem"], "name": ident["name"],
           "vbios": ident["vbios"], "driver": ident["driver"], "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
           "recommendations": rec, "presets": pre}
    write_json(path, doc)
    if publish:  # the local file is read first: left stale, it would hide what was just published
        write_json(local_dir() / fname, doc)
    log("preset.from_tune", path=str(path), presets=[p["id"] for p in pre])
    return {"file": str(path), "presets": pre, "from": src}


def match(identity: dict | None):
    """Presets for this exact card (device id) and, when given, board subsystem."""
    if not identity:
        return all_presets()
    pci = identity.get("pci", {})
    dev, subsys = pci.get("device_id"), pci.get("subsystem")
    exact = [p for p in all_presets() if p["card"] == dev and p.get("board") == subsys]
    if exact or not subsys:
        return exact or [p for p in all_presets() if p["card"] == dev]
    # Same chip on another board: its numbers were measured with that board's cooler, VRM and memory, so
    # here they are a starting point, not a measurement, and its soak does not count either.
    out = []
    for p in all_presets():
        if p["card"] != dev:
            continue
        q = {k: v for k, v in p.items() if k != "validated"}
        if q.get("tier") == "measured":
            q.update(tier="proposed", measured_on_board=p.get("board"),
                     note=f"measured on board {p.get('board')}, not on this one ({subsys}): run 'gpuforge tune' here. " + str(p.get("note", "")))
        out.append(q)
    return out


def get(name, identity=None):
    for p in match(identity):
        if p["id"] == name:
            return p
    raise ForgeError(f"no preset '{name}' for this card", "run 'gpuforge preset list'", 2)


def apply(name, dry=False):
    n = Nvml()
    ident = n.identity()
    p = get(name, ident)
    plan = {"core": p.get("core_offset"), "mem_nvml": p.get("mem_offset_nvml"), "power_w": p.get("power_w"),
            "lock_max": p.get("lock_max_mhz"), "unlock": not p.get("lock_max_mhz")}
    if dry:
        return {"preset": p["id"], "would_apply": plan}
    require_admin("applying a preset")
    done = n.apply(**plan)
    record_applied(p["id"], plan)
    log("preset.apply", preset=p["id"], done=done)
    return {"preset": p["id"], "applied": done, "now": n.status()}


def firestorm_cfg(device_hex: str) -> Path | None:
    for d in FIRESTORM_DIRS:
        f = d / f"FireStorm_DID{device_hex.upper()}.cfg"
        if f.exists():
            return f
    return None


def firestorm_running() -> bool:
    """FireStorm keeps its profiles in memory and can write them back on exit, undoing an export."""
    import subprocess
    try:
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq FireStorm.exe", "/NH"], capture_output=True, text=True, timeout=30)
        return "firestorm.exe" in r.stdout.lower()
    except (OSError, subprocess.TimeoutExpired):
        return False


def to_firestorm(p: dict, default_w: float) -> dict:
    """FireStorm keys: CoreOffset MHz, MemOffset in nvidia-smi MHz (= NVML/2), Power in % of default."""
    if p.get("lock_max_mhz"):
        raise ForgeError(f"preset '{p['id']}' uses a clock cap, which FireStorm cannot store",
                         "apply it with 'gpuforge preset apply' and keep it with 'gpuforge persist install'", 2)
    return {"CoreOffset": int(p.get("core_offset") or 0), "MemOffset": int((p.get("mem_offset_nvml") or 0) // 2),
            "Power": int(round(100 * (p.get("power_w") or default_w) / default_w)), "TempTarget": int(p.get("temp_target_c") or 88),
            "OverVolt": 0}


def export_firestorm(mapping: dict[int, str], dry=False):
    """Write presets into FireStorm profile slots 1-3, e.g. {1: 'gaming', 2: 'gaming-max'}. Backs up first."""
    n = Nvml()
    ident = n.identity()
    dev = ident["pci"]["device"]
    cfg = firestorm_cfg(dev)
    if not cfg:
        raise ForgeError("FireStorm config not found", "install/run Zotac FireStorm once so it writes FireStorm_DID<id>.cfg", 3)
    default_w = n.power()["default_w"]
    text = cfg.read_text(encoding="latin-1")   # every byte round-trips, whatever code page FireStorm wrote
    cp = configparser.RawConfigParser()
    cp.optionxform = str
    cp.read_string(text)
    changes = {}
    for slot, name in mapping.items():
        if slot not in (1, 2, 3):
            raise ForgeError("FireStorm has profile slots 1, 2 and 3", "", 2)
        sec = f"GPU_0_Profile{slot}"
        if not cp.has_section(sec):
            raise ForgeError(f"{cfg.name} has no [{sec}]")
        vals = to_firestorm(get(name, ident), default_w)
        for k, v in vals.items():
            cp.set(sec, k, str(v))
        changes[sec] = {"preset": name, **vals}
    if dry:
        return {"cfg": str(cfg), "would_write": changes}
    require_admin("writing the FireStorm config under Program Files")
    backup = sub("backups") / f"{cfg.name}.{time.strftime('%Y%m%d-%H%M%S')}.bak"
    shutil.copy2(cfg, backup)
    buf = io.StringIO()
    cp.write(buf, space_around_delimiters=False)
    tmp = cfg.with_suffix(".cfg.tmp")
    tmp.write_text(buf.getvalue(), encoding="latin-1")
    replace_retry(tmp, cfg)
    # keep the oldest backup (the config before the forge touched it) and the newest (the rollback)
    old = sorted(sub("backups").glob(f"{cfg.name}.*.bak"))
    pruned = [str(b) for b in old[1:-1]]
    for b in old[1:-1]:
        b.unlink(missing_ok=True)
    log("preset.firestorm", cfg=str(cfg), backup=str(backup), changes=changes, pruned=pruned)
    running = firestorm_running()
    return {"cfg": str(cfg), "backup": str(backup), "pruned_backups": pruned, "written": changes, "firestorm_running": running,
            "note": ("FireStorm is running and may write its old profiles back when it exits: close it, run this export again, "
                     "then reopen it" if running else "open FireStorm and pick the profile number")}
