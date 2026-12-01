#!/usr/bin/env python3
"""Build the README / social images from real runs. Dev-only (needs Pillow).

  python tools/make_presentation.py [--tune <tune-*.json>]

Terminal shots run gpuforge commands now (doctor, card, unlock build) and draw an excerpt of their JSON;
the tuning shot reads a saved tune file. Values are copied from the output, never typed in. The home
folder is shown as ~ and other machine paths are shortened.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
OUT = DOCS / "presentation"
FONTS = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
BG, BG2 = (14, 18, 16), (5, 7, 6)
LIME, CYAN, GOLD, TEXT, DIM, RED = (124, 232, 64), (64, 220, 230), (255, 214, 120), (232, 240, 234), (140, 156, 146), (255, 110, 96)


def font(name: str, size: int):
    for cand in (FONTS / name, Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")):
        if cand.is_file():
            return ImageFont.truetype(str(cand), size)
    return ImageFont.load_default()


def gradient(w, h, top=BG, bottom=BG2):
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        d.line([(0, y), (w, y)], fill=tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
    return img


def traces(img, alpha=40):
    """Circuit-board traces across the lower part of the canvas."""
    w, h = img.size
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    import random
    rnd = random.Random(7)
    for _ in range(46):
        x, y = rnd.randrange(0, w), rnd.randrange(int(h * 0.62), h)
        pts = [(x, y)]
        for _ in range(3):
            dx = rnd.choice((-1, 1)) * rnd.randrange(40, 220)
            x2, y2 = x + dx, y + (rnd.choice((-1, 1)) * abs(dx) if rnd.random() < .5 else 0)
            y2 = max(int(h * 0.72), y2)  # keep traces under the title block
            pts.append((x2, y2))
            x, y = x2, y2
        d.line(pts, fill=LIME + (alpha,), width=2)
        d.ellipse([x - 4, y - 4, x + 4, y + 4], outline=LIME + (alpha + 40,), width=2)
    img.paste(layer, (0, 0), layer)


def icon(size=1024):
    """Anvil carrying a GPU die with tensor-core cells; drawn, no external art."""
    s = size / 512
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=int(110 * s), fill=(20, 28, 24, 255))
    glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([96 * s, 40 * s, 416 * s, 360 * s], fill=LIME + (90,))
    glow = glow.filter(ImageFilter.GaussianBlur(60 * s))
    img.alpha_composite(glow)
    d = ImageDraw.Draw(img)
    # die with pins
    x0, y0, x1, y1 = 156 * s, 70 * s, 356 * s, 250 * s
    for i in range(7):
        px = x0 + 18 * s + i * (x1 - x0 - 36 * s) / 6
        d.line([(px, y0 - 22 * s), (px, y0)], fill=LIME, width=int(6 * s))
        d.line([(px, y1), (px, y1 + 14 * s)], fill=LIME, width=int(6 * s))
    d.rounded_rectangle([x0, y0, x1, y1], radius=int(16 * s), fill=(10, 14, 12), outline=LIME, width=int(7 * s))
    for r in range(3):
        for c in range(4):
            cx, cy = x0 + 30 * s + c * 40 * s, y0 + 30 * s + r * 42 * s
            col = CYAN if (r + c) % 3 else GOLD
            d.rounded_rectangle([cx, cy, cx + 28 * s, cy + 28 * s], radius=int(5 * s), fill=col)
    # anvil
    a = [(96, 286), (406, 286), (406, 312), (360, 330), (330, 376), (370, 404), (370, 430), (142, 430), (142, 404),
         (182, 376), (152, 330), (120, 320), (70, 300)]
    d.polygon([(x * s, y * s) for x, y in a], fill=(8, 10, 9), outline=CYAN, width=int(8 * s))
    d.line([(150 * s, 300 * s), (390 * s, 300 * s)], fill=CYAN, width=int(4 * s))
    return img


def hero(ic, out, w, h):
    dx, dy = (w - 1280) // 2, (h - 640) // 2
    img = gradient(w, h)
    blob = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(blob).ellipse([760 + dx, 60 + dy, 1240 + dx, 540 + dy], fill=LIME + (55,))
    blob = blob.filter(ImageFilter.GaussianBlur(100))
    img.paste(blob, (0, 0), blob)
    traces(img, 38)
    i = ic.resize((340, 340), Image.LANCZOS)
    sh = Image.new("RGBA", (420, 420), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([40, 50, 380, 390], radius=80, fill=(0, 0, 0, 170))
    sh = sh.filter(ImageFilter.GaussianBlur(22))
    img.paste(sh, (70 + dx, 110 + dy), sh)
    img.paste(i, (110 + dx, 150 + dy), i)
    d = ImageDraw.Draw(img)
    d.text((500 + dx, 160 + dy), "GPU Forge", font=font("segoeuib.ttf", 104), fill=TEXT)
    d.text((506 + dx, 292 + dy), "Full-rate tensor cores on Windows, plus overclock", font=font("segoeuisl.ttf", 34), fill=TEXT)
    d.text((506 + dx, 336 + dy), "and undervolt presets measured on your own card.", font=font("segoeuisl.ttf", 34), fill=TEXT)
    d.text((506 + dx, 404 + dy), "Nothing installed on trust: the boot program is rebuilt from source.", font=font("segoeuib.ttf", 26), fill=GOLD)
    x, f = 506 + dx, font("segoeuib.ttf", 22)
    for c in ("RTX 40 unlock", "measured presets", "FireStorm slots", "JSON CLI"):
        tw = d.textlength(c, font=f)
        d.rounded_rectangle([x, 470 + dy, x + tw + 32, 510 + dy], radius=20, outline=LIME, width=2, fill=(8, 12, 10))
        d.text((x + 16, 475 + dy), c, font=f, fill=LIME)
        x += tw + 46
    img.save(out, optimize=True)


def gpuforge(*args):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    r = subprocess.run([sys.executable, "-m", "gpuforge", *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env, cwd=ROOT)
    return json.loads(r.stdout)


def redact(t: str) -> str:
    home = str(Path.home())
    t = t.replace(home, "~").replace(home.replace("\\", "/"), "~")
    t = re.sub(r"[A-Za-z]:\\[^\s\"']*?\\(toolchains|\.gpuforge)\\", r"<...>\\\1\\", t)
    return t


def terminal(name, title, blocks, caption):
    mono, monob = font("CascadiaMono.ttf", 22), font("consolab.ttf", 22)
    lh, pad, width = 34, 36, 1400

    def wrapped(k, v):
        room = 94 - len(k)
        parts = textwrap.wrap(redact(v), room, break_long_words=True, break_on_hyphens=False) or [""]
        if len(parts) > 3:
            parts = parts[:3]
            parts[-1] = parts[-1][: room - 2] + " …"
        return parts

    lines = sum(1 + sum(len(wrapped(k, v)) for k, v in kv) + 1 for _c, kv in blocks)
    h = 70 + pad + lines * lh + 70
    img = gradient(width, h, (16, 22, 19), (6, 8, 7))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, width - 1, h - 1], radius=18, outline=(44, 70, 54), width=2)
    d.rectangle([2, 2, width - 3, 52], fill=(22, 32, 26))
    for i, c in enumerate(((255, 95, 87), (254, 188, 46), (40, 200, 64))):
        d.ellipse([22 + i * 30, 18, 38 + i * 30, 34], fill=c)
    d.text((width // 2 - d.textlength(title, font=mono) // 2, 14), title, font=mono, fill=DIM)
    y = 70 + pad // 2
    for cmd, kv in blocks:
        d.text((pad, y), "$", font=monob, fill=LIME)
        d.text((pad + 28, y), redact(cmd), font=monob, fill=CYAN)
        y += lh
        for k, v in kv:
            d.text((pad + 28, y), k, font=mono, fill=GOLD)
            for part in wrapped(k, v):
                d.text((pad + 28 + d.textlength(k + " ", font=mono), y), part, font=mono, fill=TEXT)
                y += lh
        y += lh
    d.text((pad, h - 52), caption, font=font("segoeuii.ttf", 21), fill=DIM)
    img.save(OUT / name, optimize=True)


def shots(tune_file, uv_file=None):
    doc = gpuforge("doctor")["data"]
    ck = {c["name"]: c for c in doc["checks"]}
    card = gpuforge("card")["data"]
    b = gpuforge("unlock", "build")["data"] or {}
    terminal("screenshot-doctor-unlock.png", "is this card unlockable, and is the boot program genuine?", [
        ("gpuforge doctor", [("gpu:", ck["gpu"]["detail"]), ("admission:", ck["unlock-admission"]["detail"]),
                             ("secure-boot:", f"{ck['secure-boot']['detail']} -> {ck['secure-boot']['fix'] or 'ok'}"),
                             ("fast-startup:", ck["fast-startup"]["detail"])]),
        ("gpuforge card", [("chip:", f"{card['card']['chip']} (BOOT0 {card['card']['boot0_chipset']}), {card['card']['vram_gib']} GB"),
                           ("report:", (card["card"].get("reports") or ["-"])[0])]),
        ("gpuforge unlock build", [("commit:", b.get("commit", "-")[:12]), ("built:", f"{b.get('built_sha256', '-')[:24]}… {b.get('built_size')} bytes"),
                                   ("reproduced:", str(b.get("reproduced")).lower() + " (build == shipped == pinned)")]),
    ], "Real output, excerpted. Install is refused unless the rebuilt EFI equals the pinned hash byte for byte.")
    if tune_file:
        t = json.load(open(tune_file, encoding="utf-8"))
        rec = t.get("recommendation", {})
        mem = [s for s in t["steps"] if s["phase"] == "mem"]
        core = [s for s in t["steps"] if s["phase"] == "core"]
        uv = rec.get("uv", {})
        if uv_file:
            uv = json.load(open(uv_file, encoding="utf-8")).get("recommendation", {}).get("uv", {})
        rm, rc = rec.get("mem", {}), rec.get("core", {})
        ceil = t.get("ceilings", {})
        blocks = [
            ("gpuforge tune", [
                ("ceilings:", f"memory +{ceil.get('mem_nvml')} NVML, core +{ceil.get('core')} MHz (recorded failures: "
                              f"memory +{(ceil.get('known') or {}).get('mem_fail_nvml')}, core +{(ceil.get('known') or {}).get('core_fail')})"),
                ("memory:", "  ".join(f"{s['mem_nvml']:+d}:{'FAIL' if s['unstable'] else 'ok'}" for s in mem)
                 + f"  ({sum((s.get('errors') or {}).get('gemm_runs', 0) for s in mem)} bit-exact repeats)"),
                ("mem pick:", f"last pass +{rm.get('last_pass_nvml')} -> game +{rm.get('recommended_nvml')} NVML (= FireStorm +{rm.get('recommended_firestorm')})"),
                ("core:", "  ".join(f"{s['core']:+d}:{'FAIL' if s['unstable'] else s['fp16']}" for s in core) + " TFLOPS"),
                ("core pick:", f"last pass +{rc.get('last_pass')} -> +{rc.get('recommended')} MHz"),
                ("undervolt:", f"uncapped {uv.get('uncapped_fp16')}TF/{uv.get('uncapped_power_w')}W  "
                 + "  ".join(f"{c['cap']}MHz:{c['fp16']}TF/{c['power_w']}W" for c in uv.get("caps", []))),
            ])]
        soaks = sorted(glob.glob(str(ROOT / ".gpuforge" / "results" / "soak-*.json")), key=os.path.getmtime)
        by_preset = {}
        for sf in soaks:  # newest passed soak per preset
            s = (json.load(open(sf, encoding="utf-8")).get("soak") or {})
            if s.get("passed"):
                by_preset[s["preset"]] = s
        for s in [by_preset[k] for k in ("gaming-max", "ai-image", "ai-cool") if k in by_preset]:
            if True:
                e = s.get("errors") or {}
                blocks.append((f"gpuforge preset validate {s['preset']} --minutes {s.get('minutes')}", [
                    ("soak:", f"core +{s.get('core')}, memory +{s.get('mem_nvml_tested')} NVML (preset +{s.get('mem_nvml_preset')}, game clock)"
                              + (f", cap {s['lock_max']} MHz" if s.get("lock_max") else "")),
                    ("result:", f"passed: {e.get('gemm_mismatch')} wrong of {e.get('gemm_runs')} repeats, {e.get('mem_mismatch')} of "
                                f"{e.get('mem_runs')} memory checks, {len(s.get('driver_events') or [])} driver resets, "
                                f"{s.get('fp16')} TFLOPS at {s.get('power_avg_w')} W, {s.get('temp_max_c')} C")]))
        terminal("screenshot-tune.png", "measured on this card, not copied from a forum", blocks,
                 "Real run on an RTX 4080 SUPER. Tuned clocks are live only under load; the ramp stays below every recorded failure.")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tune", help="tune-*.json to draw (default: newest in .gpuforge/results)")
    ap.add_argument("--uv", help="tune-*.json whose undervolt caps to draw (default: the --tune file)")
    ap.add_argument("--skip-shots", action="store_true")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    ic = icon()
    ic.resize((512, 512), Image.LANCZOS).save(DOCS / "icon.png", optimize=True)
    hero(ic, OUT / "hero.png", 1600, 900)
    hero(ic, OUT / "social-preview.png", 1280, 640)
    if not a.skip_shots:
        tf = a.tune or max(glob.glob(str(ROOT / ".gpuforge" / "results" / "tune-*.json")), key=os.path.getmtime, default=None)
        shots(tf, a.uv)
    for p in sorted(OUT.glob("*.png")):
        print(p.relative_to(ROOT), Image.open(p).size, p.stat().st_size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
