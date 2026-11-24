#!/usr/bin/env python3
"""Retired 2026-11-23: Aside is no longer a video-team browser.

The browser transport is ``/Users/gnudas/Documents/Codex/video-team-runtime/runtime/scripts/ego_bridge.py``
(ego lite, one TaskSpace per lane). This stub stays only so a stale import or command fails
loudly instead of driving Aside. The original is kept in
``video-team-runtime/_backup/ego_migration_20261123/outside_original/``.
"""
from __future__ import annotations

import json
import sys

VERSION = 'aside_exact_session_v1'  # legacy binding version; ego_bridge refuses it (BROWSER_REBIND_REQUIRED)
RETIRED = ('ASIDE_RETIRED: use python3 /Users/gnudas/Documents/Codex/video-team-runtime/runtime/scripts/'
           'ego_bridge.py (bind --project <p> --lane <lane> --session-url <same URL> --open)')


def _retired(*_args, **_kwargs):
    raise ValueError(RETIRED)


repl = bind = require_project = observe = binding_script = session_identity = _retired


def browser_js(*_args, **_kwargs):
    return 3, '', RETIRED


if __name__ == '__main__':
    print(json.dumps({'ok': False, 'error': RETIRED}))
    sys.exit(3)
