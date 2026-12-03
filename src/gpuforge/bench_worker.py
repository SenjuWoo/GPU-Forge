"""GPU throughput + stability probe for tuning (needs torch with CUDA).

Measures, per run:
  gemm_*    dense matmul TFLOPS (FP16/BF16 with FP32 accumulate, TF32, FP32)
  membw     device-to-device copy bandwidth in GB/s. Information only: on the reference
            GDDR6X card it kept rising into total corruption, so it is not a stop signal
  errors    a fixed matmul repeated N times must be bit-identical to its first result;
            a memory pattern written and read back must match. Any mismatch = unstable.
  telemetry average/max power (W), graphics clock, memory clock, temperature via NVML.

Usage: python bench.py [--quick] [--seconds S] [--json out.json] [--label txt]

With --gate PREFIX the worker cooperates with a parent that changes clock offsets
(gpuforge.bench.run_gated): it holds a light load, writes PREFIX.ready, waits for PREFIX.go,
tests, writes the result and PREFIX.done, and keeps the load up until PREFIX.release.
With --parent PID it is also the dead-man's switch: if that process disappears, or never
releases it, the worker itself writes stock clock offsets through NVML before it stops.
"""
import argparse
import ctypes as C
import json
import os
import statistics
import sys
import threading
import time

import torch


class _Temperature(C.Structure):  # nvmlTemperature_v1_t (same layout as gpuforge.nvml)
    _fields_ = [("version", C.c_uint), ("sensorType", C.c_int), ("temperature", C.c_int)]


class Telemetry(threading.Thread):
    """Samples NVML every 100 ms while a test runs."""

    def __init__(self):
        super().__init__(daemon=True)
        self.lib = C.WinDLL("nvml.dll") if sys.platform == "win32" else C.CDLL("libnvidia-ml.so.1")
        self.lib.nvmlInit_v2()
        self.dev = C.c_void_p()
        self.lib.nvmlDeviceGetHandleByIndex_v2(0, C.byref(self.dev))
        self.samples = []
        self.running = True
        self.mark = None

    def _u(self, fn, *extra):
        v = C.c_uint()
        try:
            rc = getattr(self.lib, fn)(self.dev, *extra, C.byref(v))
        except AttributeError:
            return None
        return v.value if rc == 0 else None

    def _temp(self):
        """nvmlDeviceGetTemperatureV first; the deprecated call only where the driver lacks it."""
        try:
            t = _Temperature(version=C.sizeof(_Temperature) | (1 << 24), sensorType=0)
            if self.lib.nvmlDeviceGetTemperatureV(self.dev, C.byref(t)) == 0:
                return t.temperature
        except AttributeError:
            pass
        return self._u("nvmlDeviceGetTemperature", 0)

    def run(self):
        while self.running:
            if self.mark is not None:
                self.samples.append((self.mark,
                                     self._u("nvmlDeviceGetPowerUsage"),
                                     self._u("nvmlDeviceGetClockInfo", 0),
                                     self._u("nvmlDeviceGetClockInfo", 2),
                                     self._temp()))
            time.sleep(0.1)

    def summary(self, mark):
        s = [x for x in self.samples if x[0] == mark and x[1] is not None]
        if not s:
            return {}
        p = [x[1] / 1000 for x in s]
        col = lambda i: [x[i] for x in s if x[i] is not None]   # one failed reading must not lose the rest
        return {"power_avg_w": round(statistics.mean(p), 1), "power_max_w": round(max(p), 1),
                "gr_mhz_avg": round(statistics.mean(col(2))) if col(2) else None,
                "mem_mhz": round(statistics.median(col(3))) if col(3) else None,
                "temp_max_c": max(col(4)) if col(4) else None}


