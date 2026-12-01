"""Optional parts, one command: what each feature needs, whether it is there, and how to get it.

  torch    a private Python environment with CUDA PyTorch for 'bench', 'tune' and 'preset validate'.
           Only needed when no other Python with CUDA PyTorch is found (ComfyUI's works as it is).
  unlock   the pinned upstream source, the pinned Zig and a rebuilt, hash-checked EFI for the tensor
           unlock. Nothing here touches the boot configuration; that stays with 'unlock install'.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

from . import bench, knowledge, unlock
from .util import ForgeError, home, load_json, log

TORCH_INDEX_BASE = "https://download.pytorch.org/whl/"
TORCH_INDEXES = ("cu126", "cu128", "cu130")   # tried in this order; GPUFORGE_TORCH_INDEX names one instead
TORCH_DOWNLOAD_GB = 2.7


def index_order(gpu_name: str | None):
    """CUDA builds to try. RTX 50 cards need CUDA 12.8 or newer, so the older build goes last for them."""
    env = os.environ.get("GPUFORGE_TORCH_INDEX")
    if env:
        return (env,)
    if re.search(r"RTX\s*50\d\d", gpu_name or ""):
        return ("cu128", "cu130", "cu126")
    return TORCH_INDEXES


def _card():
    """(identity, ada-windows admission) of the installed card, or (None, None) without one."""
    try:
        from .nvml import Nvml
        ident = Nvml().identity()
    except Exception:  # no NVIDIA driver here: setup still reports what it can
        return None, None
    c = knowledge.card(ident["pci"].get("device_id"))
    return ident, ((c or {}).get("unlock") or {}).get("ada-windows")


def efi_ready() -> bool:
    """True when the EFI was rebuilt for the commit that is pinned now and matched its hash."""
    try:
        r = load_json(home() / "build" / "receipt.json")
        return bool(r.get("reproduced")) and r.get("commit") == unlock.lock()["ada-windows"]["commit"]
    except (OSError, ValueError, KeyError):
        return False


def status():
    tp = bench.find_torch_python()
    ident, ada = _card()
    feats = [{"feature": "torch", "applicable": True, "ready": bool(tp),
              "detail": f"{tp['python']} ({tp['source']})" if tp else "no Python with CUDA PyTorch found",
              "get": None if tp else f"gpuforge setup --torch   (about {TORCH_DOWNLOAD_GB} GB download)"}]
    applicable = ada in ("verified", "reported")
    built = efi_ready()
    if not ident:
        detail = "no NVIDIA card found through the driver"
    elif not applicable:
        detail = f"{ident['name']}: no Windows unlock route admits this card"
    else:
        detail = f"{ident['name']}: " + ("verified EFI build present" if built else "the verified EFI build is not prepared yet")
    feats.append({"feature": "unlock", "applicable": applicable, "ready": applicable and built, "detail": detail,
                  "get": "gpuforge setup --unlock   (about 100 MB; changes nothing on the PC)" if applicable and not built else None})
    return {"features": feats, "gpu": (ident or {}).get("name")}


def install_torch(force=False, run=None, has=None, gpu_name=None):
    """Create <forge home>/torch and install CUDA PyTorch into it from the official wheel index."""
    run, has = run or subprocess.run, has or bench._has_torch
    py = bench.forge_torch_python()
    if py.exists() and not force and has(py):
        return {"python": str(py), "installed": False, "detail": "already present"}
    if gpu_name is None:
        gpu_name = (_card()[0] or {}).get("name")
    base = getattr(sys, "_base_executable", None) or sys.executable   # the real interpreter, not a venv launcher
    if not py.exists():
        r = run([base, "-m", "venv", str(py.parent.parent)], stdout=sys.stderr, stderr=sys.stderr)
        if r.returncode:
            raise ForgeError(f"could not create the PyTorch environment (exit {r.returncode})", "check free disk space and that Python has the venv module")
    tried, ok = [], False
    for n, idx in enumerate(index_order(gpu_name)):
        url = idx if "://" in idx else TORCH_INDEX_BASE + idx
        cmd = [str(py), "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "torch", "--index-url", url]
        if n:  # a build is already in place and did not work: replace it
            cmd += ["--upgrade", "--force-reinstall"]
        print(f"gpuforge: installing PyTorch from {url} (about {TORCH_DOWNLOAD_GB} GB)", file=sys.stderr, flush=True)
        r = run(cmd, stdout=sys.stderr, stderr=sys.stderr)
        seen = r.returncode == 0 and has(py)
        tried.append({"index": url, "pip_exit": r.returncode, "cuda": seen})
        if seen:
            ok = True
            break
    bench.find_torch_python.cache_clear()
    log("setup.torch", tried=tried, ok=ok)
    if not ok:
        raise ForgeError("PyTorch could not be set up with a working CUDA device: "
                         + "; ".join(f"{t['index']} pip exit {t['pip_exit']}, CUDA {'yes' if t['cuda'] else 'no'}" for t in tried),
                         "check the network and the NVIDIA driver, name another build with GPUFORGE_TORCH_INDEX, "
                         "or point GPUFORGE_TORCH_PYTHON at a Python that already has CUDA PyTorch")
    return {"python": str(py), "installed": True, "index": tried[-1]["index"], "tried": tried}


def prepare_unlock():
    """Pinned Zig + pinned upstream + rebuilt EFI that must match the pinned hash. No boot changes."""
    zig = unlock.setup_zig()
    src = unlock.fetch()
    built = unlock.build()
    return {"zig": zig["zig"], "zig_downloaded": zig["downloaded"], "commit": src["commit"],
            "efi_sha256": built["built_sha256"], "reproduced": built["reproduced"]}
