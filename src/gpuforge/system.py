"""Windows system facts the unlock and tuning depend on (all read-only).

Registry values and display devices are read in-process (winreg, user32): starting PowerShell for
each of them made 'doctor' take seconds. Only BitLocker still needs PowerShell.
"""
from __future__ import annotations

from .util import is_admin, is_windows, powershell


def _reg(path, name):
    """A DWORD under HKLM, or None when the key or value cannot be read."""
    if not is_windows():
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
            v, _ = winreg.QueryValueEx(k, name)
        return int(v)
    except (OSError, TypeError, ValueError):
        return None


def secure_boot():
    """True on, False off, None unknown (legacy BIOS boot has no such key)."""
    v = _reg(r"SYSTEM\CurrentControlSet\Control\SecureBoot\State", "UEFISecureBootEnabled")
    return None if v is None else bool(v)


def fast_startup():
    v = _reg(r"SYSTEM\CurrentControlSet\Control\Session Manager\Power", "HiberbootEnabled")
    return None if v is None else bool(v)


# Shell property System.Volume.BitLockerProtection. Microsoft does not document the values; 1 (on) and
# 2 (off) are the settled ones, so everything else that is not "nothing reported" counts as not off.
_BITLOCKER = {"1": "On", "2": "Off", "0": "Not reported (unencrypted or unsupported)", "": "no answer from the probe"}


def bitlocker_c():
    """{'protection', 'state', 'source'}; state is 'on', 'off' or 'unknown' (encrypting, decrypting,
    suspended, locked, or a value this code does not know: none of them is a plain 'off').
    Readable without elevation; an elevated Get-BitLockerVolume is used when available."""
    if is_admin():
        st = powershell("(Get-BitLockerVolume -MountPoint C: -ErrorAction SilentlyContinue).ProtectionStatus")
        if st:
            return {"protection": st, "state": {"On": "on", "Off": "off"}.get(st, "unknown"), "source": "Get-BitLockerVolume"}
    v = powershell("$s=New-Object -ComObject Shell.Application; $s.NameSpace('C:').Self.ExtendedProperty('System.Volume.BitLockerProtection')").strip()
    state = "on" if v == "1" else "off" if v in ("2", "0") else "unknown"   # "" = the probe failed or timed out
    return {"protection": _BITLOCKER.get(v, f"state {v} (encrypting, decrypting, suspended or locked)"), "raw": v,
            "state": state, "source": "shell property"}


def _display_devices():
    """(adapters, monitors) from user32 EnumDisplayDevices: every display output with the PCI device
    behind it, and the monitors attached to each output."""
    import ctypes
    from ctypes import wintypes

    class DD(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("DeviceName", wintypes.WCHAR * 32), ("DeviceString", wintypes.WCHAR * 128),
                    ("StateFlags", wintypes.DWORD), ("DeviceID", wintypes.WCHAR * 128), ("DeviceKey", wintypes.WCHAR * 128)]

    def each(parent):
        i = 0
        while True:
            d = DD()
            d.cb = ctypes.sizeof(DD)
            if not ctypes.windll.user32.EnumDisplayDevicesW(parent, i, ctypes.byref(d), 0):
                return
            yield d
            i += 1
    adapters, monitors = {}, []
    for out in each(None):
        if out.DeviceID.upper().startswith("PCI\\"):   # one entry per output: keep one per device
            adapters.setdefault(out.DeviceID.upper(), {"Name": out.DeviceString, "PNPDeviceID": out.DeviceID})
        for m in each(out.DeviceName):
            monitors.append({"FriendlyName": m.DeviceString, "PNPDeviceID": m.DeviceID, "output": out.DeviceName})
    return list(adapters.values()), monitors


def display_adapters():
    """PCI display adapters (an iGPU counts; a remote-desktop or mirror driver does not)."""
    if not is_windows():
        return []
    try:
        return _display_devices()[0]
    except (OSError, AttributeError):
        return []


def monitors():
    if not is_windows():
        return []
    try:
        return _display_devices()[1]
    except (OSError, AttributeError):
        return []


def snapshot():
    if not is_windows():
        return {"os": "non-windows"}
    return {"admin": is_admin(), "secure_boot": secure_boot(), "fast_startup": fast_startup(),
            "bitlocker_c": bitlocker_c(), "display_adapters": display_adapters(), "monitors": monitors()}