def timed(fn, seconds):
    """Iterations per second: median of ~0.5 s wall-clock sub-windows over ~seconds. One long window
    is not robust on a desktop: another GPU client taking time slices dragged a whole 8 s reading
    down by 15 % in a clock-cap sweep, enough to reorder the caps."""
    for _ in range(3):
        fn()
    torch.cuda.synchronize()
    rates, t_end = [], time.perf_counter() + seconds
    while time.perf_counter() < t_end or len(rates) < 3:
        n, t0 = 0, time.perf_counter()
        while True:
            fn()
            n += 1
            if n % 4 == 0:
                torch.cuda.synchronize()
                dt = time.perf_counter() - t0
                if dt >= 0.5:
                    break
        rates.append(n / dt)
    return statistics.median(rates)


def gemm(dtype, size, seconds, tf32=False):
    torch.backends.cuda.matmul.allow_tf32 = tf32
    # Keep FP32 accumulation for half types (this is the path the unlock doubles).
    torch.backends.cuda.matmul.allow_fp16_reduced_precision_reduction = False
    torch.backends.cuda.matmul.allow_bf16_reduced_precision_reduction = False
    a = torch.randn(size, size, device="cuda", dtype=dtype)
    b = torch.randn(size, size, device="cuda", dtype=dtype)
    c = torch.empty(size, size, device="cuda", dtype=dtype)
    rate = timed(lambda: torch.matmul(a, b, out=c), seconds)
    return round(2 * size ** 3 * rate / 1e12, 2)


MEMBW_SPREAD = {}


