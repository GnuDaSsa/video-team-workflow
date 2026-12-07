#!/usr/bin/env python3
"""Pre-4K approval gate and conservative, reversible intermediate-file cleanup.

Sweep defaults to a read-only plan. Only recognizable versioned media/cache
files are candidates; unknown files, symlinks, sources and the explicit keep
list are protected. Trash movement is NOT reclaimed filesystem free space.
No unlink/rmtree, shell deletion, automatic schedule or production approval.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
from pathlib import Path
import re
import stat
import uuid


def check(checklist):
    if not isinstance(checklist, dict):
        raise ValueError('Checklist must be a JSON object')
    violations = []
    for key in ('proxy_720p_approved', 'audio_final_approved', 'official_terms_verified'):
        if checklist.get(key) is not True:
            violations.append(key)
    hits = checklist.get('forbidden_terms_hits')
    if type(hits) is not int or hits != 0:
        violations.append('forbidden_terms_hits')
    lead = checklist.get('subtitle_rms_min_lead')
    if type(lead) not in (int, float) or not math.isfinite(lead) or lead < 0:
        violations.append('subtitle_rms_min_lead')
    return {'ok': not violations,
            'reason_code': 'PRE_4K_GATE_BLOCKED' if violations else 'PRE_4K_GATE_PASS',
            'violations': violations}


MEDIA_SUFFIXES = {'.mp4', '.mov', '.mkv', '.webm', '.avi', '.wav', '.aiff', '.png', '.jpg', '.jpeg', '.exr'}
VERSION = re.compile(r'(?:^|[_-])v\d+(?:$|[_\-.])', re.I)
PROTECTED_DIRS = {'source', 'sources', 'original', 'originals', 'reference', 'references',
                  'approved', 'final', 'finals', 'preprod'}
PROTECTED_PREFIXES = ('01_sources', '05_images_approved', '07_videos_approved', '09_final')
CACHE_DIRS = {'cache', 'caches', 'blocks', 'intermediate', 'intermediates'}


def _no_symlink(path):
    path = Path(os.path.abspath(os.path.expanduser(str(path))))
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('Symlink paths are not allowed: ' + str(path))
    return path


def _root_path(path):
    # Resolve OS aliases such as macOS /var -> /private/var at the explicitly
    # selected root, but never follow a leaf symlink or descendants in a sweep.
    path = Path(os.path.abspath(os.path.expanduser(str(path))))
    if path.is_symlink():
        raise ValueError('Root must not be a symlink: ' + str(path))
    return path.parent.resolve() / path.name


def _inside(root, value):
    p = Path(value)
    if '..' in p.parts:
        raise ValueError('Parent traversal is not allowed')
    p = _no_symlink(p if p.is_absolute() else root / p)
    if p != root and root not in p.parents:
        raise ValueError('Path escapes sweep root: ' + str(value))
    if not p.exists():
        raise ValueError('Preserved path does not exist: ' + str(value))
    return p


def plan_sweep(root, preserve):
    root = _root_path(root)
    if not root.is_dir() or root in (Path(root.anchor), Path.home()):
        raise ValueError('Use a dedicated existing intermediate directory, not / or HOME')
    if not preserve:
        raise ValueError('Explicit preserve list is required (final 4K, proxy, original sources)')
    kept = [_inside(root, p) for p in preserve]
    kept_inodes = {(p.stat().st_dev, p.stat().st_ino) for p in kept if p.is_file()}
    candidates, skipped = [], []
    for directory, names, files in os.walk(root, followlinks=False):
        names[:] = sorted(n for n in names if not (Path(directory) / n).is_symlink())
        for name in sorted(files):
            path = Path(directory) / name
            rel = path.relative_to(root)
            if path.is_symlink():
                skipped.append({'path': str(rel), 'reason': 'symlink'})
                continue
            st = path.stat()
            if not stat.S_ISREG(st.st_mode):
                continue
            if any(path == p or p in path.parents for p in kept) or (st.st_dev, st.st_ino) in kept_inodes:
                skipped.append({'path': str(rel), 'reason': 'preserved'})
                continue
            parents = [p.lower() for p in rel.parts[:-1]]
            if any(p in PROTECTED_DIRS or p.startswith(PROTECTED_PREFIXES) for p in parents):
                skipped.append({'path': str(rel), 'reason': 'protected_source_or_approved'})
                continue
            versioned = any(VERSION.search(p) or p in CACHE_DIRS for p in [*parents, name.lower()])
            if path.suffix.lower() not in MEDIA_SUFFIXES or not versioned:
                skipped.append({'path': str(rel), 'reason': 'not_known_intermediate'})
                continue
            candidates.append({'path': str(rel), 'size_bytes': st.st_size,
                               'device': st.st_dev, 'inode': st.st_ino, 'mtime_ns': st.st_mtime_ns})
    candidates.sort(key=lambda row: row['path'])
    return {'ok': True, 'root': str(root), 'dry_run': True, 'candidates': candidates,
            'preserve': [str(p.relative_to(root)) for p in kept], 'skipped': skipped,
            'estimated_reclaim_bytes': sum(row['size_bytes'] for row in candidates),
            'moved': [], 'note': 'Logical candidate bytes only; moving to Trash does not free disk space.'}


def sweep(root, preserve, apply=False, trash_root=None):
    plan = plan_sweep(root, preserve)
    if not apply:
        return plan
    root = Path(plan['root'])
    trash = _root_path(trash_root or Path.home() / '.Trash')
    if trash == root or root in trash.parents or trash in root.parents:
        raise ValueError('Sweep root and Trash must be disjoint')
    # Preflight EVERY candidate before moving anything. Never follow a changed
    # symlink or overwrite an existing destination; fail without deleting files.
    for row in plan['candidates']:
        path = _no_symlink(root / row['path'])
        st = path.stat()
        if (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns) != (
                row['device'], row['inode'], row['size_bytes'], row['mtime_ns']):
            raise ValueError('Sweep candidate changed: ' + row['path'])
    plan['dry_run'] = False
    if not plan['candidates']:
        return plan
    batch = trash / ('video-4k-' + dt.datetime.now().strftime('%Y%m%d_%H%M%S_') + uuid.uuid4().hex[:12])
    batch.mkdir(parents=True, exist_ok=False)
    plan['trash_batch'] = str(batch)
    # A journal is also a recovery/restore map if a later rename fails.
    journal = batch / 'sweep-manifest.json'
    journal.write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding='utf-8')
    try:
        for row in plan['candidates']:
            src, dest = _no_symlink(root / row['path']), batch / 'files' / row['path']
            st = src.stat()
            if (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns) != (
                    row['device'], row['inode'], row['size_bytes'], row['mtime_ns']):
                raise ValueError('Sweep candidate changed before move: ' + row['path'])
            dest.parent.mkdir(parents=True, exist_ok=True)
            _no_symlink(dest)
            if dest.exists() or dest.is_symlink():
                raise ValueError('Trash destination exists')
            # rename is reversible and same-volume; EXDEV stops safely rather
            # than silently performing copy+delete on a removable volume.
            os.rename(src, dest)
            plan['moved'].append({'source': str(src), 'destination': str(dest), 'size_bytes': row['size_bytes']})
            journal.write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding='utf-8')
    except (OSError, ValueError) as exc:
        plan.update(ok=False, reason_code='SWEEP_PARTIAL', error=str(exc))
        journal.write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding='utf-8')
    return plan


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    gate = sub.add_parser('check')
    gate.add_argument('--checklist-json', required=True, type=Path)
    clean = sub.add_parser('sweep')
    clean.add_argument('--root', required=True, type=Path)
    clean.add_argument('--keep', action='append', default=[], help='Preserve file/directory, relative to root (repeatable)')
    clean.add_argument('--preserve-json', type=Path, help='JSON array of preserved relative paths')
    modes = clean.add_mutually_exclusive_group()
    modes.add_argument('--dry-run', action='store_true', help='Default: list only')
    modes.add_argument('--apply', action='store_true', help='Explicitly move candidates to ~/.Trash, never delete')
    clean.add_argument('--trash-root', type=Path, help='Override for an isolated test Trash')
    args = parser.parse_args(argv)
    try:
        if args.command == 'check':
            result = check(json.loads(args.checklist_json.read_text(encoding='utf-8')))
        else:
            keep = args.keep
            if args.preserve_json:
                extra = json.loads(args.preserve_json.read_text(encoding='utf-8'))
                if not isinstance(extra, list) or not all(isinstance(p, str) for p in extra):
                    raise ValueError('Preserve JSON must be a path array')
                keep += extra
            result = sweep(args.root, keep, args.apply, args.trash_root)
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        return 0 if result['ok'] else 2
    except (OSError, ValueError, TypeError) as exc:
        code = 'PRE_4K_GATE_BLOCKED' if args.command == 'check' else 'SWEEP_BLOCKED'
        print(json.dumps({'ok': False, 'reason_code': code, 'error': str(exc)}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
