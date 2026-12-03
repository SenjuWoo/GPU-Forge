"""Measured tuning: memory and core by error-checked ramp, undervolt by clock cap.

Safety rules (each one exists because a sweep on the reference card broke it):

  1. Tuned values are live only while the worker's load is running. The worker starts a
     light load and reports ready, the parent raises the offsets, the worker tests, the
     parent lowers the offsets, and only then does the worker stop. Between steps the card
     sits at stock clocks. Idle is harsher than the test for memory: compute runs the
     memory at the P2 clock, 250 nvidia-smi MHz below the idle/game P0 clock, so an offset
     left applied after the load ends puts the desktop 250 MHz above what was tested.
     If the parent dies, the worker puts the card back to stock itself.
  2. A step starts with a short error pre-check and stops at the first wrong result.
  3. Memory is ramped at stock core; core is ramped at the memory pick.
  4. The ramp has a default ceiling and stays below any failure recorded for this card.
  5. Bandwidth is reported but never used as a stop signal: on GDDR6X it kept rising
     into total corruption.
  6. A journal entry is fsynced before each step, so a hard crash leaves the failing
     step on disk and the next run stays below it.
  7. A step that could not be judged (worker would not start, out of memory, event log
     unreadable, process killed) is inconclusive: the ramp stops there, and it is neither
     a pass nor a recorded failure.
  8. Every phase stops at its first failing step, the undervolt caps included: a cap that
     fails says the offsets fail, and the remaining caps would load them again.

Quick mode (every other ramp step, short checks) and a time budget exist for iterating. A
quick sweep's failures count like any other; its passes never become a 'measured' preset.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from . import bench
from .util import ForgeError, home, is_windows, load_json, log, require_admin, sub, write_json

MEM_STEPS = [0, 500, 1000, 1500, 2000, 2250, 2500, 2750, 3000]   # NVML units (FireStorm = /2)
MEM_MAX_DEFAULT = 3000
MEM_STEP_ABOVE = 250               # step size past the default ceiling (--mem-max)
CORE_STEPS = [0, 100, 150, 180, 210, 240, 270, 300]
CORE_MAX_DEFAULT = 300
UV_CAPS = [2655, 2715, 2775, 2835]  # fallback when the uncapped clock could not be read
UV_BELOW = (270, 210, 150, 90)      # caps tried, MHz below the uncapped clock
UV_SPEED_FLOOR = 0.90              # a cap is recommended only if it keeps this share of the uncapped speed
P2_MARGIN_NVML = 500               # compute tests the memory 500 NVML units below the game clock
MEM_MARGIN_NVML = 500              # extra distance below the last passing step
MEM_FAIL_GAP_NVML = 2000           # distance kept below any step that failed
CORE_MARGIN = 30
CORE_FAIL_GAP = 60
BUSY_PCT = 15                      # idle GPU utilisation above this between steps = another app is loading it
# (seconds per timed test, seconds of error check) per phase: full, and quick mode
TIMES = {"mem": (6, 12), "core": (6, 20), "uv": (8, 10)}
TIMES_QUICK = {"mem": (3, 5), "core": (3, 8), "uv": (4, 5)}

RESET_IDS = {13, 14, 153}          # nvlddmkm: graphics exception, TDR, recovered reset
DISPLAY_RESET_IDS = {4101}         # Display: driver stopped responding and recovered


def driver_resets_since(epoch: float):
    """nvlddmkm / Display reset events since epoch seconds (System log, readable without elevation).
    Raises when the log could not be read."""
    from .util import win_events
    if not is_windows():
        return []
    start = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(epoch))
    ev = win_events(f"LogName='System'; StartTime=[datetime]'{start}'",
                    "Where-Object { $_.ProviderName -in 'nvlddmkm','Display' } | Select-Object ProviderName,Id,"
                    "@{n='t';e={$_.TimeCreated.ToString('s')}}", timeout=60)
    return [e for e in ev if (e.get("ProviderName") == "nvlddmkm" and e.get("Id") in RESET_IDS)
            or (e.get("ProviderName") == "Display" and e.get("Id") in DISPLAY_RESET_IDS)]


# --- pure rules (unit-tested) ----------------------------------------------------

def mem_steps(ceiling: int):
    s = [x for x in MEM_STEPS if x <= ceiling]
    x = MEM_STEPS[-1] + MEM_STEP_ABOVE
    while x <= ceiling:
        s.append(x)
        x += MEM_STEP_ABOVE
    return s


def thin(steps):
    """Quick mode: every other step, always keeping the first and the last (the ceiling is still tested)."""
    s = list(steps)
    return s if len(s) < 4 else sorted(set(s[::2]) | {s[-1]})


def _pass_fail(steps, phase, key):
    """Highest value of the unbroken passing run from the start, and the first failing value.
    An inconclusive step ends the run without counting as either."""
    last, fail = None, None
    for x in steps:
        if x.get("phase") != phase:
            continue
        if x.get("inconclusive"):
            break
        if x.get("unstable"):
            fail = x[key]
            break
        last = x[key]
    return last, fail


def recommend_mem(steps, known_fail=None):
    """Game (P0) memory offset from the compute ramp. Never bandwidth-driven.

    pick = last pass - 500 (P2/P0 gap) - 500 (margin), and at least 2000 below any failure.
    """
    last, fail = _pass_fail(steps, "mem", "mem_nvml")
    fails = [f for f in (fail, known_fail) if f is not None]
    pick = (last or 0) - P2_MARGIN_NVML - MEM_MARGIN_NVML
    if fails:
        pick = min(pick, min(fails) - MEM_FAIL_GAP_NVML)
    pick = max(0, pick // 250 * 250)
    bw = [[x["mem_nvml"], x.get("membw")] for x in steps
          if x.get("phase") == "mem" and isinstance(x.get("membw"), (int, float))]
    return {"last_pass_nvml": last, "first_fail_nvml": min(fails) if fails else None,
            "recommended_nvml": pick, "recommended_firestorm": pick // 2, "bandwidth_gbps": bw,
            "rule": "last pass -1000 NVML (P2/P0 gap + margin), and 2000 below any failure"}


def recommend_core(steps, known_fail=None):
    last, fail = _pass_fail(steps, "core", "core")
    fails = [f for f in (fail, known_fail) if f is not None]
    pick = (last or 0) - CORE_MARGIN
    if fails:
        pick = min(pick, min(fails) - CORE_FAIL_GAP)
    return {"last_pass": last, "first_fail": min(fails) if fails else None, "recommended": max(0, pick),
            "rule": "last pass -30 MHz, and 60 below any failure"}


def recommend_uv(ref, rows):
    """Best TFLOPS per watt among the caps that keep 90 % of the uncapped speed."""
    ref_tf = ref.get("fp16") if isinstance(ref.get("fp16"), (int, float)) else 0
    ok = [x for x in rows if isinstance(x.get("fp16"), (int, float)) and x["fp16"] >= ref_tf * UV_SPEED_FLOOR and x.get("tflops_per_w")]
    pick = max(ok, key=lambda x: x["tflops_per_w"]) if ok else None
    return {"uncapped_fp16": ref_tf, "uncapped_power_w": (ref.get("fp16_tel") or {}).get("power_avg_w"),
            "core": ref.get("core"), "mem_nvml": ref.get("mem_nvml"), "speed_floor": UV_SPEED_FLOOR,
            "caps": rows, "recommended_cap": pick["cap"] if pick else None}


def uv_caps(ref):
    mhz = (ref.get("fp16_tel") or {}).get("gr_mhz_avg")
    if not mhz:
        return list(UV_CAPS)
    return [int(round((mhz - d) / 15) * 15) for d in UV_BELOW]


def inconclusive_reason(res: dict):
    """Why a worker result says nothing about the card (the worker never got to test, or ran out of memory)."""
    w = res.get("worker")
    if isinstance(w, dict):
        if w.get("infra"):
            return str(w.get("error"))[:200]
        if "out of memory" in str(w.get("error", "")).lower():
            return "the worker ran out of GPU memory: close other GPU programs"
    return None


def known_limits(identity: dict, results: Path | None = None):
    """Lowest failing memory / core value ever recorded for this card + board, across tune and soak
    files. A failed undervolt or soak step ran both offsets at once, so it counts against both."""
    pci = (identity or {}).get("pci") or {}
    out = {"mem_fail_nvml": None, "core_fail": None}
    folder = results or sub("results")
    for f in sorted(list(folder.glob("tune-*.json")) + list(folder.glob("soak-*.json"))):
        try:
            d = load_json(f)
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict):
            continue
        ip = (d.get("identity") or {}).get("pci") or {}
        if ip.get("device_id") != pci.get("device_id") or ip.get("subsystem") != pci.get("subsystem"):
            continue
        for s in d.get("steps") or []:
            if not isinstance(s, dict) or not s.get("unstable") or s.get("inconclusive"):
                continue
            ramp = {"mem": ("mem_fail_nvml", "mem_nvml"), "core": ("core_fail", "core")}.get(s.get("phase"))
            hits = [ramp] if ramp else [("mem_fail_nvml", "mem_nvml"), ("core_fail", "core")]
            for k, field in hits:
                v = s.get(field)
                # in a combined (uv / soak) step an offset of 0 was not under test
                if isinstance(v, int) and (v > 0 or ramp) and (out[k] is None or v < out[k]):
                    out[k] = v
    return out


# --- crash journal ---------------------------------------------------------------

def journal_path() -> Path:
    return home() / "sweep-journal.json"


def _boot_epoch():
    if not is_windows():
        try:
            with open("/proc/uptime", encoding="ascii") as f:
                return time.time() - float(f.read().split()[0])
        except (OSError, ValueError):
            return 0.0
    import ctypes
    f = ctypes.windll.kernel32.GetTickCount64
    f.restype = ctypes.c_ulonglong
    return time.time() - f() / 1000


def _proc_start(pid):
    """Creation time of a live process (None if it is gone). Guards against a reused pid: Fast Startup
    keeps the tick count running across a shutdown, so 'same boot' alone is not proof."""
    try:
        if is_windows():
            import ctypes
            from ctypes import wintypes
            k = ctypes.windll.kernel32
            k.OpenProcess.restype = wintypes.HANDLE
            h = k.OpenProcess(0x1000, False, int(pid))
            if not h:
                return None
            try:
                code = wintypes.DWORD()
                if not k.GetExitCodeProcess(wintypes.HANDLE(h), ctypes.byref(code)) or code.value != 259:
                    return None
                ft = [wintypes.FILETIME() for _ in range(4)]
                if not k.GetProcessTimes(wintypes.HANDLE(h), *[ctypes.byref(x) for x in ft]):
                    return None
                return (ft[0].dwHighDateTime << 32) | ft[0].dwLowDateTime
            finally:
                k.CloseHandle(wintypes.HANDLE(h))
        with open(f"/proc/{int(pid)}/stat", encoding="ascii", errors="replace") as f:
            return int(f.read().rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def _alive(j: dict) -> bool:
    """True while the sweep that wrote the journal still runs."""
    pid = j.get("pid")
    if not pid or (j.get("epoch") or 0) < _boot_epoch():
        return False
    now = _proc_start(pid)
    if now is None:
        return False
    return j.get("pstart") is None or j["pstart"] == now


def _read_journal(j: Path) -> dict:
    try:
        d = load_json(j)
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def interrupted():
    """The journal of a sweep that did not finish (crash, power loss, kill, failed restore), or None."""
    j = journal_path()
    if not j.exists():
        return None
    d = _read_journal(j)
    if _alive(d):
        return None
    done = d.get("absorbed") if isinstance(d.get("absorbed"), dict) else None
    return {"journal": str(j), **{k: d.get(k) for k in ("file", "label", "t", "note")},
            "pending": d.get("pending") or (done or {}).get("pending"), "recorded": bool(done)}


def _system_went_down(epoch: float) -> bool:
    if epoch < _boot_epoch():
        return True
    from . import persist
    try:
        return bool(persist.unclean_shutdowns_since(epoch))
    except Exception:  # an unreadable log must not turn a crash into "inconclusive"
        return True


def absorb_crash(clear=False):
    """Fold a leftover journal into its result file. If the system went down during the pending step,
    that step is a recorded failure, which known_limits() keeps every later ramp below. If only the
    sweep process was stopped, the step is inconclusive.

    The journal itself stays, marked as recorded, until a new sweep takes it over or 'gpuforge oc
    reset' closes it (clear=True). While it exists the logon task applies nothing and the next sweep
    does not trust the offsets it finds on the card, whatever stops that sweep from starting."""
    j = journal_path()
    if not j.exists():
        return None
    d = _read_journal(j)
    if _alive(d):
        raise ForgeError(f"a sweep is already running (pid {d.get('pid')})", "wait for it to finish", 3)
    if isinstance(d.get("absorbed"), dict):
        info = d["absorbed"]
    else:
        info = {k: d.get(k) for k in ("file", "label", "t", "pending", "note")}
        info["crashed"] = _system_went_down(d.get("epoch") or 0)
        if d.get("pending") and d.get("file"):
            tf = Path(d["file"])
            if not tf.parent.exists():  # the forge home moved (an update): the record belongs to today's results
                tf = sub("results") / tf.name
            try:
                td = load_json(tf)
                if not isinstance(td, dict) or not isinstance(td.get("steps"), list):
                    raise ValueError("not a result file")
            except (OSError, ValueError):  # the crash can leave the result file unreadable
                td = {"label": d.get("label"), "identity": d.get("identity"), "steps": [],
                      "reconstructed": "from the sweep journal"}
            step = {**d["pending"], "t0": d.get("t")}
            if info["crashed"]:
                step.update(unstable=True, inconclusive=None, crash="the system went down during this step")
            else:
                step.update(unstable=False, inconclusive="the sweep process was stopped during this step; the system stayed up")
            td["steps"].append(step)
            td["aborted"] = "stopped during a step"
            write_json(tf, td)
        log("tune.crash_absorbed", **info)
        if not clear:
            write_json(j, {**d, "pending": None, "absorbed": info})
    if clear:
        j.unlink(missing_ok=True)
    return info


def reset_to_stock(n):
    """What 'gpuforge oc reset' does: offsets, clock cap and power limit back to stock, each written
    on its own and the offsets first, so one refused write cannot keep another value raised. The card
    then provably holds stock clocks, so a leftover sweep journal is recorded and closed."""
    done, errs = {}, []
    for name, kw in (("memory offset", lambda: {"mem_nvml": 0}), ("core offset", lambda: {"core": 0}),
                     ("clock cap", lambda: {"unlock": True}), ("power limit", lambda: {"power_w": n.power()["default_w"]})):
        try:
            done.update(n.apply(**kw()) or {})
        except Exception as err:
            errs.append(f"{name}: {err}")
    if errs:
        raise ForgeError("the card could not be put back to stock completely (" + "; ".join(errs) + ")",
                         "reboot: clock offsets and caps do not survive it")
    from . import presets
    presets.forget_applied()
    closed = None
    try:
        closed = absorb_crash(clear=True)
    except ForgeError as e:  # a sweep is running right now: it owns the journal
        done["sweep"] = str(e)
    return done, closed


def _cap_in_force(original: dict):
    """The clock cap of the preset applied last, if the card still holds that preset's offsets. NVML
    cannot read a cap back from the card, so this record is the only way to give it back after a sweep."""
    from . import presets
    a = presets.last_applied()
    if (a and a.get("lock_max") and (a.get("epoch") or 0) >= _boot_epoch()
            and (a.get("core"), a.get("mem_nvml")) == (original["core"], original["mem"])):
        return int(a["lock_max"])
    return None


# --- sweep -----------------------------------------------------------------------

class Sweep:
    def __init__(self, label="sweep", nvml=None, runner=None, resets=None, kind="tune", distrust_original=False):
        if nvml is None:
            require_admin("tuning")
            from .nvml import Nvml
            nvml = Nvml()
        self.n = nvml
        self.runner = runner or bench.run_gated
        self.resets = resets or driver_resets_since
        self.lower_failed = None
        st = self.n.status()
        self.original = {"core": st["core_offset"].get("offset", 0), "mem": st["mem_offset_nvml"].get("offset", 0),
                         "power_w": st["power"]["limit_w"]}
        self.identity = st["identity"]
        stamp, n = time.strftime("%Y%m%d-%H%M%S"), 1
        self.path = sub("results") / f"{kind}-{stamp}.json"
        while self.path.exists():  # two runs inside one second must not share a file
            n += 1
            self.path = sub("results") / f"{kind}-{stamp}-{n}.json"
        self.steps_dir = sub("results") / "steps" / self.path.stem.split("-", 1)[1]
        self.original["lock_max"] = None if distrust_original else _cap_in_force(self.original)
        self.data = {"label": label, "identity": self.identity, "original": dict(self.original), "steps": [],
                     "started": time.strftime("%Y-%m-%d %H:%M:%S")}
        if distrust_original:
            # The previous sweep did not finish, so the offsets found on the card may be the values it
            # was testing. Putting those back at idle is the exact failure that crashed the reference PC.
            self.data["original_not_restored"] = "the previous sweep did not finish; the card is left at stock clocks"
            self.original.update(core=0, mem=0)
        self.save()
        self.journal(None)
        try:
            self.idle_state()
        except ForgeError:
            self.close()  # keeps the journal with the reason, for doctor and the logon guard
            raise

    def save(self):
        write_json(self.path, self.data)

    def journal(self, pending, note=None):
        me = os.getpid()
        write_json(journal_path(), {"file": str(self.path), "label": self.data["label"], "identity": self.identity,
                                    "pid": me, "pstart": _proc_start(me), "epoch": time.time(),
                                    "t": time.strftime("%Y-%m-%dT%H:%M:%S"), "pending": pending, "note": note})

    def idle_state(self):
        """Stock clocks whenever nothing loads the GPU (rule 1). Each value is lowered on its own, so one
        refused write cannot leave the others raised."""
        errs = []
        for kw in ({"mem_nvml": 0}, {"core": 0}, {"unlock": True}):
            try:
                self.n.apply(**kw)
            except Exception as e:
                errs.append(f"{next(iter(kw))}: {e}")
        if errs:
            self.lower_failed = "; ".join(errs)
            self.data["lower_error"] = errs
            try:
                self.save()
            except OSError:
                pass
            raise ForgeError(f"could not put the card back to stock clocks ({self.lower_failed})",
                             "reboot (offsets do not survive it), or run 'gpuforge oc reset --elevate'")
        self.lower_failed = None

    def wait_idle(self, minutes=None):
        """Another GPU load (a game started mid-sweep) makes every reading meaningless and risks
        crashing that app at an unstable step. Wait for idle (1 min per step, --wait-idle before the
        first step), else stop."""
        rounds = max(1, int((minutes if minutes is not None else 1) * 60 / 5))
        u = None
        for _ in range(rounds):
            u = self.n.idle_utilization(2.0)
            if u is None or u <= BUSY_PCT:
                self.data.pop("contended", None)
                return u
            log("tune.busy", util=u)
            self.data["contended"] = f"GPU {u}% busy with the sweep paused"
            self.save()
            time.sleep(3)
        raise ForgeError(f"another program keeps the GPU busy ({u}% with the sweep paused)",
                         "close games, ComfyUI, video encoders and GPU-heavy apps, then run 'gpuforge tune' again", 3)

    def step(self, phase, core, mem, lock_max, only, seconds, errsec, loops=1):
        idle = self.wait_idle()
        self.journal({"phase": phase, "core": core, "mem_nvml": mem, "lock_max": lock_max})
        t0 = time.time()
        out = self.steps_dir / f"{len(self.data['steps']):02d}-{phase}-c{core}-m{mem}-l{lock_max or 0}.json"
        args = ["--only", only, "--seconds", str(seconds), "--errsec", str(errsec), "--precheck", "2",
                "--abort-on-error", "--loops", str(loops)]
        timed = sum(1 for t in only.split(",") if t and t != "errors")
        res, inconclusive = {}, None
        try:
            res = self.runner(args, label=f"{phase} core{core:+d} mem{mem:+d} cap{lock_max or 0}", out=out,
                              raise_fn=lambda: self.n.apply(core=core, mem_nvml=mem, lock_max=lock_max, unlock=not lock_max),
                              lower_fn=self.idle_state, timeout=loops * (timed * seconds + errsec) + 300)
            inconclusive = inconclusive_reason(res)
        except Exception as e:  # the step could not be run at all: that says nothing about the card
            inconclusive = f"{type(e).__name__}: {e}"[:200]
        finally:
            self.idle_state()  # the runner already lowered; never leave a step without stock clocks
        # A recovered driver reset (TDR) does not always surface as a CUDA error in the worker: on the
        # reference card an nvlddmkm 13/153 pair hit mid-step and the step only showed a throughput
        # dip. The System log is the authority. It is read AFTER the offsets are back at stock.
        log_error = None
        try:
            resets = self.resets(t0 - 1)
        except Exception as e:  # without the log a clean-looking step is not a proven pass
            resets, log_error = [], f"driver event log unreadable ({type(e).__name__})"
        # Evidence from the worker (a wrong result, a CUDA error) stands whatever else went wrong:
        # an unreadable log can take away a pass, never a failure.
        unstable = bool(resets) or (not inconclusive and bench.unstable(res))
        inconclusive = None if unstable else (inconclusive or log_error)
        rec = {"phase": phase, "core": core, "mem_nvml": mem, "lock_max": lock_max,
               "t0": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t0)), "t1": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "unstable": unstable, "inconclusive": None if unstable else inconclusive,
               "driver_events": resets, "idle_util_before": idle,
               **{k: res.get(k) for k in ("fp16", "bf16", "membw", "membw_spread", "precheck", "errors", "worker",
                                          "hold_tel", "fp16_tel", "membw_tel", "errors_tel")}}
        self.data["steps"].append(rec)
        self.save()
        self.journal(None)
        log("tune.step", **{k: rec[k] for k in ("phase", "core", "mem_nvml", "lock_max", "unstable", "inconclusive")})
        return rec

    def restore(self):
        if self.lower_failed:  # the card would not even go to stock: do not push non-stock values at it
            self.data["restore_error"] = f"not attempted: {self.lower_failed}"
        else:
            try:
                cap = self.original.get("lock_max")
                self.n.apply(core=self.original["core"], mem_nvml=self.original["mem"],
                             power_w=self.original["power_w"], lock_max=cap, unlock=not cap)
                self.data["restored"] = True
            except Exception as e:
                self.data["restore_error"] = str(e)
        try:
            self.save()
        except OSError:
            pass

    def close(self):
        """Remove the journal, unless the card could not be brought back: then it stays, so doctor shows
        it and the logon task applies nothing."""
        if self.lower_failed or self.data.get("restore_error"):
            try:
                d = load_json(journal_path())
                d["note"] = f"the clocks could not be put back: {self.lower_failed or self.data.get('restore_error')}"
                write_json(journal_path(), d)
            except (OSError, ValueError):
                pass
            return
        journal_path().unlink(missing_ok=True)


def _need_torch(deps):
    if not (deps or {}).get("runner") and not bench.find_torch_python():
        raise ForgeError("no Python with CUDA torch found", bench.NO_TORCH_FIX, 3)


def _stopped(r):
    return r["unstable"] or r["inconclusive"]


def run(phases=("mem", "core", "uv"), label="sweep", power_w=None, core_steps=None, wait_idle_min=1,
        mem_max=None, core_max=None, quick=False, budget_min=None, deps=None):
    _need_torch(deps)
    crash = absorb_crash()
    s = Sweep(label, distrust_original=bool(crash), **(deps or {}))
    rec, warnings, skipped = {}, [], []
    times = TIMES_QUICK if quick else TIMES
    deadline = None if budget_min is None else time.monotonic() + budget_min * 60

    def out_of_time(what):
        """True once the time budget is used up; the step that would have run is listed as skipped."""
        if deadline is not None and time.monotonic() >= deadline:
            skipped.append(what)
            return True
        return False
    try:
        s.data["idle_before_start"] = s.wait_idle(wait_idle_min)
        if crash:
            s.data["previous_sweep"] = crash
        if quick:
            s.data["quick"] = True
        if budget_min is not None:
            s.data["budget_min"] = budget_min
        known = known_limits(s.identity)
        if power_w is None:
            power_w = s.n.power()["max_w"]
        if power_w:  # None on a card without an adjustable power limit
            s.n.set_power(power_w)
        s.data["power_w"] = power_w

        # ceilings: default, and below anything that already failed on this card
        mem_ceiling = mem_max if mem_max is not None else MEM_MAX_DEFAULT
        if known["mem_fail_nvml"] is not None:
            safe = max(0, known["mem_fail_nvml"] - 2 * P2_MARGIN_NVML)
            if mem_max is None:
                mem_ceiling = min(mem_ceiling, safe)
            elif mem_max > safe:
                warnings.append(f"--mem-max {mem_max} is within 1000 of a step that failed before (+{known['mem_fail_nvml']})")
        core_ceiling = core_max if core_max is not None else CORE_MAX_DEFAULT
        if known["core_fail"] is not None:
            if core_max is None and not core_steps:
                core_ceiling = min(core_ceiling, max(0, known["core_fail"] - CORE_MARGIN))
            elif max([core_max or 0] + list(core_steps or [])) >= known["core_fail"]:
                warnings.append(f"the core ramp reaches +{known['core_fail']}, which failed before")
        s.data["ceilings"] = {"mem_nvml": mem_ceiling, "core": core_ceiling, "known": known}
        s.save()

        # 1) memory: error-checked ramp at stock core
        best_mem = 0
        if "mem" in phases:
            todo = mem_steps(mem_ceiling)
            if quick:
                skipped += [f"mem +{m} (quick)" for m in todo if m not in thin(todo)]
                todo = thin(todo)
            for m in todo:
                if out_of_time(f"mem +{m} (time budget)"):
                    continue
                if _stopped(s.step("mem", 0, m, None, "membw,errors", *times["mem"])):
                    break
            rec["mem"] = recommend_mem(s.data["steps"], known["mem_fail_nvml"])
            best_mem = rec["mem"]["recommended_nvml"]
            s.data["recommendation"] = rec
            s.save()

        # 2) core: error-checked ramp at the memory pick
        best_core = None
        if "core" in phases:
            todo = [x for x in (core_steps or CORE_STEPS) if x <= core_ceiling]
            if quick and not core_steps:   # steps the caller named are run as named
                skipped += [f"core +{c} (quick)" for c in todo if c not in thin(todo)]
                todo = thin(todo)
            for c in todo:
                if out_of_time(f"core +{c} (time budget)"):
                    continue
                if _stopped(s.step("core", c, best_mem, None, "fp16,errors", *times["core"])):
                    break
            rec["core"] = recommend_core(s.data["steps"], known["core_fail"])
            best_core = rec["core"]["recommended"]
            s.data["recommendation"] = rec
            s.save()

        # 3) undervolt by clock cap at the picks: fixed points, no ramp toward failure
        if "uv" in phases:
            if best_core is None or "mem" not in phases:
                from . import presets
                prior, _ = presets.latest_recommendations(s.identity)
                if best_core is None:
                    best_core = (prior.get("core") or {}).get("recommended", 0)
                if "mem" not in phases:
                    best_mem = (prior.get("mem") or {}).get("recommended_nvml", 0)
            if not out_of_time("uv (time budget)"):
                ref = s.step("uv", best_core, best_mem, None, "fp16,bf16,errors", *times["uv"])
                rows = []
                if not _stopped(ref):
                    for cap in uv_caps(ref):
                        if out_of_time(f"uv cap {cap} (time budget)"):
                            continue
                        r = s.step("uv", best_core, best_mem, cap, "fp16,bf16,errors", *times["uv"])
                        if _stopped(r):   # rule 8: the offsets failed at this cap, do not load them again
                            break
                        p = (r.get("fp16_tel") or {}).get("power_avg_w")
                        ok = p and isinstance(r["fp16"], (int, float))
                        rows.append({"cap": cap, "fp16": r["fp16"], "power_w": p,
                                     "tflops_per_w": round(r["fp16"] / p, 4) if ok else None})
                rec["uv"] = recommend_uv(ref, rows)
        s.data["recommendation"] = rec
        s.data["skipped"] = skipped
        s.data["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    finally:
        if quick:
            warnings.append("quick sweep: every other ramp step with short checks. Its failures are recorded like any other; "
                            "its picks are not preset evidence, so run 'gpuforge tune' in full before 'gpuforge preset from-tune'")
        if any("time budget" in x for x in skipped):
            warnings.append(f"the time budget of {budget_min:g} min ended the sweep early; not run: "
                            + ", ".join(x.replace(" (time budget)", "") for x in skipped if "time budget" in x))
        for x in s.data["steps"]:
            if x.get("inconclusive"):
                warnings.append(f"{x['phase']} step core +{x['core']} / memory +{x['mem_nvml']} was inconclusive "
                                f"({x['inconclusive']}); it is neither a pass nor a recorded failure")
        s.restore()
        s.close()
    return {"file": str(s.path), "recommendation": rec, "ceilings": s.data.get("ceilings"), "quick": quick, "skipped": skipped,
            "steps_run": len(s.data["steps"]), "restored": s.data.get("restored", False),
            "restore_error": s.data.get("restore_error"), "warnings": warnings, "previous_sweep": crash}


def soak(preset: dict, minutes=3.0, deps=None):
    """Fixed-point validation of one preset: no ramp. Memory runs 500 NVML above the preset so the
    compute (P2) clock equals the clock a game (P0) will use; the values are live only under load."""
    _need_torch(deps)
    crash = absorb_crash()
    s = Sweep(f"soak {preset['id']}", kind="soak", distrust_original=bool(crash), **(deps or {}))
    core, mem = int(preset.get("core_offset") or 0), int(preset.get("mem_offset_nvml") or 0)
    cap = preset.get("lock_max_mhz")
    result, warnings = {"preset": preset["id"], "passed": False}, []
    try:
        if crash:
            s.data["previous_sweep"] = crash
        known = known_limits(s.identity)
        test_mem = mem + P2_MARGIN_NVML if mem else 0
        if known["mem_fail_nvml"] is not None:  # never soak closer than 1000 to a recorded failure
            test_mem = min(test_mem, max(mem, known["mem_fail_nvml"] - 2 * P2_MARGIN_NVML))
            if mem + 2 * P2_MARGIN_NVML > known["mem_fail_nvml"]:
                warnings.append(f"memory +{mem} is within 1000 of a value that failed before (+{known['mem_fail_nvml']})")
        if known["core_fail"] is not None and core + CORE_MARGIN > known["core_fail"]:
            warnings.append(f"core +{core} is at or within 30 MHz of a value that failed before (+{known['core_fail']})")
        loops = max(1, round(minutes))
        s.wait_idle(1)
        if preset.get("power_w") and s.n.power().get("max_w"):
            s.n.set_power(preset["power_w"])
        r = s.step("soak", core, test_mem, cap, "fp16,bf16,errors", 15, 30, loops=loops)
        result = {"preset": preset["id"], "core": core, "mem_nvml_tested": test_mem, "mem_nvml_preset": mem,
                  "lock_max": cap, "minutes": loops, "passed": not _stopped(r), "inconclusive": r["inconclusive"],
                  "errors": r.get("errors"), "fp16": r.get("fp16"),
                  "power_avg_w": (r.get("fp16_tel") or {}).get("power_avg_w"),
                  "temp_max_c": (r.get("errors_tel") or {}).get("temp_max_c"), "driver_events": r.get("driver_events")}
        s.data["soak"] = result
        s.data["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    finally:
        s.restore()
        s.close()
    return {"file": str(s.path), **result, "warnings": warnings, "restore_error": s.data.get("restore_error"),
            "previous_sweep": crash}
