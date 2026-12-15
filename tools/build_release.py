"""Build the release archive from a commit: python tools/build_release.py [ref] [--dist DIR] [--notes]

`git archive` applies .gitattributes, so development files marked export-ignore stay out and the
Windows scripts get their CRLF line endings. Writes, in dist/ (or --dist):

  gpu-forge-v<version>.zip            built twice; both builds must be byte-identical
  gpu-forge-v<version>.manifest.json  every file with its size and SHA-256
  SHA256SUMS                          the zip and the manifest
  RELEASE-NOTES.md                    only with --notes: the version's CHANGELOG.md section between the
                                      install line and the history link the published releases carry

checks what is inside, keeps the current and the newest previous version's zip + manifest (older
ones are deleted and listed under "pruned"), and prints one JSON object.
"""
import argparse
import hashlib
import json
import re
import os
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MUST_HAVE = ("START-HERE.bat", "Install.ps1", "Uninstall.ps1", "gpuforge.cmd", "README.md", "LICENSE", "THIRD-PARTY.md",
             "CHANGELOG.md", "VERSION", "pyproject.toml", "tools.lock.json", "src/gpuforge/cli.py",
             "src/gpuforge/bench_worker.py", "src/gpuforge/knowledge/facts.json", "skills/gpu-forge/SKILL.md",
             "docs/UNLOCK.md", "docs/TUNING.md", "tools/elevated-session.ps1", "tools/deadman-check.py", "tools/packaged-guard.ps1",
             "AGENTS.md", "CLAUDE.md", "forge_mcp.py", "SECURITY.md", "uabs-companion.json")
MUST_NOT = ("tests/", ".github/", "STATE.md", "PLAN.md", "VALIDATION.md", "QUALITY.md", "WORKSPACE_OWNERSHIP.md", "lesson-inbox/",
            ".gpuforge/", ".venv/", "tools/build_release.py")
CRLF = ("START-HERE.bat", "gpuforge.cmd", "Install.ps1", "Uninstall.ps1", "tools/packaged-guard.ps1",
        "tools/elevated-session.ps1")
RELEASE = re.compile(r"^gpu-forge-v(\d+(?:\.\d+)*)(?:\.zip|\.manifest\.json)$")


def git(*args):
    # TZ pinned: git archive stores the commit time as local time, so the zip differs between time zones otherwise
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", env={**os.environ, "TZ": "UTC"})
    if r.returncode:
        sys.exit(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout.strip()


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def vkey(v):
    return tuple(int(x) for x in v.split("."))


def changelog_section(text, version):
    """Body of the '## [<version>]' section, without its heading."""
    m = re.search(rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else None


def prune(dist, version):
    """Keep this version and the newest older one; newer versions and any other file are never touched."""
    found = {}
    for p in dist.iterdir():
        m = RELEASE.match(p.name)
        if p.is_file() and m:
            found.setdefault(m.group(1), []).append(p)
    older = sorted((v for v in found if vkey(v) < vkey(version)), key=vkey)
    removed = []
    for v in older[:-1]:
        for p in sorted(found[v]):
            p.unlink()
            removed.append(p.name)
    return removed


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build the GPU-Forge release archive from a commit.")
    ap.add_argument("ref", nargs="?", default="HEAD")
    ap.add_argument("--dist", default=str(ROOT / "dist"), help="output folder (default: dist/)")
    ap.add_argument("--notes", action="store_true", help="write RELEASE-NOTES.md from the CHANGELOG.md section")
    a = ap.parse_args(argv)

    commit = git("rev-parse", f"{a.ref}^{{commit}}")
    version = git("show", f"{commit}:VERSION").strip()
    name = f"gpu-forge-v{version}"
    dist = Path(a.dist).resolve()
    dist.mkdir(parents=True, exist_ok=True)
    out = dist / f"{name}.zip"
    check = dist / f".{name}.check.zip"   # outside the release name pattern, so prune never sees it
    problems = []
    try:
        for target in (out, check):
            target.unlink(missing_ok=True)
            git("archive", "--format=zip", "-9", f"--prefix={name}/", "-o", str(target), commit)
        digest = sha256(out)
        reproducible = digest == sha256(check)
    finally:
        check.unlink(missing_ok=True)
    if not reproducible:
        problems.append("two builds differ")

    entries = []
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        for f in MUST_HAVE:
            if f"{name}/{f}" not in names:
                problems.append(f"missing: {f}")
        for f in MUST_NOT:
            if any(n.startswith(f"{name}/{f}") for n in names):
                problems.append(f"must not ship: {f}")
        for f in CRLF:
            data = z.read(f"{name}/{f}") if f"{name}/{f}" in names else b""
            if data.count(b"\n") != data.count(b"\r\n") or not data:
                problems.append(f"{f} is not CRLF throughout")
        if f"{name}/VERSION" not in names or z.read(f"{name}/VERSION").decode().strip() != version:
            problems.append("VERSION inside the archive differs")
        for info in z.infolist():
            if info.is_dir():
                continue
            data = z.read(info)
            entries.append({"path": info.filename[len(name) + 1:], "bytes": len(data),
                            "sha256": hashlib.sha256(data).hexdigest()})
    entries.sort(key=lambda e: e["path"])
    size = out.stat().st_size

    manifest = dist / f"{name}.manifest.json"
    doc = {"schema": 1, "version": version, "commit": commit,
           "archive": {"name": out.name, "bytes": size, "sha256": digest},
           "git": git("--version"), "files": entries}
    manifest.write_text(json.dumps(doc, indent=1, sort_keys=False) + "\n", encoding="utf-8", newline="\n")
    sums = dist / "SHA256SUMS"
    sums.write_text(f"{digest}  {out.name}\n{sha256(manifest)}  {manifest.name}\n", encoding="utf-8", newline="\n")

    notes = None
    if a.notes:
        body = changelog_section(git("show", f"{commit}:CHANGELOG.md"), version)
        if body is None:
            problems.append(f"CHANGELOG.md has no [{version}] section")
        else:
            notes = dist / "RELEASE-NOTES.md"
            head = (f"**Install:** download `{out.name}`, extract it, double-click `START-HERE.bat`. "
                    "Check the download against `SHA256SUMS`.\n\n")
            notes.write_text(head + body + "\n\nFull history: [CHANGELOG.md](CHANGELOG.md).\n", encoding="utf-8", newline="\n")

    pruned = [] if problems else prune(dist, version)
    print(json.dumps({"ok": not problems, "version": version, "commit": commit, "archive": str(out), "bytes": size,
                      "files": len(entries), "sha256": digest, "reproducible": reproducible,
                      "manifest": str(manifest), "sums": str(sums), "notes": str(notes) if notes else None,
                      "pruned": pruned, "problems": problems}, indent=1))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
