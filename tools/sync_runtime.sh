#!/bin/zsh
# One-way, reviewed-scope sync. No rsync --delete, projects, policies or credits.
# Default scope is the three-layer release, NOT whole-runtime parity.
# --file may select additional CLEAN tracked runtime docs/templates/scripts/tests.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec python3 -c '
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(sys.argv[1]).resolve()
parser = argparse.ArgumentParser(description="Scoped one-way runtime sync; unrelated files are never swept")
parser.add_argument("--check", action="store_true", help="Read-only drift check of the selected scope")
parser.add_argument("--target", type=Path, default=Path("/Users/gnudas/Documents/Codex/video-team-runtime"))
parser.add_argument("--file", action="append", dest="files", help="Reviewed source-relative runtime file (repeatable)")
args = parser.parse_args(sys.argv[2:])
defaults = [
    "runtime/AGENTS.md",
    "runtime/docs/tracks_mcp_and_manual.md",
    "runtime/docs/preprod_voice_and_prompts.md",
    "runtime/docs/media_qc_and_4k_gates.md",
    "runtime/scripts/audio_sync_harness.py",
    "runtime/scripts/clip_cadence_check.py",
    "runtime/scripts/post_4k_gate.py",
    "runtime/scripts/video_codex_runtime.py",
    "runtime/tests/test_three_layer_harnesses.py",
]
selected = list(dict.fromkeys(args.files or defaults))

def git(*items):
    return subprocess.run(["git", "-C", str(root), *items], capture_output=True)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def safe(base, rel):
    path = Path(rel)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("Unsafe path: " + rel)
    dest = base / path
    for parent in (dest, *dest.parents):
        if parent == base:
            break
        if parent.is_symlink():
            raise ValueError("Symlink in sync path: " + str(parent))
    if base not in dest.resolve().parents:
        raise ValueError("Path escapes sync root: " + rel)
    return dest

try:
    if args.target.expanduser().is_symlink():
        raise ValueError("Target root must not be a symlink")
    target = args.target.expanduser().resolve()
    if target == root or root in target.parents or target in root.parents:
        raise ValueError("Source and deployment roots must be disjoint")
    rows, drift, conflicts = [], [], []
    for rel in selected:
        if rel != "runtime/AGENTS.md" and not any(rel.startswith("runtime/" + part + "/") for part in ("docs", "templates", "scripts", "tests")):
            raise ValueError("Outside runtime deployment allowlist: " + rel)
        if "__pycache__" in Path(rel).parts or Path(rel).suffix == ".pyc":
            raise ValueError("Generated caches are not deployable")
        if rel not in defaults:
            if git("ls-files", "--error-unmatch", "--", rel).returncode:
                raise ValueError("Additional files must be tracked: " + rel)
            if git("status", "--porcelain", "--", rel).stdout:
                raise ValueError("Unrelated dirty file is protected: " + rel)
        src = safe(root, rel)
        if not src.is_file():
            raise ValueError("Missing source file: " + rel)
        data, mode = src.read_bytes(), src.stat().st_mode & 0o777
        destination = "AGENTS.md" if rel == "runtime/AGENTS.md" else rel
        dst = safe(target, destination)
        if dst.exists() and not dst.is_file():
            raise ValueError("Target is not a regular file: " + destination)
        current = dst.read_bytes() if dst.exists() else None
        same = current == data and (dst.stat().st_mode & 0o111) == (mode & 0o111)
        if not same:
            drift.append(destination)
            if current is not None and current != data:
                # Accept only a known committed base, never arbitrary live edits.
                bases = [git("show", rev + ":" + rel) for rev in ("HEAD", "HEAD^")]
                if not any(p.returncode == 0 and p.stdout == current for p in bases):
                    conflicts.append(destination)
        rows.append((src, dst, data, mode, current))
    result = {"ok": not drift if args.check else not conflicts, "mode": "check" if args.check else "apply",
              "scope": "explicit_files" if args.files else "three_layer_release",
              "managed_files": len(rows), "target": str(target), "drift": drift, "conflicts": conflicts,
              "note": "Only this scope is checked; unrelated runtime files and user data are untouched."}
    if args.check or conflicts:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.exit(0 if result["ok"] else 1)
    for src, dst, data, mode, expected in rows:
        if dst.exists() and dst.read_bytes() == data and (dst.stat().st_mode & 0o111) == (mode & 0o111):
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        # Recheck the boundary immediately before writing, after preflight.
        safe(target, str(dst.relative_to(target)))
        if (dst.read_bytes() if dst.exists() else None) != expected:
            raise ValueError("Target changed after preflight: " + str(dst))
        with tempfile.NamedTemporaryFile(dir=dst.parent, prefix=".runtime-sync-", delete=False) as handle:
            handle.write(data)
            staged = Path(handle.name)
        staged.chmod(mode)
        os.replace(staged, dst)
        if sha(dst.read_bytes()) != sha(data):
            raise ValueError("Post-copy hash mismatch: " + str(dst))
    result.update(ok=True, synced=drift, drift=[])
    print(json.dumps(result, ensure_ascii=False, indent=2))
except (OSError, ValueError) as exc:
    print(json.dumps({"ok": False, "reason_code": "RUNTIME_SYNC_BLOCKED", "error": str(exc)}))
    sys.exit(2)
' "$ROOT" "$@"
