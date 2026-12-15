"""Health checks, each with a fix. They fail for different reasons, so every check names its group:
payload (the forge's own files), toolchain (Python, Git, Zig, a CUDA PyTorch), gpu (driver, card,
presets), state (an unfinished sweep, the logon preset), system (what the unlock route needs) and install
(the install record, the agent skill copies by content hash, configured paths that are gone)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import threading
from pathlib import Path

from . import __version__, bench, knowledge, presets, unlock
from .util import ForgeError, forge_root, is_admin, is_windows, load_json


def _c(group, name, status, detail, fix=""):
    return {"group": group, "name": name, "status": status, "detail": detail, "fix": fix}


def _background(fn):
    """Start fn now, collect its result later: the slow probes (PowerShell, another Python) overlap."""
    box = {}

    def work():
        try:
            box["value"] = fn()
        except Exception as e:  # a probe that breaks is a finding, reported by the check that reads it
            box["error"] = e
    t = threading.Thread(target=work, daemon=True)
    t.start()

    def result():
        t.join()
        if "error" in box:
            raise box["error"]
        return box["value"]
    return result


def _tree_hashes(folder: Path) -> dict:
    out = {}
    for f in sorted(folder.rglob("*")):
        if f.is_file():
            out[f.relative_to(folder).as_posix()] = hashlib.sha256(f.read_bytes()).hexdigest()
    return out


SKILL_FIX = "powershell -NoProfile -ExecutionPolicy Bypass -File Install.ps1 -Skills -SkipTests   (from the forge folder)"


def install_checks(state: Path | None = None, user_home: Path | None = None, root: Path | None = None, environ=None):
    """The install as this PC has it: the install record and the paths it names, the agent skill copies
    compared with the source by content hash (never by a version stamp), and GPUFORGE_* paths that are
    set but gone. All of it is a warning with a fix, never a red forge."""
    env = os.environ if environ is None else environ
    root = root or forge_root()
    if state is None:
        base = env.get("GPUFORGE_INSTALL_STATE") or (os.path.join(env["LOCALAPPDATA"], "GPUForge") if env.get("LOCALAPPDATA") else None)
        state = Path(base) if base else None
    user_home = user_home or Path(env.get("USERPROFILE") or Path.home())
    checks = []
    rec = None
    if state and (state / "install.json").exists():
        try:
            with open(state / "install.json", encoding="utf-8-sig") as f:
                rec = json.load(f)
        except (OSError, ValueError) as e:
            checks.append(_c("install", "install-record", "warn", f"{state / 'install.json'} is unreadable ({type(e).__name__})",
                             "powershell -NoProfile -ExecutionPolicy Bypass -File Install.ps1 -SkipTests"))
    if rec is None and not checks:
        checks.append(_c("install", "install-record", "info", "no install record: running from this folder",
                         "powershell -NoProfile -ExecutionPolicy Bypass -File Install.ps1 puts 'gpuforge' on PATH"))
    elif rec is not None:
        gone = [f"{k} {rec[k]}" for k in ("root", "launcher") if rec.get(k) and not Path(str(rec[k])).exists()]
        here = rec.get("root") and Path(str(rec["root"])).exists() and os.path.samefile(str(rec["root"]), root)
        if gone:
            checks.append(_c("install", "install-record", "warn", "configured path no longer exists: " + ", ".join(gone),
                             "run Install.ps1 from the forge folder you use now"))
        elif not here:
            checks.append(_c("install", "install-record", "warn", f"the installed launcher runs {rec.get('root')}, this run is {root}",
                             "run Install.ps1 from the folder that should own the 'gpuforge' command"))
        elif rec.get("version") != __version__:
            checks.append(_c("install", "install-record", "warn", f"install record says {rec.get('version')}, this folder is {__version__}",
                             "powershell -NoProfile -ExecutionPolicy Bypass -File Install.ps1 -SkipTests"))
        else:
            checks.append(_c("install", "install-record", "pass", f"{__version__} from this folder"))
    src = root / "skills" / "gpu-forge"
    if src.is_dir():
        want = _tree_hashes(src)
        targets = [Path(str(p)) for p in (rec or {}).get("skills") or []] or \
                  [user_home / ".claude" / "skills" / "gpu-forge", user_home / ".agents" / "skills" / "gpu-forge"]
        for t in targets:
            if not t.is_dir():
                if rec and str(t) in [str(p) for p in rec.get("skills") or []]:
                    checks.append(_c("install", "skill-drift", "warn", f"{t} is recorded but gone", SKILL_FIX))
                continue
            have = _tree_hashes(t)
            diff = sorted(k for k in set(want) | set(have) if want.get(k) != have.get(k))
            checks.append(_c("install", "skill-drift", "warn" if diff else "pass",
                             f"{t}: " + (f"differs from the source in {', '.join(diff[:5])}" if diff else "matches the source (SHA-256)"),
                             SKILL_FIX if diff else ""))
    for k in ("GPUFORGE_TORCH_PYTHON", "GPUFORGE_ZIG", "GPUFORGE_ADA_DIR", "GPUFORGE_ROOT"):
        if env.get(k) and not Path(env[k]).exists():
            checks.append(_c("install", "configured-path", "warn", f"{k}={env[k]} does not exist", f"set {k} to an existing path, or remove it"))
    return checks


def run():
    checks, gpu = [], None
    logon_task = dict   # no task to look at
    torch_python = _background(bench.find_torch_python)
    if is_windows():
        from . import persist, system
        bitlocker = _background(system.bitlocker_c)
        if persist.state():
            logon_task = _background(persist.status)
    # payload
    try:
        lk = load_json(forge_root() / "tools.lock.json")
        knowledge.facts()
        checks.append(_c("payload", "payload", "pass", f"lock ada-windows {lk['ada-windows']['commit'][:12]}, {len(presets.all_presets())} presets"))
    except (OSError, ValueError, KeyError, ForgeError) as e:
        checks.append(_c("payload", "payload", "fail", str(e), getattr(e, "fix", "") or "reinstall the forge (Install.ps1)"))
    # toolchain
    checks.append(_c("toolchain", "python", "pass" if sys.version_info >= (3, 10) else "fail", sys.version.split()[0], "install Python 3.10+"))
    checks.append(_c("toolchain", "git", "pass" if shutil.which("git") else "warn", shutil.which("git") or "missing", "install Git (needed by 'unlock fetch')"))
    try:
        z = unlock.find_zig()
    except (OSError, ValueError, KeyError):
        z = None
    checks.append(_c("toolchain", "zig", "pass" if z else "warn", str(z) if z else "pinned Zig not found", "gpuforge setup --unlock"))
    try:
        tp = torch_python()
    except Exception:
        tp = None
    checks.append(_c("toolchain", "torch-python", "pass" if tp else "warn",
                     f"{tp['python']} ({tp['source']})" if tp else "no Python with CUDA PyTorch found: bench, tune and preset validate need one",
                     "gpuforge setup --torch, or set GPUFORGE_TORCH_PYTHON"))
    # GPU
    try:
        from .nvml import Nvml
        n = Nvml()
        gpu = n.status()
        dev = gpu["identity"]["pci"].get("device_id")
        c = knowledge.card(dev)
        checks.append(_c("gpu", "gpu", "pass", f"{gpu['identity']['name']} {dev} subsys {gpu['identity']['pci'].get('subsystem')} driver {gpu['identity']['driver']}"))
        if c:
            ada = c["unlock"].get("ada-windows", "none")
            checks.append(_c("gpu", "unlock-admission", "pass" if ada in ("verified", "reported") else "warn",
                             f"{c['name']}: ada-windows={ada}, linux={c['unlock'].get('linux-gpu-unlock')}, windows-gpu-unlock={c['unlock'].get('windows-gpu-unlock')}",
                             "" if ada != "none" else "no Windows unlock route admits this card"))
        else:
            checks.append(_c("gpu", "unlock-admission", "warn", f"{dev} not in the card table", "no known unlock route"))
        mine = presets.match(gpu["identity"])
        here = [p for p in mine if not p.get("measured_on_board")]
        checks.append(_c("gpu", "presets", "pass" if here else "warn",
                         f"{len(here)} presets for this card" if here or not mine
                         else f"{len(mine)} presets from another board of this chip (proposals, not measured here)",
                         "run 'gpuforge tune', then 'gpuforge preset from-tune', to measure this card"))
    except ForgeError as e:
        checks.append(_c("gpu", "gpu", "fail", str(e), e.fix))
    # tuning safety state
    from . import persist, tune
    j = tune.interrupted()
    checks.append(_c("state", "sweep-journal", "warn" if j else "pass",
                     (f"a sweep stopped during {j.get('pending') or 'its setup'} ({j.get('t')})"
                      + (f": {j['note']}" if j.get("note") else "")) if j else "no interrupted sweep",
                     ("'gpuforge oc reset --elevate' puts the card at stock and closes it (the next tune or preset validate "
                      "does the same); the logon preset stays off until then") if j else ""))
    ps = persist.state()
    if ps:
        try:
            broken = logon_task().get("problem")
        except Exception:
            broken = None
        if broken:
            checks.append(_c("state", "logon-task", "warn", broken, f"gpuforge persist install {ps.get('preset')} --elevate"))
        trip = ps.get("tripped")
        checks.append(_c("state", "logon-preset", "warn" if trip else "pass",
                         f"'{ps.get('preset')}' " + (f"NOT applied: {trip.get('reason')}" if trip else f"armed {ps.get('armed')}"),
                         f"gpuforge events; then 'gpuforge persist install {ps.get('preset')}' to arm it again" if trip else ""))
    # system (Windows): what the unlock route needs. A value that could not be read is never shown as "off".
    if is_windows():
        def onoff(name, label, value, fix_on, fix_unknown):
            if value is None:
                return _c("system", name, "warn", f"{label} state could not be read", fix_unknown)
            return _c("system", name, "warn" if value else "pass", f"{label} {'on' if value else 'off'}", fix_on if value else "")
        checks.append(onoff("secure-boot", "Secure Boot", system.secure_boot(),
                            "unlock route needs it off: BIOS > Boot > Secure Boot > OS Type 'Other OS' (ASUS)",
                            "legacy (CSM) boot has no Secure Boot state: the unlock route needs UEFI boot; 'gpuforge unlock check' (elevated) decides"))
        checks.append(onoff("fast-startup", "Fast Startup", system.fast_startup(),
                            "powercfg /h off  (elevated)  or Control Panel > Power Options > uncheck 'Turn on fast startup'",
                            "check Control Panel > Power Options > 'Turn on fast startup'; 'gpuforge unlock check' (elevated) decides"))
        try:
            bl = bitlocker()
        except Exception as e:
            bl = {"protection": f"not readable ({type(e).__name__})", "state": "unknown", "source": "-"}
        checks.append(_c("system", "bitlocker", "pass" if bl["state"] == "off" else "warn", f"C: {bl.get('protection')} ({bl.get('source')})",
                         "" if bl["state"] == "off" else
                         "turn off BitLocker / Device Encryption and wait for decryption before installing the unlock" if bl["state"] == "on"
                         else "the state is not a plain 'off': 'gpuforge unlock check' (elevated) reads it exactly"))
        nv = system.display_adapters()
        checks.append(_c("system", "display-adapters", "pass" if len(nv) == 1 else "warn", ", ".join(a.get("Name", "?") for a in nv) or "none found",
                         "the unlock route needs exactly one PCI display adapter (disable the iGPU in BIOS)" if len(nv) != 1 else ""))
        mons = system.monitors()
        checks.append(_c("system", "monitors", "pass" if len(mons) == 1 else "warn", f"{len(mons)} monitor(s)",
                         "the one 4080 SUPER report stopped at 'ownership' with three displays; trial with one" if len(mons) > 1 else ""))
        checks.append(_c("system", "elevated", "pass" if is_admin() else "info", "administrator" if is_admin() else "normal user",
                         "" if is_admin() else "oc/tune/preset apply/unlock install need an elevated terminal (or --elevate)"))
    try:
        checks += install_checks()
    except (OSError, ValueError) as e:   # the install picture is advice; it never breaks the report
        checks.append(_c("install", "install-record", "warn", f"could not read the install ({type(e).__name__}: {e})", SKILL_FIX))
    fails = [c for c in checks if c["status"] == "fail"]
    groups = {}
    for c in checks:
        g = groups.setdefault(c["group"], "pass")
        if c["status"] == "fail" or (c["status"] == "warn" and g == "pass"):
            groups[c["group"]] = c["status"]
    return {"checks": checks, "groups": groups, "gpu": gpu, "ok": not fails}
