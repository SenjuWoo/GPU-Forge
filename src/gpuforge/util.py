"""Shared helpers: errors with fixes, forge home, PowerShell calls, admin check."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

PKG = Path(__file__).resolve().parent
KNOWLEDGE = PKG / "knowledge"
PRESETS = PKG / "presets"


class ForgeError(Exception):
    """A failure the user can act on. code: 1 failure, 3 environment."""

    def __init__(self, message, fix="", code=1):
        super().__init__(message)
        self.fix = fix
        self.code = code


class UsageError(ForgeError):
    """A call the parser or a command refused (exit 2). next: the one command to run next, when the
    caller knows it better than the generic '<the command> --help'."""

    def __init__(self, message, fix="", next=None):
        super().__init__(message, fix, 2)
        self.next = next


def forge_root() -> Path:
    """Checkout root (holds tools.lock.json). Falls back to the package parent chain."""
    env = os.environ.get("GPUFORGE_ROOT")
    if env:
        return Path(env)
    return PKG.parent.parent


def home() -> Path:
    """Forge-owned writable state: upstream checkouts, tools, results, backups, logs."""
    env = os.environ.get("GPUFORGE_HOME")
    h = Path(env) if env else forge_root() / ".gpuforge"
    h.mkdir(parents=True, exist_ok=True)
    return h


def sub(name: str) -> Path:
    p = home() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


LOG_MAX_BYTES = 2 * 1024 * 1024


def log(event: str, **kw):
    """Quiet JSONL diagnostic log; never raises. At LOG_MAX_BYTES the file becomes gpuforge.jsonl.1
    (replacing the one before it), so the log holds between one and two times that much."""
    try:
        path = sub("logs") / "gpuforge.jsonl"
        try:
            if path.stat().st_size >= LOG_MAX_BYTES:
                os.replace(path, path.with_name(path.name + ".1"))
        except OSError:
            pass
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event, **kw}) + "\n")
    except OSError:
        pass


def load_json(path: Path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path: Path, data):
    """Atomic and durable write: temp file in the same folder, fsync, then replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, default=str)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())  # without this a system crash right after the rename leaves a file of NULs
    replace_retry(tmp, path)


def replace_retry(src, dst, attempts=40, pause=0.05):
    """os.replace that waits out a short-lived hold on the target: on Windows a virus scanner or the search
    indexer opens a freshly written file for a moment, and the replace fails with access denied."""
    for i in range(attempts):
        try:
            return os.replace(src, dst)
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(pause)


def is_windows() -> bool:
    return sys.platform == "win32"


def is_admin() -> bool:
    if not is_windows():
        return os.geteuid() == 0 if hasattr(os, "geteuid") else False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


def require_admin(what: str):
    if not is_admin():
        raise ForgeError(f"{what} needs an elevated (administrator) terminal",
                         "open Terminal/PowerShell with 'Run as administrator' and run the same gpuforge command", 3)


def ps_env(environ=None) -> dict:
    """Environment for a Windows PowerShell 5.1 child. A PSModulePath inherited from a PowerShell 7 parent
    points 5.1 at 7's modules, and built-in cmdlets such as Get-FileHash can fail to load; without the
    variable, 5.1 builds its own default."""
    env = dict(os.environ if environ is None else environ)
    for k in [k for k in env if k.upper() == "PSMODULEPATH"]:
        del env[k]
    return env


def powershell(script: str, timeout=60) -> str:
    """Run a PowerShell snippet (argv, no shell string) and return stdout."""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
                           capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace", env=ps_env())
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.strip()


def powershell_list(script: str, timeout=60) -> list:
    """Run a query and return its objects as a list. Raises when PowerShell did not complete, so a
    source that could not be read is never mistaken for an empty one."""
    mark = "GPUFORGE-RESULT:"
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                            f"$r = @({script}); '{mark}' + (ConvertTo-Json -InputObject $r -Depth 4 -Compress)"],
                           capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace", env=ps_env())
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ForgeError(f"a PowerShell query did not complete ({type(e).__name__})", "run the command again") from e
    line = next((x for x in reversed((r.stdout or "").splitlines()) if x.startswith(mark)), None)
    if line is None:
        raise ForgeError("a PowerShell query did not complete", ((r.stderr or "").strip()[:200] or "run the command again"))
    try:
        data = json.loads(line[len(mark):] or "[]")
    except json.JSONDecodeError as e:
        raise ForgeError(f"a PowerShell query returned unreadable output ({e})", "run the command again") from e
    if isinstance(data, dict) and set(data) == {"value", "Count"}:  # Windows PowerShell 5.1 wraps some arrays
        data = data["value"]
    if data is None:
        return []
    return data if isinstance(data, list) else [data]


def win_events(filter_ht: str, pipeline: str = "", timeout=60) -> list:
    """Events from a Windows log through Get-WinEvent -FilterHashtable @{<filter_ht>}, piped into
    <pipeline>. 'No event matches' is the only empty answer: a log that cannot be opened or read
    (missing, access denied, service stopped) raises, like every other failure of the query."""
    # The pipeline sits inside the try so that a 'Select-Object -First n' in it stops the log read early.
    q = ("$(try { Get-WinEvent -FilterHashtable @{" + filter_ht + "} -ErrorAction Stop"
         + (" | " + pipeline if pipeline else "")
         + " } catch { if ($_.FullyQualifiedErrorId -notlike 'NoMatchingEventsFound*') { throw } })")
    return powershell_list(q, timeout=timeout)


def powershell_json(script: str, timeout=60):
    out = powershell(script + " | ConvertTo-Json -Depth 4 -Compress", timeout)
    if not out:
        return None
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return None
