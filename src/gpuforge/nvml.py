"""NVML through ctypes: identity, telemetry, clock offsets, power limit, clock locks.

Reads work as a normal user. Writes need administrator rights on Windows (NVML 4).
Offsets here are the driver offsets FireStorm and Afterburner write. Memory offset
units: NVML = 2 x FireStorm (see facts: mem-offset-units).
"""
from __future__ import annotations

import ctypes as C
import sys

from .util import ForgeError

CLOCK_GRAPHICS = 0
CLOCK_MEM = 2
PSTATE_0 = 0
NO_PERMISSION = 4


class _ClockOffset(C.Structure):  # nvmlClockOffset_v1
    _fields_ = [("version", C.c_uint), ("type", C.c_int), ("pstate", C.c_int),
                ("clockOffsetMHz", C.c_int), ("minClockOffsetMHz", C.c_int), ("maxClockOffsetMHz", C.c_int)]


_CLOCK_OFFSET_V1 = C.sizeof(_ClockOffset) | (1 << 24)


# nvml.h, nvmlClocksEventReason*: what holds the clocks at this moment
CLOCK_REASONS = {0x1: "idle", 0x2: "app_clocks", 0x4: "sw_power_cap", 0x8: "hw_slowdown", 0x10: "sync_boost",
                 0x20: "sw_thermal", 0x40: "hw_thermal", 0x80: "hw_power_brake", 0x100: "display_clocks",
                 0x200: "board_limit", 0x400: "reliability"}


def clock_reasons(mask):
    """Names for an NVML clock event mask; a bit newer than this table stays visible as hex."""
    return [CLOCK_REASONS.get(1 << i, hex(1 << i)) for i in range(64) if mask >> i & 1]


class _Memory(C.Structure):  # nvmlMemory_t
    _fields_ = [("total", C.c_ulonglong), ("free", C.c_ulonglong), ("used", C.c_ulonglong)]


class _Temperature(C.Structure):  # nvmlTemperature_v1_t
    _fields_ = [("version", C.c_uint), ("sensorType", C.c_int), ("temperature", C.c_int)]


_TEMPERATURE_V1 = C.sizeof(_Temperature) | (1 << 24)


def read_temperature(lib, dev):
    """GPU temperature in C, or None. nvmlDeviceGetTemperature is on NVML's deprecated list, so the
    current call is tried first and the old one only where the driver does not have it yet."""
    try:
        t = _Temperature(version=_TEMPERATURE_V1, sensorType=0)
        if lib.nvmlDeviceGetTemperatureV(dev, C.byref(t)) == 0:
            return t.temperature
    except AttributeError:
        pass
    try:
        v = C.c_uint()
        return v.value if lib.nvmlDeviceGetTemperature(dev, 0, C.byref(v)) == 0 else None
    except AttributeError:
        return None


