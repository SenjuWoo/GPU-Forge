"""Windows system facts the unlock and tuning depend on (all read-only)."""
from __future__ import annotations

from .util import is_admin, is_windows, powershell, powershell_json


def _reg(path, name):
    out = powershell(f"(Get-ItemProperty -LiteralPath '{path}' -ErrorAction SilentlyContinue).'{name}'")
    return int(out) if out.strip().lstrip("-").isdigit() else None


def secure_boot():
    v = _reg(r"HKLM:\SYSTEM\CurrentControlSet\Control\SecureBoot\State", "UEFISecureBootEnabled")
    return None if v is None else bool(v)


def fast_startup():
    v = _reg(r"HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power", "HiberbootEnabled")
    return None if v is None else bool(v)


def bitlocker_c():
    """Shell property System.Volume.BitLockerProtection: 1 on, 2 off, 3 encrypting/suspended, 0/None not reported.
    Readable without elevation; an elevated Get-BitLockerVolume is used when available."""
    if is_admin():
        st = powershell("(Get-BitLockerVolume -MountPoint C: -ErrorAction SilentlyContinue).ProtectionStatus")
        if st:
            return {"protection": st, "source": "Get-BitLockerVolume"}
    v = powershell("$s=New-Object -ComObject Shell.Application; $s.NameSpace('C:').Self.ExtendedProperty('System.Volume.BitLockerProtection')")
    meaning = {"1": "On", "2": "Off", "3": "Encrypting/Suspended", "0": "Not reported (unencrypted or unsupported)", "": "Not reported"}
    return {"protection": meaning.get(v.strip(), v.strip()), "raw": v.strip(), "source": "shell property"}


def display_adapters():
    d = powershell_json("Get-CimInstance Win32_VideoController | Select-Object Name,PNPDeviceID,Status")
    if isinstance(d, dict):
        d = [d]
    return d or []


def monitors():
    d = powershell_json("Get-PnpDevice -Class Monitor -PresentOnly -ErrorAction SilentlyContinue | Select-Object FriendlyName,Status")
    if isinstance(d, dict):
        d = [d]
    return d or []


def board():
    return powershell_json("$b=Get-CimInstance Win32_BaseBoard; $i=Get-CimInstance Win32_BIOS; "
                           "[pscustomobject]@{board=$b.Manufacturer+' '+$b.Product; bios=$i.SMBIOSBIOSVersion}") or {}


def snapshot():
    if not is_windows():
        return {"os": "non-windows"}
    return {"admin": is_admin(), "secure_boot": secure_boot(), "fast_startup": fast_startup(),
            "bitlocker_c": bitlocker_c(), "display_adapters": display_adapters(), "monitors": monitors(),
            "board": board()}
