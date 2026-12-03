"""Re-apply a preset at every logon (clock caps and NVML offsets reset at reboot).

One scheduled task, 'GPU-Forge preset', run with highest privileges at logon. It runs
'gpuforge persist run', which refuses to apply when the machine gives a reason to doubt
the preset:

  - an unclean shutdown (Kernel-Power 41, EventLog 6008, bugcheck 1001) since the task was
    armed. Without this, an unstable preset re-applied 20 s after every logon is a crash loop.
  - a tuning sweep that did not finish.

A skipped apply trips the task; it stays off until 'gpuforge persist install <preset>' arms
it again. Explicit install/remove only.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

from .util import ForgeError, forge_root, home, is_windows, load_json, log, require_admin, win_events, write_json

TASK = "GPU-Forge preset"
UNCLEAN = {("Microsoft-Windows-Kernel-Power", 41), ("EventLog", 6008), ("Microsoft-Windows-WER-SystemErrorReporting", 1001)}


def state_path():
    return home() / "persist.json"


def state():
    try:
        return load_json(state_path())
    except (OSError, ValueError):
        return None


def _launcher():
    """The command the task runs, always with an absolute path: the task starts in System32, and
    'which' answers a relative path when the install was made from the forge folder."""
    own = forge_root() / "gpuforge.cmd"
    w = str(own) if own.exists() else (shutil.which("gpuforge.cmd") or shutil.which("gpuforge"))
    if w:
        return f'"{os.path.abspath(w)}"'
    return f'"{sys.executable}" -m gpuforge'


def task_problem(info: dict):
    """Why the installed task cannot do its job, or None: a launcher that is not an absolute path to
    an existing file, or a last run that failed."""
    run = info.get("Task To Run") or ""
    exe = run.split('"')[1] if run.startswith('"') and run.count('"') >= 2 else run.split(" ")[0]
    if not exe:
        return None
    if not os.path.isabs(exe) or not os.path.exists(exe):
        return f"the task runs {exe}, which is not an existing absolute path, so it fails at logon"
    last = info.get("Last Result")
    if last not in (None, "", "0", "267011"):   # 267011: has not run yet
        return f"the task's last run ended with result {last}"
    return None


def unclean_shutdowns_since(epoch: float):
    """Crash / power-loss markers in the System log since epoch seconds. Raises when the log could not be read."""
    if not is_windows():
        return []
    start = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(epoch))
    ev = win_events(f"LogName='System'; Id=41,6008,1001; StartTime=[datetime]'{start}'",
                    "Select-Object ProviderName,Id,@{n='t';e={$_.TimeCreated.ToString('s')}},"
                    "@{n='msg';e={($_.Message -replace '\\s+',' ').Substring(0,[Math]::Min(160,$_.Message.Length))}}", timeout=90)
    return [e for e in ev if (e.get("ProviderName"), e.get("Id")) in UNCLEAN]


def guard(st: dict, shutdowns: list, journal) -> str | None:
    """Why the logon apply must be skipped, or None. Pure, unit-tested."""
    if st.get("tripped"):
        return f"tripped earlier: {st['tripped'].get('reason')}"
    if journal:
        return "a tuning sweep did not finish (crash or kill)"
    if shutdowns:
        e = shutdowns[0]
        return f"unclean shutdown since the preset was armed ({e.get('ProviderName')} {e.get('Id')} at {e.get('t')})"
    return None


def status():
    st = state()
    r = subprocess.run(["schtasks", "/Query", "/TN", TASK, "/V", "/FO", "LIST"], capture_output=True, text=True)
    info = {}
    if r.returncode == 0:
        for line in r.stdout.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                if k.strip() in ("Task To Run", "Status", "Last Run Time", "Last Result", "Run As User"):
                    info[k.strip()] = v.strip()
    from . import presets
    return {"installed": r.returncode == 0, **info, "problem": task_problem(info) if r.returncode == 0 else None,
            "state": st, "firestorm_autorun": presets.firestorm_autorun()}


def install(preset: str):
    require_admin("installing the logon task")
    from . import presets
    presets.get(preset, presets.identity_or_none())   # a preset of this card, not of any card on file
    cmd = f"{_launcher()} persist run"
    r = subprocess.run(["schtasks", "/Create", "/F", "/TN", TASK, "/SC", "ONLOGON", "/RL", "HIGHEST", "/DELAY", "0000:20", "/TR", cmd],
                       capture_output=True, text=True)
    log("persist.install", preset=preset, rc=r.returncode)
    if r.returncode:
        raise ForgeError(f"schtasks failed: {(r.stderr or r.stdout).strip()}")
    arm(preset)
    return {"task": TASK, "runs": cmd, **status()}


def arm(preset: str):
    """(Re)arm the logon apply: only shutdowns after this moment can trip it."""
    st = {"preset": preset, "armed": time.strftime("%Y-%m-%dT%H:%M:%S"), "armed_epoch": time.time(), "tripped": None}
    write_json(state_path(), st)
    return st


def run(nvml_apply=None, shutdowns=None, journal=None):
    """What the logon task executes."""
    st = state()
    if not st or not st.get("preset"):
        raise ForgeError("no logon preset is installed", "gpuforge persist install <preset>", 3)
    from . import presets, tune
    try:
        sd = unclean_shutdowns_since(st.get("armed_epoch") or 0) if shutdowns is None else shutdowns
    except Exception as e:  # no proof of a clean shutdown: apply nothing this logon, but do not trip
        why = f"the System event log could not be read ({type(e).__name__})"
        log("persist.skip", preset=st["preset"], reason=why)
        return {"applied": False, "preset": st["preset"], "skipped": why,
                "fix": f"gpuforge preset apply {st['preset']} --elevate (the task tries again at the next logon)"}
    jr = tune.interrupted() if journal is None else journal
    why = guard(st, sd, jr)
    if why:
        if not st.get("tripped"):
            st["tripped"] = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "reason": why, "events": sd[:5]}
            write_json(state_path(), st)
        log("persist.skip", preset=st["preset"], reason=why)
        first = ("'gpuforge oc reset --elevate' puts the card at stock and closes the unfinished sweep" if jr
                 else "check 'gpuforge events' and lower the preset if it caused the crash")
        return {"applied": False, "preset": st["preset"], "skipped": why,
                "fix": f"{first}; then 'gpuforge persist install {st['preset']} --elevate' arms the task again"}
    r = (nvml_apply or presets.apply)(st["preset"])
    st["last_apply"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    write_json(state_path(), st)
    return {"applied": True, **r}


def remove():
    require_admin("removing the logon task")
    r = subprocess.run(["schtasks", "/Delete", "/F", "/TN", TASK], capture_output=True, text=True)
    state_path().unlink(missing_ok=True)
    log("persist.remove", rc=r.returncode)
    return {"task": TASK, "removed": r.returncode == 0}
