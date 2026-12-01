"""Health checks, each with a fix. Toolchain, GPU discovery and the forge payload fail for
different reasons, so they are reported separately."""
from __future__ import annotations

import shutil
import sys

from . import bench, knowledge, presets, unlock
from .util import ForgeError, forge_root, is_windows, load_json


def _c(name, status, detail, fix=""):
    return {"name": name, "status": status, "detail": detail, "fix": fix}


def run(offline=False):
    checks, gpu = [], None
    # payload
    try:
        lk = load_json(forge_root() / "tools.lock.json")
        knowledge.facts()
        checks.append(_c("payload", "pass", f"lock ada-windows {lk['ada-windows']['commit'][:12]}, {len(presets.all_presets())} presets"))
    except (OSError, ValueError, KeyError) as e:
        checks.append(_c("payload", "fail", str(e), "reinstall the forge (Install.ps1)"))
    # toolchain
    checks.append(_c("python", "pass" if sys.version_info >= (3, 10) else "fail", sys.version.split()[0], "install Python 3.10+"))
    checks.append(_c("git", "pass" if shutil.which("git") else "warn", shutil.which("git") or "missing", "install Git (needed by 'unlock fetch')"))
    z = unlock.find_zig()
    checks.append(_c("zig", "pass" if z else "warn", str(z) if z else "pinned Zig 0.15.2 not found", "gpuforge setup --unlock"))
    tp = bench.find_torch_python()
    checks.append(_c("torch-python", "pass" if tp else "warn",
                     f"{tp['python']} ({tp['source']})" if tp else "no Python with CUDA PyTorch found: bench, tune and preset validate need one",
                     "gpuforge setup --torch, or set GPUFORGE_TORCH_PYTHON"))
    # GPU
    try:
        from .nvml import Nvml
        n = Nvml()
        gpu = n.status()
        dev = gpu["identity"]["pci"].get("device_id")
        c = knowledge.card(dev)
        checks.append(_c("gpu", "pass", f"{gpu['identity']['name']} {dev} subsys {gpu['identity']['pci'].get('subsystem')} driver {gpu['identity']['driver']}"))
        if c:
            ada = c["unlock"].get("ada-windows", "none")
            checks.append(_c("unlock-admission", "pass" if ada in ("verified", "reported") else "warn",
                             f"{c['name']}: ada-windows={ada}, linux={c['unlock'].get('linux-gpu-unlock')}, windows-gpu-unlock={c['unlock'].get('windows-gpu-unlock')}",
                             "" if ada != "none" else "no Windows unlock route admits this card"))
        else:
            checks.append(_c("unlock-admission", "warn", f"{dev} not in the card table", "no known unlock route"))
        checks.append(_c("presets", "pass" if presets.match(gpu["identity"]) else "warn",
                         f"{len(presets.match(gpu['identity']))} presets for this card", "run 'gpuforge tune' to measure one"))
    except ForgeError as e:
        checks.append(_c("gpu", "fail", str(e), e.fix))
    # tuning safety state
    from . import persist, tune
    j = tune.interrupted()
    checks.append(_c("sweep-journal", "warn" if j else "pass",
                     (f"a sweep stopped during {j.get('pending') or 'its setup'} ({j.get('t')})"
                      + (f": {j['note']}" if j.get("note") else "")) if j else "no interrupted sweep",
                     ("'gpuforge oc reset --elevate' puts the card at stock and closes it (the next tune or preset validate "
                      "does the same); the logon preset stays off until then") if j else ""))
    ps = persist.state()
    if ps:
        trip = ps.get("tripped")
        checks.append(_c("logon-preset", "warn" if trip else "pass",
                         f"'{ps.get('preset')}' " + (f"NOT applied: {trip.get('reason')}" if trip else f"armed {ps.get('armed')}"),
                         f"gpuforge events; then 'gpuforge persist install {ps.get('preset')}' to arm it again" if trip else ""))
    # system (Windows)
    if is_windows():
        from . import system
        sb, fs = system.secure_boot(), system.fast_startup()
        checks.append(_c("secure-boot", "warn" if sb else "pass", f"Secure Boot {'on' if sb else 'off'}",
                         "unlock route needs it off: BIOS > Boot > Secure Boot > OS Type 'Other OS' (ASUS)" if sb else ""))
        checks.append(_c("fast-startup", "warn" if fs else "pass", f"Fast Startup {'on' if fs else 'off'}",
                         "powercfg /h off  (elevated)  or Control Panel > Power Options > uncheck 'Turn on fast startup'" if fs else ""))
        bl = system.bitlocker_c()
        on = bl.get("protection") in ("On", "1", "Encrypting/Suspended")
        checks.append(_c("bitlocker", "warn" if on else "pass", f"C: {bl.get('protection')} ({bl.get('source')})",
                         "turn off BitLocker / Device Encryption before installing the unlock" if on else ""))
        nv = [a for a in system.display_adapters() if "PCI\\VEN_" in str(a.get("PNPDeviceID", ""))]
        checks.append(_c("display-adapters", "pass" if len(nv) == 1 else "warn", ", ".join(a.get("Name", "?") for a in nv),
                         "the unlock route needs exactly one PCI display adapter (disable the iGPU in BIOS)" if len(nv) != 1 else ""))
        mons = system.monitors()
        checks.append(_c("monitors", "pass" if len(mons) == 1 else "warn", f"{len(mons)} monitor(s)",
                         "the one 4080 SUPER report stopped at 'ownership' with three displays; trial with one" if len(mons) > 1 else ""))
        from .util import is_admin
        checks.append(_c("elevated", "pass" if is_admin() else "info", "administrator" if is_admin() else "normal user",
                         "" if is_admin() else "oc/tune/preset apply/unlock install need an elevated terminal"))
    fails = [c for c in checks if c["status"] == "fail"]
    return {"checks": checks, "gpu": gpu, "ok": not fails}
