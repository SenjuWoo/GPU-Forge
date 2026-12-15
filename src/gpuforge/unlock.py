"""Tensor-core unlock on Windows through the pinned Ada UEFI port.

The forge does not vendor the GPL port. It fetches the pinned commit, rebuilds the
boot program from source with the pinned Zig, requires the build to equal the hash
in the port's own manifest, and then drives the port's installer (core.ps1). The
installer's partition/boot-entry work and the reboots stay explicit commands.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from .util import ForgeError, forge_root, is_admin, load_json, log, ps_env, sub, write_json

# Fix text for each installer check name (core.ps1 'check').
FIXES = {
    "Secure Boot off": "BIOS (ASUS: Del at boot) > Boot > Secure Boot > OS Type = 'Other OS', save, then re-run 'gpuforge unlock check'",
    "BitLocker off": "Settings > Privacy & security > Device encryption (or BitLocker) > Off; wait for decryption to finish",
    "Fast Startup": "elevated: powercfg /h off   (or Control Panel > Power Options > uncheck 'Turn on fast startup')",
    "UEFI boot": "disable CSM / Legacy boot in the BIOS",
    "Other display adapters": "disable the iGPU in the BIOS and connect monitors only to the NVIDIA card",
    "Graphics card": "only RTX 40 cards in knowledge/cards.json are admitted by the pinned port",
    "Memory size": "the port admits standard memory sizes only (no 48 GB mods)",
    "Room for a small partition": "free ~1 GB on an NTFS volume, or use --mode usb --drive E:",
    "FAT32 drive for USB mode": "format a USB stick as FAT32 (any size) and pass --drive E:",
    "Disk space for downloads": "free 1 GB on the drive holding %ProgramData%",
    "Downloads": "check internet access to download.nvidia.com, archive.archlinux.org and python.org",
    "Administrator": "run from an elevated terminal",
    "Existing installation": "gpuforge unlock status; uninstall first with 'gpuforge unlock uninstall --confirm'",
}

ACTIONS_READ = {"status", "logs", "candidates"}
ACTIONS_CHECK = {"check"}
ACTIONS_WRITE = {"install", "trial", "enable", "disable", "reenroll", "uninstall"}


def lock():
    return load_json(forge_root() / "tools.lock.json")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def upstream_dir() -> Path:
    env = os.environ.get("GPUFORGE_ADA_DIR")
    return Path(env) if env else sub("upstream") / "gpu-unlock-for-windows"


def _git(*args, cwd=None):
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=900)
    except FileNotFoundError as e:
        raise ForgeError("git was not found", "install Git for Windows and open a new terminal", 3) from e
    except subprocess.TimeoutExpired as e:
        raise ForgeError(f"git {args[0]} did not finish in 15 minutes", "check the network and run the command again") from e
    if r.returncode:
        raise ForgeError(f"git {' '.join(args)} failed: {r.stderr.strip()[:300]}", "check network access and that git is on PATH")
    return r.stdout.strip()


def fetch():
    """Clone or re-check the pinned commit. A commit SHA is a content hash, so HEAD == pin proves the tree."""
    pin = lock()["ada-windows"]
    d = upstream_dir()
    if not (d / ".git").exists():
        d.parent.mkdir(parents=True, exist_ok=True)
        _git("clone", "--quiet", pin["repo"], str(d))
    head = _git("rev-parse", "HEAD", cwd=d)
    if head != pin["commit"]:
        _git("fetch", "--quiet", "origin", pin["commit"], cwd=d)
        _git("-c", "advice.detachedHead=false", "checkout", "--quiet", pin["commit"], cwd=d)
        head = _git("rev-parse", "HEAD", cwd=d)
    dirty = _git("status", "--porcelain", "--untracked-files=no", cwd=d)
    if head != pin["commit"] or dirty:
        raise ForgeError(f"upstream checkout is not the pinned clean commit (HEAD {head[:12]}, dirty={bool(dirty)})",
                         f"delete {d} and run 'gpuforge unlock fetch' again")
    manifest = load_json(d / "installer" / "payload" / "manifest.json")
    ok = manifest["efi"]["sha256"] == pin["efi_sha256"]
    log("unlock.fetch", head=head, manifest_match=ok)
    if not ok:
        raise ForgeError("pinned upstream manifest EFI hash differs from tools.lock.json", "re-review the pin before moving it")
    return {"dir": str(d), "commit": head, "manifest_efi_sha256": manifest["efi"]["sha256"],
            "supported": [g["id"] for g in manifest["supported"]["gpus"]]}


def find_zig() -> Path | None:
    z = lock()["zig"]
    cands = []
    if os.environ.get("GPUFORGE_ZIG"):
        cands.append(Path(os.environ["GPUFORGE_ZIG"]))
    cands.append(sub("tools") / z["folder"] / "zig.exe")
    la = os.environ.get("LOCALAPPDATA")
    if la:  # optional: the shared toolchain cache of the companion bundle (uabs-companion.json)
        cands.append(Path(la) / "Ultimate-AI-Starter-Bundle" / "toolchains" / z["folder"] / "zig.exe")
    w = shutil.which("zig")
    if w:
        cands.append(Path(w))
    for c in cands:
        if c.exists():
            try:
                r = subprocess.run([str(c), "version"], capture_output=True, text=True, timeout=30)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if r.stdout.strip() == z["version"]:
                return c
    return None


def setup_zig():
    """Download the pinned Zig into the forge home, verified by SHA-256, unless a matching one exists."""
    found = find_zig()
    if found:
        return {"zig": str(found), "downloaded": False}
    z = lock()["zig"]
    tools = sub("tools")
    part = tools / "zig.zip.part"
    import urllib.error
    import urllib.request
    try:  # a stalled connection ends after 60 s without data instead of hanging the command
        with urllib.request.urlopen(z["url"], timeout=60) as r, open(part, "wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
    except (urllib.error.URLError, OSError) as e:
        part.unlink(missing_ok=True)
        raise ForgeError(f"the Zig download failed ({e})",
                         f"check the network and run 'gpuforge unlock setup' again, or put Zig {z['version']} on PATH "
                         "(or name its zig.exe in GPUFORGE_ZIG)", 3) from e
    got = sha256(part)
    if got != z["sha256"]:
        part.unlink(missing_ok=True)
        raise ForgeError(f"Zig download hash mismatch ({got})", "retry; if it persists the mirror changed - re-pin deliberately")
    with zipfile.ZipFile(part) as zf:
        zf.extractall(tools)
    part.unlink()
    exe = tools / z["folder"] / "zig.exe"
    log("unlock.zig", path=str(exe))
    return {"zig": str(exe), "downloaded": True}


def build():
    """Rebuild gpuunlock.efi from the pinned source; require the upstream manifest hash."""
    src = Path(fetch()["dir"])
    zig = find_zig()
    if not zig:
        raise ForgeError("Zig 0.15.2 not found", "run 'gpuforge unlock setup' (downloads the pinned, hash-checked Zig)", 3)
    work = sub("build")
    efisrc = work / "efi-src"
    out = work / "efi-out"
    shutil.rmtree(efisrc, ignore_errors=True)
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(src / "efi", efisrc)
    # this interpreter, not whatever 'python' is on PATH (there may be none, or an older one)
    try:
        r = subprocess.run([sys.executable, "-I", str(efisrc / "windows" / "build.py"), "generic", "--zig", str(zig), "--output", str(out)],
                           cwd=efisrc, capture_output=True, text=True, timeout=1800)
    except subprocess.TimeoutExpired as e:
        raise ForgeError("the EFI build did not finish in 30 minutes", "run 'gpuforge unlock build' again") from e
    if r.returncode:
        raise ForgeError(f"EFI build failed: {(r.stderr or r.stdout).strip()[-400:]}",
                         "run 'gpuforge unlock setup' (pinned Zig and source), then 'gpuforge unlock build' again")
    efi = out / "EFI" / "BOOT" / "BOOTX64.EFI"
    got, size = sha256(efi), efi.stat().st_size
    pin = lock()["ada-windows"]
    shipped = sha256(src / "installer" / "payload" / "gpuunlock.efi")
    receipt = {"commit": pin["commit"], "zig": str(zig), "built_sha256": got, "built_size": size,
               "shipped_sha256": shipped, "pinned_sha256": pin["efi_sha256"],
               "reproduced": got == pin["efi_sha256"] == shipped}
    write_json(work / "receipt.json", receipt)
    log("unlock.build", **receipt)
    if not receipt["reproduced"]:
        raise ForgeError("rebuilt EFI does not match the shipped/pinned hash; do not install", "report the mismatch; never install an unverified pre-boot binary")
    return receipt


def receipt_state():
    """(ok, why): ok only when the build receipt is for the commit and EFI hash pinned NOW. A receipt
    from before a pin move proves nothing about the binary the installer would use today."""
    try:
        r = load_json(sub("build") / "receipt.json")
        pin = lock()["ada-windows"]
    except (OSError, ValueError, KeyError):
        return False, "no build receipt"
    if not isinstance(r, dict) or not r.get("reproduced"):
        return False, "the last build did not reproduce the pinned EFI"
    if r.get("commit") != pin["commit"] or r.get("built_sha256") != pin["efi_sha256"]:
        return False, f"the build receipt is for commit {str(r.get('commit'))[:12]}, the pin is {pin['commit'][:12]}"
    return True, "reproduced"


def parse_json_tail(text: str):
    """Installer prints log lines, then one (possibly multi-line) JSON document. Parse the first line
    that opens a JSON value through to the end; fall back to single-line candidates."""
    for line in text.splitlines():  # core.ps1 Emit-Json: one '@@JSON@@<compact json>' line
        if "@@JSON@@" in line:
            try:
                return json.loads(line.split("@@JSON@@", 1)[1])
            except json.JSONDecodeError:
                pass
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.lstrip().startswith(("{", "[")):
            try:
                return json.loads("\n".join(lines[i:]))
            except json.JSONDecodeError:
                continue
    return None


def core(action: str, extra: list[str] | None = None, confirm=False):
    """Run the port's installer action with -Json and return its parsed output."""
    if action not in ACTIONS_READ | ACTIONS_CHECK | ACTIONS_WRITE:
        raise ForgeError(f"unknown unlock action {action}", "gpuforge unlock --help", 2)
    extra = extra or []
    dry = "-DryRun" in extra
    if action in ACTIONS_WRITE and not dry and not confirm:
        raise ForgeError(f"'unlock {action}' changes boot configuration", f"re-run with --confirm (or add --dry-run to preview)", 2)
    if (action in ACTIONS_WRITE or action in ACTIONS_CHECK) and not is_admin():
        raise ForgeError(f"'unlock {action}' needs an elevated terminal (the installer reads BitLocker and boot entries)",
                         "open PowerShell as administrator and run the same gpuforge command", 3)
    if action in ACTIONS_WRITE and not dry:
        ok, why = receipt_state()
        if not ok:
            raise ForgeError(f"no reproduced-build receipt for the pinned EFI ({why})", "run 'gpuforge unlock build' first", 3)
    d = Path(fetch()["dir"])
    ps = d / "installer" / "core.ps1"
    args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps), action, "-Json", "-NoPause", "-Lang", "en", *extra]
    if action in ACTIONS_WRITE and not dry:
        args.append("-Yes")
    try:
        r = subprocess.run(args, cwd=d / "installer", capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600,
                           env=ps_env())   # the installer hashes with Get-FileHash
    except subprocess.TimeoutExpired as e:
        raise ForgeError(f"installer '{action}' did not finish in an hour",
                         "read the installer log at %ProgramData%\\GPU-Unlock\\installer.log, then run 'gpuforge unlock status'") from e
    log("unlock.core", action=action, extra=extra, rc=r.returncode)
    out = r.stdout.strip()
    parsed = parse_json_tail(out)
    res = {"action": action, "exit": r.returncode, "result": parsed, "stdout_tail": out[-1500:] if parsed is None else None,
           "stderr_tail": r.stderr.strip()[-800:] or None}
    # The installer exits non-zero when a check fails but still prints its check list; that list is the
    # answer, not a crash. Only a non-zero exit with nothing parseable is an installer failure.
    checks = parsed if isinstance(parsed, list) else (parsed or {}).get("checks") if isinstance(parsed, dict) else None
    if isinstance(checks, list):
        res["failed"] = [c for c in checks if isinstance(c, dict) and c.get("status") == "fail"]
        res["warned"] = [c for c in checks if isinstance(c, dict) and c.get("status") == "warn"]
    if r.returncode and parsed is None:
        raise ForgeError(f"installer '{action}' exited {r.returncode}: {(r.stderr or out).strip()[-300:]}",
                         "read the installer log at %ProgramData%\\GPU-Unlock\\installer.log")
    return res