class Nvml:
    def __init__(self, index=0):
        try:
            self.lib = C.WinDLL("nvml.dll") if sys.platform == "win32" else C.CDLL("libnvidia-ml.so.1")
        except OSError as e:
            raise ForgeError(f"NVML not found ({e})", "install the NVIDIA display driver", 3)
        self._chk(self.lib.nvmlInit_v2(), "nvmlInit")
        self.dev = C.c_void_p()
        self._chk(self.lib.nvmlDeviceGetHandleByIndex_v2(index, C.byref(self.dev)), "device handle")

    # --- low level -----------------------------------------------------------
    def errstr(self, rc):
        f = self.lib.nvmlErrorString
        f.restype = C.c_char_p
        return f(rc).decode()

    def _chk(self, rc, what):
        if rc:
            raise ForgeError(f"NVML {what} failed: {rc} {self.errstr(rc)}", "update the NVIDIA driver", 3)

    def _write(self, rc, what):
        if rc == NO_PERMISSION:
            raise ForgeError(f"NVML {what}: insufficient permissions",
                             "run this gpuforge command from an elevated (administrator) terminal", 3)
        if rc:
            raise ForgeError(f"NVML {what} failed: {rc} {self.errstr(rc)}")

    def _uint(self, fn, *extra):
        v = C.c_uint()
        try:
            rc = getattr(self.lib, fn)(self.dev, *extra, C.byref(v))
        except AttributeError:  # a call this driver does not export is a missing reading, not a crash
            return None
        return v.value if rc == 0 else None

    def _str(self, fn, n=96):
        b = C.create_string_buffer(n)
        return b.value.decode() if getattr(self.lib, fn)(self.dev, b, n) == 0 else None

    # --- identity --------------------------------------------------------------
    def identity(self):
        class PciInfo(C.Structure):  # nvmlPciInfo_t (v3 layout)
            _fields_ = [("busIdLegacy", C.c_char * 16), ("domain", C.c_uint), ("bus", C.c_uint), ("device", C.c_uint),
                        ("pciDeviceId", C.c_uint), ("pciSubSystemId", C.c_uint), ("busId", C.c_char * 32)]
        p = PciInfo()
        pci = {}
        if self.lib.nvmlDeviceGetPciInfo_v3(self.dev, C.byref(p)) == 0:
            pci = {"device_id": f"{p.pciDeviceId & 0xffff:04x}:{p.pciDeviceId >> 16:04x}",
                   "vendor": f"{p.pciDeviceId & 0xffff:04x}", "device": f"{p.pciDeviceId >> 16:04x}",
                   "subsystem": f"{p.pciSubSystemId & 0xffff:04x}:{p.pciSubSystemId >> 16:04x}",
                   "bus_id": p.busId.decode()}
        m = self.memory()
        mem = round(m.total / (1 << 20)) if m else None
        drv = C.create_string_buffer(80)
        self.lib.nvmlSystemGetDriverVersion(drv, 80)
        return {"name": self._str("nvmlDeviceGetName"), "vbios": self._str("nvmlDeviceGetVbiosVersion"),
                "driver": drv.value.decode(), "vram_mib": mem, "pci": pci}

    def memory(self):
        m = _Memory()
        return m if self.lib.nvmlDeviceGetMemoryInfo(self.dev, C.byref(m)) == 0 else None

    # --- state -------------------------------------------------------------------
    def offset(self, clock):
        o = _ClockOffset(version=_CLOCK_OFFSET_V1, type=clock, pstate=PSTATE_0)
        rc = self.lib.nvmlDeviceGetClockOffsets(self.dev, C.byref(o))
        if rc:
            return {"error": f"{rc} {self.errstr(rc)}"}
        return {"offset": o.clockOffsetMHz, "min": o.minClockOffsetMHz, "max": o.maxClockOffsetMHz}

    def power(self):
        lo, hi = C.c_uint(), C.c_uint()
        ranged = self.lib.nvmlDeviceGetPowerManagementLimitConstraints(self.dev, C.byref(lo), C.byref(hi)) == 0
        w = lambda v: None if v is None else v / 1000
        return {"limit_w": w(self._uint("nvmlDeviceGetPowerManagementLimit")),
                "default_w": w(self._uint("nvmlDeviceGetPowerManagementDefaultLimit")),
                # None on a card without an adjustable power limit (some laptops): callers skip the write
                "min_w": lo.value / 1000 if ranged else None, "max_w": hi.value / 1000 if ranged else None,
                "draw_w": w(self._uint("nvmlDeviceGetPowerUsage"))}

    def clocks(self):
        return {"graphics_mhz": self._uint("nvmlDeviceGetClockInfo", CLOCK_GRAPHICS),
                "memory_mhz": self._uint("nvmlDeviceGetClockInfo", CLOCK_MEM),
                "max_graphics_mhz": self._uint("nvmlDeviceGetMaxClockInfo", CLOCK_GRAPHICS),
                "max_memory_mhz": self._uint("nvmlDeviceGetMaxClockInfo", CLOCK_MEM),
                "temp_c": read_temperature(self.lib, self.dev)}

    def utilization(self):
        class Util(C.Structure):
            _fields_ = [("gpu", C.c_uint), ("memory", C.c_uint)]
        u = Util()
        return u.gpu if self.lib.nvmlDeviceGetUtilizationRates(self.dev, C.byref(u)) == 0 else None

    def idle_utilization(self, seconds=2.0):
        """Average GPU utilisation over a short window while this process runs nothing on the GPU."""
        import time
        vals, end = [], time.time() + seconds
        while time.time() < end:
            v = self.utilization()
            if v is not None:
                vals.append(v)
            time.sleep(0.1)
        return round(sum(vals) / len(vals), 1) if vals else None

    def limited_by(self):
        """What holds the clocks right now, or None when the driver does not say (the older name of the
        call is tried where the current one is missing)."""
        v = C.c_ulonglong()
        for fn in ("nvmlDeviceGetCurrentClocksEventReasons", "nvmlDeviceGetCurrentClocksThrottleReasons"):
            try:
                rc = getattr(self.lib, fn)(self.dev, C.byref(v))
            except AttributeError:
                continue
            return clock_reasons(v.value) if rc == 0 else None
        return None

    def live(self):
        """One sample of what the card is doing now: only meaningful while the workload in question runs."""
        m = self.memory()
        return {"gpu_percent": self.utilization(), "limited_by": self.limited_by(),
                "vram_used_mib": round(m.used / (1 << 20)) if m else None,
                "vram_free_mib": round(m.free / (1 << 20)) if m else None}

    def status(self):
        core, mem = self.offset(CLOCK_GRAPHICS), self.offset(CLOCK_MEM)
        return {"identity": self.identity(), "core_offset": core, "mem_offset_nvml": mem,
                "mem_offset_firestorm": (mem.get("offset") // 2) if "offset" in mem else None,
                "power": self.power(), "clocks": self.clocks(), "live": self.live()}

    # --- writes (admin) ----------------------------------------------------------
    def set_offset(self, clock, mhz):
        o = _ClockOffset(version=_CLOCK_OFFSET_V1, type=clock, pstate=PSTATE_0, clockOffsetMHz=int(mhz))
        self._write(self.lib.nvmlDeviceSetClockOffsets(self.dev, C.byref(o)), "set clock offset")

    def set_power(self, watts):
        self._write(self.lib.nvmlDeviceSetPowerManagementLimit(self.dev, C.c_uint(int(round(watts * 1000)))), "set power limit")

    def lock_clocks(self, lo, hi):
        self._write(self.lib.nvmlDeviceSetGpuLockedClocks(self.dev, C.c_uint(int(lo)), C.c_uint(int(hi))), "lock clocks")

    def unlock_clocks(self):
        self._write(self.lib.nvmlDeviceResetGpuLockedClocks(self.dev), "reset locked clocks")

    def apply(self, core=None, mem_nvml=None, power_w=None, lock_max=None, unlock=False):
        """Apply a set of values; returns what was written."""
        done = {}
        if power_w is not None:
            self.set_power(power_w)
            done["power_w"] = power_w
        if mem_nvml is not None:
            self.set_offset(CLOCK_MEM, mem_nvml)
            done["mem_offset_nvml"] = mem_nvml
        if core is not None:
            self.set_offset(CLOCK_GRAPHICS, core)
            done["core_offset"] = core
        if lock_max:
            self.lock_clocks(210, lock_max)
            done["lock_max_mhz"] = lock_max
        elif unlock:
            self.unlock_clocks()
            done["clocks_unlocked"] = True
        return done