def membw(seconds, gib=1):
    """Median of ~0.25 s wall-clock sub-windows. CUDA-event timing was tried and rejected: under
    WDDM other GPU clients (overlays, browsers, Discord) time-slice the GPU and single event
    windows swallow those gaps, giving 14-470 GB/s for one setting. Wall-clock sub-windows long
    enough to cover many copies, with the median across them, stay stable."""
    n = gib * (1 << 30) // 4
    src = torch.empty(n, device="cuda", dtype=torch.float32).uniform_()
    dst = torch.empty_like(src)
    for _ in range(5):
        dst.copy_(src)
    torch.cuda.synchronize()
    rates, t_end = [], time.perf_counter() + seconds
    while time.perf_counter() < t_end or len(rates) < 10:
        t0, k = time.perf_counter(), 0
        while True:
            for _ in range(4):
                dst.copy_(src)
            k += 4
            torch.cuda.synchronize()
            dt = time.perf_counter() - t0
            if dt >= 0.25:
                break
        rates.append(k * 2 * n * 4 / dt / 1e9)  # read + write
    rates.sort()
    MEMBW_SPREAD.update({"windows": len(rates), "p10": round(rates[len(rates) // 10], 1),
                         "p90": round(rates[len(rates) * 9 // 10], 1)})
    return round(statistics.median(rates), 1)


class _ClockOffset(C.Structure):  # nvmlClockOffset_v1 (the worker runs isolated, so it cannot import gpuforge.nvml)
    _fields_ = [("version", C.c_uint), ("type", C.c_int), ("pstate", C.c_int),
                ("clockOffsetMHz", C.c_int), ("minClockOffsetMHz", C.c_int), ("maxClockOffsetMHz", C.c_int)]


def emergency_stock(tel):
    """Memory and core offsets to 0 and clock caps off, each on its own. Used only when the parent that
    should have lowered them is gone; needs the same rights the parent had."""
    done = {}
    for name, clock in (("mem", 2), ("core", 0)):
        o = _ClockOffset(version=C.sizeof(_ClockOffset) | (1 << 24), type=clock, pstate=0, clockOffsetMHz=0)
        try:
            done[name] = tel.lib.nvmlDeviceSetClockOffsets(tel.dev, C.byref(o))
        except Exception as e:
            done[name] = str(e)
    try:
        done["unlock"] = tel.lib.nvmlDeviceResetGpuLockedClocks(tel.dev)
    except Exception as e:
        done["unlock"] = str(e)
    return done


def parent_probe(pid):
    """(gone, how): gone() turns True once the parent process has ended; how names the method used."""
    if sys.platform != "win32":
        return (lambda: os.getppid() != pid), "ppid"
    k = C.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = C.c_void_p
    h = k.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE: a handle cannot be fooled by a reused pid
    if h:
        return (lambda: k.WaitForSingleObject(C.c_void_p(h), 0) == 0), "handle"

    def gone():  # no wait handle: ask whether the pid still exists, so the switch never switches itself off
        h2 = k.OpenProcess(0x1000, False, pid)
        if h2:
            code = C.c_ulong()
            alive = bool(k.GetExitCodeProcess(C.c_void_p(h2), C.byref(code))) and code.value == 259
            k.CloseHandle(C.c_void_p(h2))
            return not alive
        return C.get_last_error() != 5  # access denied: it exists; anything else: it is gone
    return gone, "poll"


def watch_parent(gone, pid, tel, note):
    """Thread: when the parent process ends without releasing the worker, restore stock clocks and exit."""
    while True:
        if gone():
            r = emergency_stock(tel)
            try:
                with open(note, "w", encoding="utf-8") as f:
                    f.write(json.dumps({"parent_gone": pid, "stock_writes": r, "t": time.strftime("%Y-%m-%dT%H:%M:%S")}))
            except OSError:
                pass
            os._exit(5)
        time.sleep(0.25)


class Hold:
    """A light copy load that keeps the CUDA context busy while the parent changes offsets, so the
    tuned memory clock is never applied to an idle (P0, 250 MHz higher) card."""

    def __init__(self):
        n = (256 << 20) // 4
        self.src = torch.empty(n, device="cuda", dtype=torch.float32).uniform_()
        self.dst = torch.empty_like(self.src)

    def until(self, paths, timeout):
        """Keep the load up until one of the flag files exists; returns that path, or None on timeout."""
        end = time.perf_counter() + timeout
        while time.perf_counter() < end:
            for p in paths:
                if os.path.exists(p):
                    return p
            for _ in range(8):
                self.dst.copy_(self.src)
            torch.cuda.synchronize()
        return None


def error_check(seconds, size=4096, abort=False):
    """Bit-exact repeat of a deterministic matmul plus a memory pattern check.
    abort=True returns at the first mismatch (a sweep step must not keep running on a corrupting card)."""
    torch.backends.cuda.matmul.allow_tf32 = False
    g = torch.Generator(device="cuda").manual_seed(1234)
    a = torch.randn(size, size, device="cuda", dtype=torch.float16, generator=g)
    b = torch.randn(size, size, device="cuda", dtype=torch.float16, generator=g)
    ref = torch.matmul(a, b)
    mism, runs = 0, 0
    # memory pattern: up to ~4 GiB of int32 counters (two buffers), sized to the free VRAM so a small
    # or busy card is tested rather than failed with out-of-memory; rewritten with a rolling xor
    free = torch.cuda.mem_get_info()[0]
    m = max(1 << 20, min(4 << 30, int(free * 0.35))) // 4
    base = torch.arange(m, device="cuda", dtype=torch.int32)
    buf = torch.empty_like(base)
    mem_bad, mem_runs = 0, 0
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < seconds:
        for _ in range(20):
            if not torch.equal(torch.matmul(a, b), ref):
                mism += 1
            runs += 1
            if abort and mism:
                break
        if abort and mism:
            break
        key = (mem_runs * 0x9E3779B1) & 0x7FFFFFFF
        torch.bitwise_xor(base, key, out=buf)
        torch.bitwise_xor(buf, key, out=buf)
        if not torch.equal(buf, base):
            mem_bad += 1
        mem_runs += 1
        if abort and (mism or mem_bad):
            break
    torch.cuda.synchronize()
    res = {"gemm_mismatch": mism, "gemm_runs": runs, "mem_mismatch": mem_bad, "mem_runs": mem_runs}
    if abort and (mism or mem_bad):
        res["aborted"] = True
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="short tests (sweep steps)")
    ap.add_argument("--seconds", type=float, default=None)
    ap.add_argument("--errsec", type=float, default=None)
    ap.add_argument("--only", default="", help="comma list: fp16,bf16,tf32,fp32,membw,errors")
    ap.add_argument("--json")
    ap.add_argument("--label", default="")
    ap.add_argument("--gate", help="flag-file prefix for the offset handshake with the parent")
    ap.add_argument("--parent", type=int, help="parent pid: if it disappears the worker restores stock clocks itself")
    ap.add_argument("--precheck", type=float, default=0, help="seconds of error check before the tests; stops at the first mismatch")
    ap.add_argument("--abort-on-error", action="store_true", help="the error test stops at the first mismatch")
    ap.add_argument("--loops", type=int, default=1, help="repeat the test list (soak)")
    a = ap.parse_args()
    sec = a.seconds or (4 if a.quick else 10)
    errsec = a.errsec or (15 if a.quick else 60)
    only = set(filter(None, a.only.split(",")))
    want = lambda k: not only or k in only

    tel = Telemetry()
    tel.start()
    res = {"label": a.label, "torch": torch.__version__, "cuda": torch.version.cuda,
           "gpu": torch.cuda.get_device_name(0), "t": time.strftime("%Y-%m-%d %H:%M:%S")}

    def save():
        text = json.dumps(res, indent=1)
        if a.json:
            with open(a.json, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
        return text

    def bad(v):
        return isinstance(v, dict) and bool(v.get("error") or v.get("gemm_mismatch") or v.get("mem_mismatch"))

    hold = None
    try:
        if a.gate:
            hold = Hold()
            if a.parent:
                gone, res["watchdog"] = parent_probe(a.parent)
                threading.Thread(target=watch_parent, args=(gone, a.parent, tel, a.gate + ".parent-gone.json"), daemon=True).start()
            open(a.gate + ".ready", "w").close()
            got = hold.until([a.gate + ".go", a.gate + ".release"], 120)
            if got != a.gate + ".go":
                if got is None and a.parent:  # the parent went silent, possibly after raising the offsets
                    res["stock_writes"] = emergency_stock(tel)
                res["worker"] = {"error": "no go signal from the parent", "infra": True}
                save()
                return 4
            tel.mark = "hold"          # offsets are live now: let the memory retrain under load
            hold.until([], 1.5)
            tel.mark = None
            res["hold_tel"] = tel.summary("hold")
        if a.precheck:
            res["precheck"] = error_check(a.precheck, abort=True)
        tests = [("fp16", lambda: gemm(torch.float16, 8192, sec)),
                 ("bf16", lambda: gemm(torch.bfloat16, 8192, sec)),
                 ("tf32", lambda: gemm(torch.float32, 8192, sec, tf32=True)),
                 ("fp32", lambda: gemm(torch.float32, 8192, sec)),
                 ("membw", lambda: membw(sec)),
                 ("errors", lambda: error_check(errsec, abort=a.abort_on_error))]
        stop = bad(res.get("precheck"))
        for loop in range(max(1, a.loops)):
            if stop:
                break
            for name, fn in tests:
                if not want(name):
                    continue
                tel.mark = name
                r = fn()
                tel.mark = None
                if name == "errors" and isinstance(res.get("errors"), dict):  # later loops add up
                    r = {k: (res["errors"].get(k, 0) + v if type(v) is int else v) for k, v in r.items()}
                res[name] = r
                res[name + "_tel"] = tel.summary(name)
                if name == "membw":
                    res["membw_spread"] = dict(MEMBW_SPREAD)
                if a.loops > 1 and name != "errors":
                    res.setdefault(name + "_loops", []).append(r)
                print(name, res[name], res[name + "_tel"], flush=True)
                if bad(r):
                    stop = True
                    break
            res["loops_done"] = loop + 1
    except RuntimeError as e:  # CUDA error after a driver reset (TDR) lands here
        tel.mark = None
        res["worker"] = {"error": str(e)[:300]}
    tel.running = False
    print(save())
    if a.gate:
        open(a.gate + ".done", "w").close()
        released = None
        try:  # keep the load up until the parent has lowered the offsets
            released = (hold or Hold()).until([a.gate + ".release"], 20)
        except RuntimeError:
            pass
        if not released and a.parent:  # the parent never released: do not walk away from raised clocks
            res["stock_writes"] = emergency_stock(tel)
            save()
    return 3 if any(bad(v) for v in res.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
