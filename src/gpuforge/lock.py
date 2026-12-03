"""One GPU load at a time on this machine.

Two sessions stressing one GPU give both wrong numbers and have crashed a PC. Commands that load the
card (bench, tune, preset validate) hold the machine's 'gpu' lock for the run. The lock is a small
JSON file; the folder and the record are the ones the Ultimate-AI-Starter-Bundle's machine_lock.py
uses, so its tools and every forge that follows the convention exclude each other. Nothing else
from that bundle is needed: without it, two gpuforge runs still exclude each other.

A lock whose process is gone or whose time has passed is stale and is taken over. A held lock is
reported (exit 3) with the holder's name; --no-lock runs anyway.
"""
from __future__ import annotations

import contextlib
import json
import os
import time
from pathlib import Path

from .util import ForgeError, log

RESOURCE = "gpu"


def lock_dir() -> Path:
    base = os.environ.get("UABS_LOCK_DIR") or os.path.join(
        os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.local/state"), "Ultimate-AI-Starter-Bundle", "locks")
    return Path(base)


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            # Access denied (5) means the process exists and this one may not look at it, e.g. an elevated
            # tune seen from a normal shell: a holder that cannot be asked is alive, never stale.
            return ctypes.get_last_error() == 5
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        k.CloseHandle(ctypes.c_void_p(h))
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _load(path: Path):
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return info if isinstance(info, dict) else None


def _young(path: Path, now: float) -> bool:
    try:
        return now - path.stat().st_mtime < 5
    except OSError:
        return False


def stale(info: dict, now: float) -> bool:
    try:
        expires, pid = float(info.get("expires", 0)), int(info.get("pid") or 0)
    except (TypeError, ValueError):
        return True
    return expires < now or bool(pid and not _alive(pid))


def _take_over(path: Path, now: float) -> None:
    """Remove a stale lock under a short-lived guard file, so two processes that saw the same stale
    lock cannot both remove it (the second would delete the first one's fresh lock)."""
    guard = path.with_suffix(".takeover")
    try:
        fd = os.open(str(guard), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        with contextlib.suppress(OSError):
            if now - guard.stat().st_mtime > 30:  # left by a process that died mid-takeover
                guard.unlink()
        time.sleep(0.2)
        return
    os.close(fd)
    try:
        cur = _load(path)
        if cur is None or stale(cur, now):
            with contextlib.suppress(FileNotFoundError):
                path.unlink()
    finally:
        with contextlib.suppress(OSError):
            guard.unlink()


def acquire(holder: str, ttl: int):
    """(True, our record) or (False, the live record of whoever holds it)."""
    d = lock_dir()
    d.mkdir(parents=True, exist_ok=True)
    path, now = d / (RESOURCE + ".json"), time.time()
    info = {"resource": RESOURCE, "holder": " ".join(holder.split()), "pid": os.getpid(),
            "since": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "expires": now + ttl}
    for _ in range(5):
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            cur = _load(path)
            if cur is None and _young(path, now):   # created a moment ago, its record not written yet
                time.sleep(0.2)
                cur = _load(path)
                if cur is None and _young(path, now):
                    return False, {"holder": "another run that is starting"}
            if cur is None or stale(cur, now):
                _take_over(path, now)
                continue
            return False, cur
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(info, f)
        return True, info
    return False, _load(path) or {}


def release():
    path = lock_dir() / (RESOURCE + ".json")
    cur = _load(path)
    if cur and cur.get("pid") == os.getpid():
        with contextlib.suppress(OSError):
            path.unlink()


@contextlib.contextmanager
def gpu(holder: str, ttl: int = 3600, enabled: bool = True):
    """Hold the machine's GPU lock for the block. A lock folder that cannot be written is logged and
    the run goes on: the lock protects against a second load, it is not a permission to run."""
    held = False
    if enabled:
        try:
            held, info = acquire(holder, ttl)
        except OSError as e:
            log("lock.unavailable", error=str(e))
            held, info = None, {}
        if held is False:
            raise ForgeError(f"the GPU is in use by another run: {info.get('holder') or 'unknown'} (since {info.get('since')})",
                             "wait for it to finish, then run this again; --no-lock runs anyway (both runs will then read wrong numbers)", 3)
    try:
        yield bool(held)
    finally:
        if held:
            release()
