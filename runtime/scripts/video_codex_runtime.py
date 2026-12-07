#!/usr/bin/env python3
"""Sequential video workflow; delegated dispatch is an explicitly approved exception."""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import json
import os
import re
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lane_gates  # shared gate/status-enum/validation logic (P1/P2/P3)
import generation_settings
import mcp_credit_cycles
import media_registry
import model_routing
import video_knowledge_router
import lane_sessions
import preprod

HOME = Path('/Users/gnudas')
RUNTIME = Path('/Users/gnudas/Documents/Codex/video-team-runtime/runtime')
TEMPLATES = Path(__file__).resolve().parents[1] / 'templates'
# Rules (AGENTS.md), session_policy.json and pre-2026-11-10 project symlinks stay on the local disk.
PROJECT_ROOT = HOME / 'Documents' / 'Codex' / 'video-team-runtime'
# 2026-11-13: projects in production live on the internal disk (ACTIVE). 2026-11-12 macOS started
# refusing terminal access to the external SSD (EPERM while still mounted), which killed every
# lane at once. Finished projects are moved to the SSD (ARCHIVE) with `archive`; `unarchive`
# brings one back. Env VIDEO_TEAM_PROJECTS_ROOT keeps its meaning: where `init` creates projects.
PROJECTS_HOME = Path(os.environ.get('VIDEO_TEAM_PROJECTS_ROOT',
                                    str(HOME / 'Documents' / 'Codex' / 'vt-local')))
ARCHIVE_HOME = Path(os.environ.get('VIDEO_TEAM_ARCHIVE_ROOT', '/Volumes/gnudas-ssd/video-team/projects'))


def _listdir_safe(root: Path) -> list[Path]:
    """List a projects root; an unmounted or TCC-blocked SSD (EPERM) must not crash the runtime."""
    try:
        return sorted(root.iterdir()) if root.is_dir() else []
    except OSError:
        return []


def project_dirs() -> list[Path]:
    """Every real project folder: active (local) first, then the SSD archive, then legacy local."""
    found: dict[str, Path] = {}
    for root in (PROJECTS_HOME, ARCHIVE_HOME, PROJECT_ROOT):
        for p in _listdir_safe(root):
            try:
                # runtime-root entries are symlinks to the real copy; count each project once
                if p.is_dir() and not p.is_symlink() and (p / 'state.json').exists():
                    found.setdefault(p.name, p)
            except OSError:
                continue
    return [found[k] for k in sorted(found)]


_TEXT_SUFFIXES = {'.json', '.jsonl', '.md', '.txt', '.csv', '.sh', '.py', '.yaml', '.yml', '.log', '.html'}


def _rewrite_project_paths(project: Path, old: str, new: str) -> dict:
    """Replace the old absolute project prefix in text files and the asset registry."""
    files = 0
    for f in project.rglob('*'):
        try:
            if not f.is_file() or f.is_symlink() or f.suffix.lower() not in _TEXT_SUFFIXES:
                continue
            if f.stat().st_size > 50_000_000:
                continue
            s = f.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            continue
        if old in s:
            f.write_text(s.replace(old, new), encoding='utf-8')
            files += 1
    rows = 0
    db = project / 'asset_registry.sqlite'
    if db.exists():
        import sqlite3
        conn = sqlite3.connect(str(db))
        try:
            for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")') if (r[2] or '').upper() == 'TEXT']
                for col in cols:
                    cur = conn.execute(f'UPDATE "{table}" SET "{col}"=replace("{col}", ?, ?) WHERE instr("{col}", ?) > 0',
                                       (old, new, old))
                    rows += cur.rowcount
            conn.commit()
        finally:
            conn.close()
    return {'text_files': files, 'registry_cells': rows}


def _tree_signature(root: Path) -> tuple[int, int]:
    count = size = 0
    for f in root.rglob('*'):
        if f.is_file() and not f.is_symlink():
            count += 1
            size += f.stat().st_size
    return count, size


def _move_project(src: Path, dest_root: Path, *, force: bool) -> dict:
    """Copy src under dest_root, verify, rewrite paths, relink the runtime root, then drop src."""
    import shutil
    src = src.expanduser()
    if src.is_symlink():
        src = src.resolve()
    if not (src / 'state.json').exists():
        raise SystemExit(f'NOT_A_PROJECT: {src} has no state.json')
    try:
        dest_root.mkdir(parents=True, exist_ok=True)
        list(dest_root.iterdir())
    except OSError as exc:
        raise SystemExit(f'DEST_UNAVAILABLE: {dest_root}: {exc}. If this is the SSD and it is mounted, '
                         'macOS is blocking terminal access; retry after quitting Terminal or rebooting.')
    if not force:
        running = [o['lane'] for o in active_lane_owners(src)]
        if running:
            raise SystemExit(f'PROJECT_BUSY: lanes still running {running}; stop them or pass --force')
    dest = dest_root / src.name
    if dest.exists():
        raise SystemExit(f'DEST_EXISTS: {dest}; refusing to overwrite')
    shutil.copytree(src, dest, symlinks=True)
    sig_src, sig_dest = _tree_signature(src), _tree_signature(dest)
    if sig_src != sig_dest:
        raise SystemExit(f'COPY_MISMATCH: src files/bytes {sig_src} != dest {sig_dest}; '
                         f'source kept, partial copy left at {dest}')
    # state.json may hold an unresolved spelling (e.g. /var vs /private/var); rewrite every spelling,
    # longest first so a shorter prefix never rewrites inside an already-replaced longer one.
    olds = {str(src)}
    with contextlib.suppress(OSError, ValueError, AttributeError):
        olds.add(str(json.loads((src / 'state.json').read_text(encoding='utf-8')).get('project') or src))
    rewrite = {'text_files': 0, 'registry_cells': 0}
    for old in sorted(olds, key=len, reverse=True):
        for k, v in _rewrite_project_paths(dest, old, str(dest)).items():
            rewrite[k] += v
    link = PROJECT_ROOT / src.name
    if link.is_symlink() or not link.exists():
        if link.is_symlink():
            link.unlink()
        link.symlink_to(dest)
    shutil.rmtree(src)
    return {'from': str(src), 'to': str(dest), 'files': sig_dest[0], 'bytes': sig_dest[1],
            'runtime_link': str(link), **rewrite}


EDITS_HOME = HOME / 'Documents' / 'Codex' / 'edits'
EDITS_ARCHIVE = Path(os.environ.get('VIDEO_TEAM_EDITS_ARCHIVE_ROOT', '/Volumes/gnudas-ssd/video-team/edits'))


def _archive_edits(slug: str) -> dict:
    """Move a local edits/<slug> folder to the SSD and leave a symlink in its place."""
    import shutil
    src = EDITS_HOME / slug
    if src.is_symlink() or not src.is_dir():
        return {'edits': f'skipped: {src} is not a local folder'}
    dest = EDITS_ARCHIVE / slug
    if dest.exists():
        raise SystemExit(f'DEST_EXISTS: {dest}; refusing to overwrite')
    shutil.copytree(src, dest, symlinks=True)
    if _tree_signature(src) != _tree_signature(dest):
        raise SystemExit(f'COPY_MISMATCH: edits {src} -> {dest}; source kept')
    shutil.rmtree(src)
    src.symlink_to(dest)
    return {'edits': str(dest)}


def archive_cmd(args) -> None:
    result = _move_project(Path(args.project), ARCHIVE_HOME, force=args.force)
    if args.edits:
        result.update(_archive_edits(args.edits))
    print(json.dumps(result, ensure_ascii=False, indent=2))


def unarchive_cmd(args) -> None:
    print(json.dumps(_move_project(Path(args.project), PROJECTS_HOME, force=args.force),
                     ensure_ascii=False, indent=2))
CODEX = Path('/opt/homebrew/bin/codex')
IMAGE_MAX_PARALLEL = 3
STANDARD_I2V_MODE = 'standard_i2v'
NO_I2V_MODE = 'no_i2v_reference_native'
GENERATION_MODES = (STANDARD_I2V_MODE, NO_I2V_MODE)

LANES = [
    'director',
    'music',
    'planner',
    'image_creator_01',
    'image_creator_02',
    'image_qc',
    'seedance',
    'flow',
    'seedance_qc',
    'package',
]
TEMPLATE_BY_LANE = {
    'flow': 'flow.md',
    'director': 'director.md',
    'music': 'music.md',
    'planner': 'planner.md',
    'image_creator_01': 'image_creator.md',
    'image_creator_02': 'image_creator.md',
    'image_qc': 'image_qc.md',
    'seedance': 'seedance.md',
    'seedance_qc': 'seedance_qc.md',
    'package': 'package.md',
}
ALIASES: dict[str, list[str]] = {}
QUEUES = [
    'intake_queue',
    'music_queue',
    'planning_queue',
    'image_reference_queue',
    'image_retry_queue',
    'image_review_queue',
    'reference_bundle_queue',
    'seedance_block_queue',
    'seedance_review_queue',
    'seedance_retry_queue',
    'package_qc_queue',
    'submission_queue',
    'retry_router_queue',
]


def slugify(s: str) -> str:
    out = ''.join(c.lower() if c.isalnum() else '-' for c in s.strip())
    out = '-'.join(x for x in out.split('-') if x)
    return out[:60] or 'video-project'


def now() -> str:
    return dt.datetime.now().strftime('%Y%m%d_%H%M%S')


def read(p: Path) -> str:
    return p.read_text(encoding='utf-8') if p.exists() else ''


def write_json(p: Path, obj) -> None:
    # tmp + rename: a crash mid-write must never leave a truncated state/status/manifest file
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f'.{p.name}.{os.getpid()}.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    os.replace(tmp, p)


def append_jsonl(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('a', encoding='utf-8') as f:
        f.write(json.dumps(obj, ensure_ascii=False) + '\n')


def run_due_cleanup(project: Path) -> list[dict]:
    """Apply the user-selected 24-hour Trash policy during normal runtime use.

    This is synchronous and bounded; it does not create a scheduler, daemon, or
    agent. Only registry-marked inactive work-area files can be selected.
    """
    project = Path(project).expanduser().resolve()
    if not media_registry.is_v4_project(project):
        return []
    candidates = media_registry.cleanup_candidates(project, older_than_hours=24)
    moved = media_registry.move_candidates_to_trash(project, candidates)
    if moved:
        append_jsonl(project / 'queues' / 'retry_router_queue.jsonl', {
            'ts': dt.datetime.now().isoformat(),
            'event': 'AUTO_TRASH_24H',
            'moved_count': len(moved),
            'asset_ids': [item['asset_id'] for item in moved],
            'trash_emptied': False,
        })
    return moved


def expand_lanes(items: list[str]) -> list[str]:
    expanded: list[str] = []
    for item in items:
        vals = ALIASES.get(item, [item])
        for lane in vals:
            if lane not in LANES:
                raise SystemExit(f'unknown lane {lane}; valid={LANES}; aliases={sorted(ALIASES)}')
            if lane not in expanded:
                expanded.append(lane)
    return expanded


def init_project(args) -> None:
    generation_mode = getattr(args, 'mode', NO_I2V_MODE)
    if generation_mode not in GENERATION_MODES:
        raise SystemExit(f'unknown generation mode {generation_mode}; valid={GENERATION_MODES}')
    generation_provider = getattr(args, 'provider', None) or generation_settings.DEFAULT_GENERATION_PROVIDER
    if generation_provider not in generation_settings.GENERATION_PROVIDERS:
        raise SystemExit(
            f'unknown generation provider {generation_provider}; valid={generation_settings.GENERATION_PROVIDERS}')
    slug = slugify(args.slug or args.brief[:40] or 'video-project')
    PROJECTS_HOME.mkdir(parents=True, exist_ok=True)
    project = PROJECTS_HOME / f'{now()}_{slug}'
    project.mkdir(exist_ok=False)
    link = PROJECT_ROOT / project.name
    if PROJECT_ROOT.is_dir() and PROJECTS_HOME.resolve() != PROJECT_ROOT.resolve() and not link.exists():
        link.symlink_to(project)
    for lane in LANES:
        (project / 'lanes' / lane).mkdir(parents=True, exist_ok=True)
    for q in QUEUES:
        qp = project / 'queues' / f'{q}.jsonl'
        qp.parent.mkdir(parents=True, exist_ok=True)
        qp.touch()
    for sub in ['locks', 'docs']:
        (project / sub).mkdir(parents=True, exist_ok=True)
    (project / 'brief.md').write_text(args.brief.rstrip() + '\n', encoding='utf-8')

    state = {
        'project': str(project),
        'created_at': dt.datetime.now().isoformat(),
        'slug': slug,
        'runtime': 'codex-app-delegated-video-team-sequential',
        'workflow_version': '2026-07-31-sequential-media-v4',
        'generation_mode': generation_mode,
        'generation_provider': generation_provider,
        'media_schema_version': media_registry.MEDIA_SCHEMA_VERSION,
        'project_phase': 'intake',
        'lanes': {lane: {'status': 'PENDING'} for lane in LANES},
        'safety': {
            'public_upload_requires_user_approval': True,
            'contest_submit_requires_user_approval': True,
            'email_send_requires_user_approval': True,
            'personal_info_form_requires_user_approval': True,
            'payment_password_2fa_forbidden': True,
            'permanent_deletion_requires_user_approval': True,
        },
    }
    manifest = {
        'project_id': slug,
        'project_root': str(project),
        'project_phase': 'intake',
        'computer_use_owner': None,
        'sequential_agent_mode': True,
        'generation_mode': generation_mode,
        'generation_provider': generation_provider,
        'visual_generation_strategy': {
            'mode': generation_mode,
            'per_cut_styleframes': generation_mode == STANDARD_I2V_MODE,
            'reference_minimal': generation_mode == NO_I2V_MODE,
            'prompt_heavy': generation_mode == NO_I2V_MODE,
            'new_image_policy': (
                'only_missing_provider_safe_references'
                if generation_mode == NO_I2V_MODE
                else 'one_standalone_source_frame_per_planned_cut'
            ),
        },
        'media_schema_version': media_registry.MEDIA_SCHEMA_VERSION,
        'media_root': str(project / 'media'),
        'asset_registry': str(project / media_registry.REGISTRY_NAME),
        'knowledge_routing': {
            'enabled': True,
            'router_version': video_knowledge_router.ROUTER_VERSION,
            'catalog': str(video_knowledge_router.DEFAULT_WIKI_ROOT / video_knowledge_router.DEFAULT_CATALOG_REL),
            'attributes': str(project / 'lanes' / 'planner' / 'video_attributes.json'),
            'budget_chars': video_knowledge_router.DEFAULT_BUDGET_CHARS,
            'max_selections': video_knowledge_router.DEFAULT_MAX_SELECTIONS,
            'required_before_prompt_attestation': True,
            'full_wiki_auto_read': False,
        },
        'execution_budget': {
            'default_active_lanes': 1,
            'image_generation_workers_max': IMAGE_MAX_PARALLEL,
            'browser_operators_max': 1,
            'parallel_providers_max': 1,
            'detached_monitors_max': 0,
        },
        'model_routing': {
            'policy_version': model_routing.POLICY_VERSION,
            'routes': model_routing.matrix(),
            'seedance_split_phase': True,
            'auto_spawn_next_phase': False,
        },
        'global_rules': {
            'music_first': True,
            'block_map_required': True,
            'seedance_primary': True,
            'default_generation_provider': generation_provider,
            'no_raw_stills_in_final': True,
            'project_wide_lock': False,
            'block_stage_lock': True,
            'submission_requires_user_approval': True,
        },
        'lanes': {lane: {'status': 'PENDING'} for lane in LANES},
        'queues': {q: str(project / 'queues' / f'{q}.jsonl') for q in QUEUES},
        'locks': [],
        'music': {'status': 'NOT_LOCKED', 'music_file': None},
        'cut_list': [],
        'blocks': [],
        'package': {'status': 'NOT_STARTED'},
        'safety': state['safety'],
    }
    write_json(project / 'state.json', state)
    write_json(project / 'manifest.json', manifest)
    generation_settings.initialize_duration_lock(project)
    media_registry.init_registry(project)
    append_jsonl(project / 'queues' / 'intake_queue.jsonl', {
        'ts': dt.datetime.now().isoformat(),
        'event': 'project_created',
        'project': str(project),
        'brief': str(project / 'brief.md'),
        'generation_mode': generation_mode,
        'generation_provider': generation_provider,
    })
    if getattr(args, 'preprod', False):
        import preprod
        preprod.init(project)
        if getattr(args, 'author', ''):
            import claude_author
            claude_author.set_mode(project, args.author, 'init --author ' + args.author)
    print(str(project))


def set_mode(args) -> None:
    """Change future unsubmitted blocks between standard I2V and No-I2V."""
    project = Path(args.project).expanduser().resolve()
    mode = args.mode
    if mode not in GENERATION_MODES:
        raise SystemExit(f'unknown generation mode {mode}; valid={GENERATION_MODES}')
    manifest_path, state_path = project / 'manifest.json', project / 'state.json'
    manifest = json.loads(read(manifest_path) or '{}')
    state = json.loads(read(state_path) or '{}')
    previous = manifest.get('generation_mode', STANDARD_I2V_MODE)
    if previous == mode:
        print(json.dumps({'project': str(project), 'changed': False, 'mode': mode},
                         ensure_ascii=False, indent=2))
        return

    changed_blocks, preserved_submitted = [], []
    for block in manifest.get('blocks') or []:
        submitted = bool(
            block.get('provider_job_id') or block.get('submitted_at')
            or str(block.get('status', '')).upper() in {
                'SUBMITTED', 'IN_QUEUE', 'GENERATING', 'PROCESSING', 'COMPLETED',
            }
        )
        if submitted:
            preserved_submitted.append(block.get('block_id'))
            continue
        block['generation_mode'] = mode
        if mode == NO_I2V_MODE:
            block['source_frame_file'] = None
            block['keyframe_refs'] = []
            block['reference_policy'] = 'minimum_identity_environment_refs_only'
        changed_blocks.append(block.get('block_id'))

    strategy = {
        'mode': mode,
        'per_cut_styleframes': mode == STANDARD_I2V_MODE,
        'reference_minimal': mode == NO_I2V_MODE,
        'prompt_heavy': mode == NO_I2V_MODE,
        'new_image_policy': (
            'only_missing_provider_safe_references'
            if mode == NO_I2V_MODE
            else 'one_standalone_source_frame_per_planned_cut'
        ),
    }
    manifest['generation_mode'] = mode
    manifest['visual_generation_strategy'] = strategy
    manifest['mode_switch'] = {
        'from': previous,
        'to': mode,
        'changed_at': dt.datetime.now().isoformat(),
        'changed_unsubmitted_blocks': changed_blocks,
        'preserved_submitted_blocks': preserved_submitted,
        'existing_media_deleted': False,
    }
    state['generation_mode'] = mode
    state['mode_switch'] = manifest['mode_switch']
    write_json(manifest_path, manifest)
    write_json(state_path, state)
    append_jsonl(project / 'queues' / 'planning_queue.jsonl', {
        'ts': dt.datetime.now().isoformat(),
        'event': 'GENERATION_MODE_CHANGED',
        'from': previous,
        'to': mode,
        'changed_unsubmitted_blocks': changed_blocks,
        'preserved_submitted_blocks': preserved_submitted,
    })
    print(json.dumps({
        'project': str(project),
        'changed': True,
        'from': previous,
        'to': mode,
        'changed_unsubmitted_blocks': changed_blocks,
        'preserved_submitted_blocks': preserved_submitted,
    }, ensure_ascii=False, indent=2))


def set_provider_cmd(args) -> None:
    """Switch a project between dual MCP (`auto_mcp`|`runway_mcp`|`higgsfield_mcp`) and local manual board (`runway_unlimited_manual`)."""
    project = Path(args.project).expanduser().resolve()
    provider = args.provider
    if provider not in generation_settings.GENERATION_PROVIDERS:
        raise SystemExit(
            f'unknown generation provider {provider}; valid={generation_settings.GENERATION_PROVIDERS}')
    manifest_path, state_path = project / 'manifest.json', project / 'state.json'
    manifest = json.loads(read(manifest_path) or '{}')
    state = json.loads(read(state_path) or '{}')
    previous = generation_settings.project_provider(project)
    manifest['generation_provider'] = provider
    manifest.setdefault('global_rules', {})['default_generation_provider'] = provider
    state['generation_provider'] = provider
    write_json(manifest_path, manifest)
    write_json(state_path, state)
    # Keep duration lock aligned: credits (no 15s rule) for MCP; unlimited (15s packing rule) for runway_unlimited_manual.
    lock_path = generation_settings.duration_lock_path(project)
    credit_mode = generation_settings.is_credit_based(project)
    if lock_path.is_file():
        lock = json.loads(read(lock_path) or '{}')
        lock['billing_mode'] = 'credits' if credit_mode else 'unlimited'
        lock['change_policy'] = (generation_settings.CREDIT_CHANGE_POLICY if credit_mode
                                 else generation_settings.CHANGE_POLICY)
        if not credit_mode and lock.get('default_duration_sec') is None and not (lock.get('block_overrides') or {}):
            lock['default_duration_sec'] = generation_settings.DEFAULT_DURATION_SEC
            lock['source'] = 'workflow_default:seedance_15s'
        lock['updated_at'] = dt.datetime.now().astimezone().isoformat(timespec='seconds')
        write_json(lock_path, lock)
    append_jsonl(project / 'queues' / 'planning_queue.jsonl', {
        'ts': dt.datetime.now().isoformat(),
        'event': 'GENERATION_PROVIDER_CHANGED',
        'from': previous,
        'to': provider,
    })
    print(json.dumps({
        'project': str(project),
        'from': previous,
        'to': provider,
        'billing_mode': 'credits' if credit_mode else 'unlimited',
        'rule_15s_active': not credit_mode,
    }, ensure_ascii=False, indent=2))


def _parse_optional_bool(raw: str | None) -> bool | None:
    if raw is None:
        return None
    low = str(raw).strip().lower()
    if low in ('true', '1', 'yes', 'on'):
        return True
    if low in ('false', '0', 'no', 'off'):
        return False
    raise SystemExit(f'INVALID_BOOL: {raw} (use true or false)')


def mcp_cycles_cmd(args) -> None:
    """Manage dual MCP credit reset cycles (Runway MCP + Higgsfield MCP) and priority selection."""
    project = Path(args.project).expanduser().resolve() if getattr(args, 'project', None) else None
    action = args.cycles_action
    if action == 'set':
        credits_val = None
        clear_credits = False
        if getattr(args, 'credits', None) is not None:
            raw_c = str(args.credits).strip().lower()
            if raw_c in ('null', 'none', 'unknown', 'clear'):
                clear_credits = True
            else:
                try:
                    credits_val = float(raw_c)
                except ValueError as exc:
                    raise SystemExit(f'INVALID_CREDITS: {args.credits}') from exc
        try:
            updated = mcp_credit_cycles.update_provider_cycle(
                args.provider,
                project=project,
                runtime_root=PROJECT_ROOT,
                enabled=_parse_optional_bool(getattr(args, 'enabled', None)),
                reset_day=getattr(args, 'reset_day', None),
                clear_reset_day=bool(getattr(args, 'clear_reset_day', False)),
                next_reset_at=getattr(args, 'next_reset_at', None),
                clear_next_reset_at=bool(getattr(args, 'clear_next_reset_at', False)),
                remaining_credits=credits_val,
                clear_remaining_credits=clear_credits,
                min_reserve_credits=getattr(args, 'min_reserve', None),
                status=getattr(args, 'status', None),
                note=getattr(args, 'note', None),
            )
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        decision = mcp_credit_cycles.select_mcp_provider(
            project=project, runtime_root=PROJECT_ROOT, now=getattr(args, 'now', None))
        print(json.dumps({**updated, 'current_routing': decision}, ensure_ascii=False, indent=2))
        return

    preferred = getattr(args, 'provider', None)
    if not preferred and project is not None:
        p_prov = generation_settings.project_provider(project)
        if generation_settings.is_mcp_provider(p_prov):
            preferred = p_prov
    try:
        decision = mcp_credit_cycles.select_mcp_provider(
            project=project,
            runtime_root=PROJECT_ROOT,
            required_credits=float(getattr(args, 'required', 0.0) or 0.0),
            now=getattr(args, 'now', None),
            preferred_provider=preferred or generation_settings.PROVIDER_AUTO_MCP,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    if action == 'show':
        data, sources = mcp_credit_cycles.load_cycles(project=project, runtime_root=PROJECT_ROOT)
        payload = {
            'schema_version': data['schema_version'],
            'global_path': str(mcp_credit_cycles.global_cycles_path(PROJECT_ROOT)),
            'project_path': str(mcp_credit_cycles.project_cycles_path(project)) if project else None,
            'config_sources': sources,
            'providers': data['providers'],
            'routing': decision,
        }
        if getattr(args, 'text', False):
            print(mcp_credit_cycles.format_human_summary(decision))
        else:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    if getattr(args, 'text', False):
        print(mcp_credit_cycles.format_human_summary(decision))
    else:
        print(json.dumps(decision, ensure_ascii=False, indent=2))
    if getattr(args, 'strict', False) and not decision.get('ok'):
        raise SystemExit(2)


def _resolve_record_mcp_provider(project: Path, asset: dict, explicit: str | None) -> str:
    asset_prov = str(asset.get('provider') or '').strip()
    asset_mcp: str | None = None
    for candidate in mcp_credit_cycles.MCP_PROVIDERS:
        if asset_prov == candidate or asset_prov.startswith(f'{candidate}:'):
            asset_mcp = candidate
            break
    if explicit:
        if explicit not in mcp_credit_cycles.MCP_PROVIDERS:
            raise SystemExit(f'INVALID_MCP_PROVIDER: {explicit}; valid={mcp_credit_cycles.MCP_PROVIDERS}')
        if asset_mcp and asset_mcp != explicit:
            raise SystemExit(
                f'MCP_PROVIDER_MISMATCH: --provider {explicit} conflicts with registered asset provider {asset_prov}')
        return explicit
    if asset_mcp:
        return asset_mcp
    proj_prov = generation_settings.project_provider(project)
    if proj_prov in mcp_credit_cycles.MCP_PROVIDERS:
        return proj_prov
    if proj_prov == generation_settings.PROVIDER_AUTO_MCP:
        routing = mcp_credit_cycles.select_mcp_provider(
            project=project, runtime_root=PROJECT_ROOT, preferred_provider=proj_prov)
        if routing.get('selected_provider'):
            return routing['selected_provider']
    raise SystemExit(
        'MCP_PROVIDER_REQUIRED: pass --provider runway_mcp|higgsfield_mcp '
        '(or ingest asset with --provider <runway_mcp|higgsfield_mcp>:<model>)')


def record_mcp_output_cmd(args) -> None:
    """Record a verified Runway MCP / Higgsfield MCP image or video candidate into project state and review queues."""
    project = Path(args.project).expanduser().resolve()
    asset = media_registry.get_asset(project, args.asset_id)
    path = Path(asset['current_path'])
    if not path.is_file() or media_registry.sha256(path) != asset['sha256']:
        raise SystemExit(f'ASSET_FILE_MISSING_OR_HASH_MISMATCH: {args.asset_id}')
    actual_provider = _resolve_record_mcp_provider(project, asset, getattr(args, 'provider', None))
    credits_used = getattr(args, 'credits_used', None)
    remaining_credits = getattr(args, 'remaining_credits', None)
    try:
        credit_update = mcp_credit_cycles.record_credit_usage(
            actual_provider,
            credits_used=credits_used,
            remaining_credits=remaining_credits,
            project=project,
            runtime_root=PROJECT_ROOT,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    ts = dt.datetime.now().astimezone().isoformat(timespec='seconds')
    event_prefix = 'RUNWAY_MCP' if actual_provider == generation_settings.PROVIDER_RUNWAY_MCP else 'HIGGSFIELD_MCP'
    if args.block:
        if asset['kind'] != 'video':
            raise SystemExit(f'EXPECTED_VIDEO_ASSET: {args.asset_id} is {asset["kind"]}')
        if preprod.is_preprod_project(project):
            errors = preprod.verify_shelf(project, args.block)
            if errors:
                raise SystemExit('SHELF_VERIFY_FAILED: ' + '; '.join(errors))
        state_path = project / 'state.json'
        state = json.loads(read(state_path) or '{}')
        jobs = list(state.get('provider_jobs') or [])
        entry = {
            'block_id': args.block,
            'provider': actual_provider,
            'model': args.model,
            'job_id': args.job_id or None,
            'asset_id': args.asset_id,
            'path': str(path),
            'sha256': asset['sha256'],
            'downloaded': True,
            'recorded_at': ts,
        }
        if credits_used is not None:
            entry['credits_used'] = credits_used
        if remaining_credits is not None:
            entry['remaining_credits'] = remaining_credits
        elif credit_update is not None:
            entry['remaining_credits'] = credit_update['entry'].get('remaining_credits')
        jobs.append(entry)
        state['provider_jobs'] = jobs
        write_json(state_path, state)
        queue_row = {
            'ts': ts,
            'event': f'{event_prefix}_VIDEO_READY',
            'block_id': args.block,
            'asset_id': args.asset_id,
            'path': str(path),
            'sha256': asset['sha256'],
            'provider': actual_provider,
            'model': args.model,
            'job_id': args.job_id or None,
        }
        if 'credits_used' in entry:
            queue_row['credits_used'] = entry['credits_used']
        if 'remaining_credits' in entry:
            queue_row['remaining_credits'] = entry['remaining_credits']
        append_jsonl(project / 'queues' / 'seedance_review_queue.jsonl', queue_row)
        all_done = False
        if preprod.is_preprod_project(project):
            released = preprod.released_blocks(project)
            produced = lane_sessions.produced_blocks(project)
            waiting = lane_sessions.undownloaded_jobs(project)
            all_done = bool(released) and all(b in produced for b in released) and not waiting
            lane_dir = project / 'lanes' / 'seedance'
            status_obj = json.loads(read(lane_dir / 'status.json') or '{}')
            pending_blocks = [b for b in released if b not in produced]
            status_obj.update({
                'lane': 'seedance',
                'status': 'DONE' if all_done else 'READY_FOR_PRODUCTION',
                'dispatch_phase': 'production',
                'provider': actual_provider,
                'model': args.model,
                'produced_blocks': sorted(produced),
                'pending_blocks': pending_blocks,
                'updated_at': ts,
                'provider_jobs': jobs,
            })
            write_json(lane_dir / 'status.json', status_obj)
            update_manifest_lane(project, 'seedance', status_obj)
        print(json.dumps({
            'ok': True, 'kind': 'video', 'block_id': args.block,
            'provider': actual_provider, 'asset_id': args.asset_id,
            'all_released_done': all_done, 'entry': entry,
            'credit_update': credit_update,
        }, ensure_ascii=False, indent=2))
        return
    if asset['kind'] != 'image':
        raise SystemExit(f'EXPECTED_IMAGE_ASSET: {args.asset_id} is {asset["kind"]}')
    img_row = {
        'ts': ts,
        'event': f'{event_prefix}_IMAGE_READY',
        'ref_id': args.ref,
        'asset_id': args.asset_id,
        'path': str(path),
        'sha256': asset['sha256'],
        'provider': actual_provider,
        'model': args.model,
        'job_id': args.job_id or None,
    }
    if credits_used is not None:
        img_row['credits_used'] = credits_used
    if remaining_credits is not None:
        img_row['remaining_credits'] = remaining_credits
    elif credit_update is not None:
        img_row['remaining_credits'] = credit_update['entry'].get('remaining_credits')
    append_jsonl(project / 'queues' / 'image_review_queue.jsonl', img_row)
    print(json.dumps({
        'ok': True, 'kind': 'image', 'ref_id': args.ref,
        'asset_id': args.asset_id, 'provider': actual_provider, 'model': args.model,
        'credits_used': img_row.get('credits_used'),
        'remaining_credits': img_row.get('remaining_credits'),
        'credit_update': credit_update,
    }, ensure_ascii=False, indent=2))


def build_manual_board(project: Path, *, blocks: list[str] | None = None, output: Path | None = None) -> dict:
    """Generate a local-only HTML preparation board for `runway_unlimited_manual` (web automation 0%).

    Provides 1-click English prompt copy buttons, exact Runway settings (model/ratio/duration/audio/
    Relaxed Mode), ordered reference PNG file paths + folder paths, and pre-checked prompt_lint notes.
    Never opens or controls any browser.
    """
    import html as _html
    project = Path(project).expanduser().resolve()
    if not preprod.is_preprod_project(project):
        raise SystemExit('MANUAL_BOARD_NEEDS_PREPROD_PROJECT')
    released = preprod.released_blocks(project)
    if not released:
        raise SystemExit('SHELF_NOT_RELEASED: release P4 shelf blocks before building the manual board')
    target_blocks = list(blocks) if blocks else released
    unknown = [b for b in target_blocks if b not in released]
    if unknown:
        raise SystemExit(f'BLOCKS_NOT_RELEASED: {unknown}')

    done = lane_sessions.produced_blocks(project)
    cards = []
    ref_dirs: set[str] = set()
    all_lint: dict[str, list[dict]] = {}
    for bid in target_blocks:
        errs = preprod.verify_shelf(project, bid)
        if errs:
            raise SystemExit(f'SHELF_VERIFY_FAILED ({bid}): ' + '; '.join(errs))
        sdir = preprod.shelf_dir(project, bid)
        prompt_text = (sdir / 'prompt.txt').read_text(encoding='utf-8')
        settings = json.loads((sdir / 'settings.json').read_text(encoding='utf-8'))
        refs_doc = json.loads((sdir / 'refs.json').read_text(encoding='utf-8'))
        refs = refs_doc.get('references') or []
        for r in refs:
            p = r.get('path')
            if p:
                ref_dirs.add(str(Path(p).parent))
        warnings = preprod.lint_warnings(project, 'shelf', bid)
        all_lint[bid] = warnings
        cards.append({
            'block_id': bid,
            'done': bid in done,
            'settings': settings,
            'refs': refs,
            'prompt': prompt_text,
            'prompt_chars': len(prompt_text),
            'lint_warnings': warnings,
        })

    board_path = Path(output).expanduser().resolve() if output else (project / 'lanes' / 'seedance' / 'manual_board.html')
    board_path.parent.mkdir(parents=True, exist_ok=True)

    card_html_parts = []
    for c in cards:
        bid = _html.escape(c['block_id'])
        s = c['settings']
        status_badge = '<span class="badge done">RECORDED</span>' if c['done'] else '<span class="badge pending">PENDING</span>'
        lint_badge = (
            f'<span class="badge warn">prompt_lint {len(c["lint_warnings"])}건 확인</span>'
            if c['lint_warnings'] else '<span class="badge ok">prompt_lint CLEAN</span>'
        )
        ref_rows_html = []
        for r in c['refs']:
            tok = _html.escape(str(r.get('token') or ''))
            role = _html.escape(str(r.get('role') or ''))
            rpath = _html.escape(str(r.get('path') or ''))
            rname = _html.escape(Path(str(r.get('path') or '')).name)
            ref_rows_html.append(
                f'<li><code>{tok}</code> ({role}) — <strong>{rname}</strong><br><code class="path">{rpath}</code></li>'
            )
        model_esc = _html.escape(str(s.get('model') or 'Seedance 2.5'))
        ingest_cmd = _html.escape(
            f'python3 /Users/gnudas/Documents/Codex/video-team-runtime/runtime/scripts/media_registry.py ingest '
            f'--project {project} --file <다운로드.mp4> --kind video --state candidate '
            f'--work-item-id {c["block_id"]} --origin-lane seedance '
            f'--provider runway_unlimited_manual:{s.get("model") or "Seedance-2.5"}'
        )
        rec_cmd = _html.escape(
            f'video-codex-runtime record-manual-output --project {project} '
            f'--block {c["block_id"]} --model "{s.get("model") or "Seedance 2.5"}" --asset-id <AST_ID>'
        )
        card_html_parts.append(f'''
<section class="card" id="block-{bid}">
  <div class="card-head">
    <h2>{bid} {status_badge} {lint_badge}</h2>
    <button class="copy-btn" data-target="prompt-{bid}">영문 프롬프트 원클릭 복사 ({c["prompt_chars"]}자)</button>
  </div>
  <div class="settings">
    <span><strong>Mode:</strong> Relaxed Mode (Unlimited · 수동)</span>
    <span><strong>Model:</strong> {model_esc}</span>
    <span><strong>Duration:</strong> {_html.escape(str(s.get("duration_sec")))}s (15초 룰)</span>
    <span><strong>Ratio:</strong> {_html.escape(str(s.get("aspect_ratio")))}</span>
    <span><strong>Resolution:</strong> {_html.escape(str(s.get("resolution")))}</span>
    <span><strong>Audio:</strong> {_html.escape(str(s.get("audio")))}</span>
  </div>
  <h3>참조 이미지 (업로드 순서대로)</h3>
  <ol class="refs">{''.join(ref_rows_html) or '<li>참조 없음</li>'}</ol>
  <h3>영문 프롬프트 (수정 금지 · 그대로 붙여넣기)</h3>
  <textarea id="prompt-{bid}" readonly rows="10">{_html.escape(c["prompt"])}</textarea>
  <details><summary>다운로드 후 등록 명령 (ingest → record-manual-output)</summary>
    <pre>{ingest_cmd}\n{rec_cmd}</pre>
  </details>
</section>''')

    dirs_html = ''.join(f'<li><code>{_html.escape(d)}</code></li>' for d in sorted(ref_dirs))
    html_doc = f'''<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<title>Runway Unlimited 수동 준비 보드 — {_html.escape(project.name)}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, sans-serif; max-width: 1040px; margin: 24px auto; padding: 0 16px; background: #0f1115; color: #e8ecf1; }}
  .banner {{ background: #18202c; border: 1px solid #30425c; border-radius: 10px; padding: 14px 18px; margin-bottom: 18px; }}
  .card {{ background: #171a21; border: 1px solid #2b3140; border-radius: 12px; padding: 18px; margin-bottom: 18px; }}
  .card-head {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }}
  .settings {{ display: flex; flex-wrap: wrap; gap: 12px; margin: 10px 0; font-size: 13px; color: #b9c5d6; }}
  .badge {{ font-size: 11px; padding: 2px 8px; border-radius: 999px; margin-left: 6px; vertical-align: middle; }}
  .badge.pending {{ background: #3b2f12; color: #f6c453; }}
  .badge.done {{ background: #123826; color: #5ce09e; }}
  .badge.ok {{ background: #133042; color: #6bc6ff; }}
  .badge.warn {{ background: #4a2318; color: #ff8c6b; }}
  .copy-btn {{ background: #2d6cdf; color: #fff; border: 0; border-radius: 8px; padding: 8px 14px; font-weight: 600; cursor: pointer; }}
  .copy-btn:hover {{ background: #3b7cf0; }}
  textarea {{ width: 100%; background: #0c0e12; color: #e8ecf1; border: 1px solid #2c3444; border-radius: 8px; padding: 10px; font-family: ui-monospace, SFMono-Regular, monospace; font-size: 12px; box-sizing: border-box; }}
  code.path {{ font-size: 11px; color: #8da2bf; }}
  pre {{ background: #0c0e12; padding: 10px; border-radius: 8px; overflow-x: auto; font-size: 12px; }}
</style>
</head>
<body>
  <div class="banner">
    <h1>Runway Unlimited 로컬 수동 준비 보드 (웹 자동화 0%)</h1>
    <p><strong>프로젝트:</strong> <code>{_html.escape(str(project))}</code></p>
    <p><strong>약관 준수 수칙:</strong> 1인 · 1기기 · 일반 브라우저 단일 탭 · 직렬 실행 · Relaxed Mode · 15초 룰 준수. 에이전트는 브라우저를 열거나 클릭·업로드하지 않습니다.</p>
    <p><strong>참조 PNG 폴더:</strong></p>
    <ul>{dirs_html or '<li>(참조 폴더 없음)</li>'}</ul>
  </div>
  {''.join(card_html_parts)}
<script>
document.querySelectorAll('.copy-btn').forEach(btn => {{
  btn.addEventListener('click', async () => {{
    const el = document.getElementById(btn.dataset.target);
    if (!el) return;
    await navigator.clipboard.writeText(el.value);
    const orig = btn.textContent;
    btn.textContent = '복사 완료!';
    setTimeout(() => btn.textContent = orig, 1500);
  }});
}});
</script>
</body>
</html>
'''
    board_path.write_text(html_doc, encoding='utf-8')
    return {
        'ok': True,
        'provider': generation_settings.PROVIDER_RUNWAY_UNLIMITED_MANUAL,
        'web_automation': False,
        'board_html': str(board_path),
        'ref_dirs': sorted(ref_dirs),
        'blocks': target_blocks,
        'pending_blocks': [b for b in target_blocks if b not in done],
        'lint_warning_counts': {b: len(w) for b, w in all_lint.items()},
    }


def manual_board_cmd(args) -> None:
    project = Path(args.project).expanduser().resolve()
    out_path = Path(args.output).expanduser().resolve() if getattr(args, 'output', None) else None
    result = build_manual_board(project, blocks=getattr(args, 'blocks', None), output=out_path)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def record_manual_output_cmd(args) -> None:
    """Record a manually downloaded Runway Unlimited video candidate into state and review queues."""
    project = Path(args.project).expanduser().resolve()
    asset = media_registry.get_asset(project, args.asset_id)
    path = Path(asset['current_path'])
    if not path.is_file() or media_registry.sha256(path) != asset['sha256']:
        raise SystemExit(f'ASSET_FILE_MISSING_OR_HASH_MISMATCH: {args.asset_id}')
    if asset['kind'] != 'video':
        raise SystemExit(f'EXPECTED_VIDEO_ASSET: {args.asset_id} is {asset["kind"]}')
    if preprod.is_preprod_project(project):
        errors = preprod.verify_shelf(project, args.block)
        if errors:
            raise SystemExit('SHELF_VERIFY_FAILED: ' + '; '.join(errors))
    ts = dt.datetime.now().astimezone().isoformat(timespec='seconds')
    state_path = project / 'state.json'
    state = json.loads(read(state_path) or '{}')
    jobs = list(state.get('provider_jobs') or [])
    entry = {
        'block_id': args.block,
        'provider': generation_settings.PROVIDER_RUNWAY_UNLIMITED_MANUAL,
        'model': args.model,
        'asset_id': args.asset_id,
        'path': str(path),
        'sha256': asset['sha256'],
        'downloaded': True,
        'manual_web_automation_zero': True,
        'recorded_at': ts,
    }
    jobs.append(entry)
    state['provider_jobs'] = jobs
    write_json(state_path, state)
    append_jsonl(project / 'queues' / 'seedance_review_queue.jsonl', {
        'ts': ts,
        'event': 'RUNWAY_UNLIMITED_MANUAL_VIDEO_READY',
        'block_id': args.block,
        'asset_id': args.asset_id,
        'path': str(path),
        'sha256': asset['sha256'],
        'provider': generation_settings.PROVIDER_RUNWAY_UNLIMITED_MANUAL,
        'model': args.model,
    })
    all_done = False
    if preprod.is_preprod_project(project):
        released = preprod.released_blocks(project)
        produced = lane_sessions.produced_blocks(project)
        waiting = lane_sessions.undownloaded_jobs(project)
        all_done = bool(released) and all(b in produced for b in released) and not waiting
        lane_dir = project / 'lanes' / 'seedance'
        status_obj = json.loads(read(lane_dir / 'status.json') or '{}')
        status_obj.update({
            'lane': 'seedance',
            'status': 'DONE' if all_done else 'READY_FOR_PRODUCTION',
            'dispatch_phase': 'production',
            'provider': generation_settings.PROVIDER_RUNWAY_UNLIMITED_MANUAL,
            'model': args.model,
            'produced_blocks': sorted(produced),
            'pending_blocks': [b for b in released if b not in produced],
            'updated_at': ts,
            'provider_jobs': jobs,
        })
        write_json(lane_dir / 'status.json', status_obj)
        update_manifest_lane(project, 'seedance', status_obj)
    print(json.dumps({
        'ok': True, 'kind': 'video', 'block_id': args.block,
        'provider': generation_settings.PROVIDER_RUNWAY_UNLIMITED_MANUAL,
        'asset_id': args.asset_id, 'all_released_done': all_done, 'entry': entry,
    }, ensure_ascii=False, indent=2))


def seedance_phase(project: Path, requested: str = 'auto') -> str:
    """Resolve one sequential Seedance owner phase without starting anything."""
    if requested in {'prompting', 'production'}:
        return requested
    if requested != 'auto':
        raise SystemExit('seedance phase must be auto|prompting|production')
    status = json.loads(read(project / 'lanes' / 'seedance' / 'status.json') or '{}')
    if preprod.is_preprod_project(project):
        released = preprod.released_blocks(project)
        if released and (lane_sessions.production_batch(project, released)[0]
                         or lane_sessions.undownloaded_jobs(project)):
            return 'production'
    normalized = str(status.get('status') or '').upper()
    phase = str(status.get('phase') or '').lower()
    if normalized == 'READY_FOR_PRODUCTION' or phase in {
            'prompting_complete', 'ready_for_production', 'production'}:
        return 'production'
    recovery = json.loads(
        read(project / 'lanes' / 'seedance' / 'recovery_state.json') or '{}')
    if str(recovery.get('status') or '').upper() in {
            'RECOVERING', 'USER_ACTION_REQUIRED', 'ACTIVE'}:
        return 'production'
    if lane_gates._seedance_resume_needed(project):
        return 'production'
    return 'prompting'


def image_phase(project: Path, requested: str = 'auto') -> str | None:
    """Image lanes: `production` (GUI route, reaches ego lite/Runway) once every P3 prompt exists and
    images are not locked; `None` (authoring route) while prompts are still being written."""
    if requested == 'production':
        return 'production'
    if requested == 'prompting' or not preprod.is_preprod_project(project):
        return None
    plan = preprod.image_plan(project)
    if not plan.get('references') or preprod.lock_state(project, 'images')['state'] == 'LOCKED':
        return None
    authoring_left = [e for e in preprod.validate_images(project)
                      if not ('_not_generated_or_not_approved' in e or '_asset_not_' in e)]
    return None if authoring_left else 'production'


def lane_phase(project: Path, lane: str, requested: str = 'auto') -> str | None:
    if lane == 'seedance':
        return seedance_phase(project, requested)
    if lane.startswith('image_creator_'):
        return image_phase(project, requested)
    if requested != 'auto':
        raise SystemExit('--phase is valid only for seedance and image_creator_* lanes')
    return None


def _attested_seedance_packs(project: Path) -> list[str]:
    rows = []
    for path in sorted((project / 'lanes' / 'seedance' / 'prompts').glob('*_attestation.json')):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except Exception:
            continue
        if data.get('verdict') == 'ATTESTED' and not data.get('errors'):
            pack = Path(str(data.get('pack') or ''))
            if pack.is_file():
                rows.append(str(path))
    return rows


def _seedance_phase_contract(project: Path, phase: str, route: dict) -> str:
    if phase == 'prompting':
        return f"""
# MODEL/PHASE CONTRACT — Seedance prompting only

- This foreground owner is `{route['model'] or 'inherit_session'}` with `{route['reasoning_effort'] or 'session-selected'}` reasoning.
- Author, validate, and attest the complete eligible Seedance prompt shelf. Do not open or
  control ego lite/Runway (or any browser), do not invoke Computer Use, and do not click Generate.
- When at least one package has a current `ATTESTED` receipt, finish with
  `status=READY_FOR_PRODUCTION`, `phase=prompting_complete`, and list the attestation paths in
  `{project / 'lanes' / 'seedance' / 'prompting_handoff.json'}`.
- Return the local handoff to the original session executor. Do not spawn a production owner.
"""
    provider = generation_settings.project_provider(project)
    if provider == generation_settings.PROVIDER_RUNWAY_UNLIMITED_MANUAL:
        return f"""
# MODEL/PHASE CONTRACT — Video production (Runway Unlimited Local Manual Board · web automation 0%)

- This foreground owner is `{route['model'] or 'inherit_session'}` with `{route['reasoning_effort'] or 'session-selected'}` reasoning.
- Provider route is `runway_unlimited_manual` (**web automation 0%** · 15-second Unlimited packing rule applies).
- NEVER open, click, upload to, poll, or drive Runway web UI via ego lite, Aside, Chrome, Safari, Computer Use, or `produce`.
- Run `video-codex-runtime manual-board --project {project}` to generate the verified HTML preparation board (`lanes/seedance/manual_board.html` with 1-click prompt copy, exact settings, and reference PNG paths) and hand it to the owner.
- Owner manually uploads/generates/downloads in a regular browser (Relaxed Mode, 1 person · 1 device · single tab · serial).
- After owner downloads each clip, verify via `ffprobe`, ingest via `media_registry.py --provider runway_unlimited_manual:<model>`, and record via `video-codex-runtime record-manual-output --project {project} --block <B> --model <model> --asset-id <AST_...>`.
"""
    routing = mcp_credit_cycles.select_mcp_provider(
        project=project, runtime_root=PROJECT_ROOT, preferred_provider=provider)
    selected = routing.get('selected_provider') or provider
    fallback = routing.get('fallback_provider') or 'none'
    return f"""
# MODEL/PHASE CONTRACT — Video production (Dual MCP: {provider})

- This foreground owner is `{route['model'] or 'inherit_session'}` with `{route['reasoning_effort'] or 'session-selected'}` reasoning.
- Provider route is `{provider}` (active MCP: `{selected}`, fallback MCP: `{fallback}`; summary: {routing.get('summary')}).
- Runway MCP (`runwayml`, `https://mcp.runwayml.com/mcp`) and Higgsfield MCP (`higgsfield`, `https://mcp.higgsfield.ai/mcp`) are both credit-based; automated Runway browser paths are prohibited.
- Focus 100% on shot quality: use only current `ATTESTED` / released shelf prompts (`preprod shelf-verify`), and never edit or shorten a released prompt.
- Use ONLY the owner-designated model; never run unrequested comparison generations across providers or models.
- Credit-based duration (AGENTS.md §1.4): generate only the scene-optimal locked duration (>= model min, 4s for Seedance 2.5 / MAGI-2 / `runway:*` / `higgsfield:*`, 5s for Seedance 2.0; never pack into 15s).
- If the active MCP runs out of credits on `auto_mcp`, record exhaustion via `mcp-cycles set` and switch to the fallback MCP; if both are exhausted (`MCP_CREDITS_EXHAUSTED`), stop cleanly without unapproved models or paid checkout.
- Download completed videos, verify via `ffprobe`, ingest via `media_registry.py --provider <runway_mcp|higgsfield_mcp>:<model>`, and run `video-codex-runtime record-mcp-output --provider <runway_mcp|higgsfield_mcp> ...`.
- Do NOT open Runway browser, Higgsfield web, Aside, Chrome, Safari, or ego lite for image/video generation.
"""


def _new_tab_recovery_exception(project: Path) -> str:
    """One-off exception: the user approved opening the same session URL in one new tab."""
    state = json.loads(read(project / 'lanes/seedance/recovery_state.json') or '{}')
    answer = state.get('user_answer') or {}
    if state.get('next_action') != 'OPEN_NEW_VISIBLE_TAB_SAME_SESSION_URL' or not answer.get('quote'):
        return ''
    url = (state.get('checkpoint') or {}).get('session_url') or ''
    return (
        f"\n- Recovery exception (user: \"{answer['quote']}\", {answer.get('evidence', '')}): the bound tab is"
        f"\n  unresponsive, so open exactly one new page in this lane's ego space at the recorded session URL {url}."
        "\n  It is the same Runway session, not a new one; never re-Generate accepted cards."
    )


def make_prompt(project: Path, lane: str, phase: str | None = None) -> str:
    shared = read(TEMPLATES / 'shared_lane_contract.md')
    template_name = TEMPLATE_BY_LANE[lane]
    lane_prompt = read(TEMPLATES / template_name)
    if not lane_prompt:
        raise SystemExit(f'missing lane template: {lane} -> {template_name}')
    route = model_routing.resolve(lane, phase)
    phase_contract = (
        _seedance_phase_contract(project, phase, route)
        if lane == 'seedance' else
        f"""
# MODEL ROUTING CONTRACT

- Required owner: `{route['model'] or 'inherit_session'}` with `{route['reasoning_effort'] or 'session-selected'}` reasoning.
- Route purpose: `{route['purpose']}`.
- This is one explicit sequential owner, not permission to spawn another lane or agent.
"""
    )
    return f"""{phase_contract}

---

{shared}

---

{lane_prompt}

---

Project root: {project}
Lane name: {lane}
Lane directory: {project / 'lanes' / lane}

Before doing work, write RUNNING to `{project / 'lanes' / lane / 'status.json'}`.
At finish, write your final result to `{project / 'lanes' / lane / 'result.md'}` and update status.json.
When updating shared files, keep JSON valid and do not erase other lanes' data.
All media input/output for this v4 project belongs under `{project / 'media'}` and
must be registered in `{project / media_registry.REGISTRY_NAME}`. `lanes/` is for
status, prompts, manifests, QC records and logs only; never store media there.
{lane_sessions.result_contract(project, lane)}"""


def pid_running(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def pid_reused(pid: int, pid_path: Path) -> bool:
    """A finished lane's pid file can outlive its process; the OS later hands that pid to an
    unrelated process (seen: cfprefsd, 2026-11-07/08) and every dispatch then reports
    SEQUENTIAL_OWNER_EXISTS forever. The real owner started before its pid file was written."""
    try:
        out = subprocess.run(['ps', '-o', 'lstart=', '-p', str(pid)], capture_output=True, text=True,
                             env={**os.environ, 'LC_ALL': 'C'}, timeout=5).stdout.strip()
        started = time.mktime(time.strptime(out, '%a %b %d %H:%M:%S %Y'))
    except (OSError, ValueError, subprocess.SubprocessError):
        return False  # cannot tell: keep the conservative "still running" answer
    return started > pid_path.stat().st_mtime + 5


def update_manifest_lane(project: Path, lane: str, data: dict) -> None:
    manifest_path = project / 'manifest.json'
    manifest = json.loads(read(manifest_path) or '{}')
    manifest.setdefault('lanes', {}).setdefault(lane, {}).update(data)
    write_json(manifest_path, manifest)


def active_lane_owners(project: Path) -> list[dict]:
    owners = []
    for lane in LANES:
        pid_path = project / 'lanes' / lane / 'pid'
        if not pid_path.is_file():
            continue
        try:
            pid = int(read(pid_path).strip())
        except (TypeError, ValueError):
            continue
        if pid_running(pid) and not pid_reused(pid, pid_path):
            status = json.loads(read(project / 'lanes' / lane / 'status.json') or '{}')
            route = json.loads(read(project / 'lanes' / lane / 'model_route.json') or '{}')
            owners.append({
                'lane': lane, 'pid': pid,
                'phase': status.get('dispatch_phase') or status.get('phase') or 'lane',
                'route_key': route.get('route_key'),
                'model': status.get('model'),
            })
    return owners


def codex_exec_inner(project: Path, prompt_path: Path, result_path: Path, route: dict) -> str:
    """One fresh lane session. No model in the route = the user's own Codex default.
    `--json` makes run*.log a JSONL event stream the phone console can show live."""
    model = ''
    if route['model']:
        effort_config = 'model_reasoning_effort=' + json.dumps(route['reasoning_effort'])
        model = f"-m {shlex.quote(route['model'])} -c {shlex.quote(effort_config)} "
    sandbox = ' '.join(shlex.quote(a) for a in lane_sessions.sandbox_args(route['route_key']))
    return (
        f"VIDEO_TEAM_LANE={shlex.quote(route['lane'])} HOME=/Users/gnudas {shlex.quote(str(CODEX))} exec "
        f"--skip-git-repo-check --json {sandbox} "
        f"--output-last-message {shlex.quote(str(result_path))} "
        f"-C {shlex.quote(str(project))} {model}< {shlex.quote(str(prompt_path))}"
    )


DISPATCH_LOCK = Path(os.environ.get('VIDEO_TEAM_DISPATCH_LOCK', str(PROJECT_ROOT / '.dispatch.lock')))


@contextlib.contextmanager
def dispatch_lock():
    """Owner check -> Popen -> pid file is one critical section; two dispatches started together
    used to both pass the owner check."""
    DISPATCH_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(DISPATCH_LOCK, 'a') as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def owner_resource(lane: str, phase: str | None, route_key: str | None = None,
                   provider: str | None = None) -> str:
    """'browser' lanes drive ego lite ONLY for pure non-MCP tools (Suno `music`, Google `flow`);
    'local' lanes run locally or via dual MCP (auto_mcp/runway_mcp/higgsfield_mcp) without occupying
    an ego lite browser slot. Unknown counts as browser (fail-closed)."""
    _ = provider
    key = route_key
    if not key:
        try:
            key = model_routing.route_key(lane, None if phase in (None, 'lane') else phase)
        except ValueError:
            return 'browser'
    return 'browser' if key in lane_sessions.GUI_ROUTES else 'local'


def dispatch(args) -> None:
    with dispatch_lock():
        _dispatch(args)


def _dispatch(args) -> None:
    project = Path(args.project).expanduser().resolve()
    if not (project / 'state.json').exists():
        raise SystemExit(f'not a runtime project: {project}')
    if not CODEX.exists():
        raise SystemExit(f'codex not found: {CODEX}')
    lanes = expand_lanes(args.lanes)
    if len(lanes) != 1:
        raise SystemExit(
            'SEQUENTIAL_DISPATCH_ONLY: dispatch accepts exactly one lane. '
            f'got {lanes}. Run `video-codex-runtime next --project {project}` '
            'and dispatch only the first returned lane.'
        )
    launched = []
    skipped = []
    for lane in lanes:
        # Image generation needs the GUI route (full access): the workspace-write authoring
        # route cannot reach ego lite, so `auto` picks production once prompts exist.
        phase = lane_phase(project, lane, getattr(args, 'phase', 'auto'))
        route = model_routing.resolve(lane, phase)
        approval_token = f'{lane}:{phase or "lane"}'
        standing = lane_sessions.load_policy(PROJECT_ROOT)
        if lane == 'director':
            raise SystemExit('DIRECTOR_STAYS_IN_MAIN_THREAD: the director talks to the user; dispatch the next lane instead')
        if getattr(args, 'approved_spawn', None) != approval_token and not standing:
            raise SystemExit(
                'SPAWN_APPROVAL_REQUIRED: this dispatch creates one Codex lane session. '
                f'After explicit current-conversation approval, retry with '
                f'--approved-spawn {approval_token} (or record a standing session-policy)')
        if getattr(args, 'parallel_browserless', False):
            raise SystemExit('PARALLEL_DISABLED: 2026-10-24 parallel lane sessions froze the 16GB Mac; '
                             'wait for the running owner, then dispatch')
        provider = generation_settings.project_provider(project)
        resource = owner_resource(lane, phase, provider=provider)
        if resource == 'browser' and lane_sessions.hold_active():
            raise SystemExit('PROVIDER_HOLD: a Runway automation/suspension warning stopped every browser lane: '
                             + json.dumps(lane_sessions.hold_active(), ensure_ascii=False)
                             + ' — the user handles it on screen, then `video-codex-runtime hold --clear '
                               '--approval-quote "<user words>"`')
        stack_problem = lane_sessions.browser_stack_problem(route['route_key'], provider=provider)
        if stack_problem:
            raise SystemExit(stack_problem)
        # Machine-wide caps (owner 2026-11-24): up to BROWSER_LANE_CAP browser lanes, each in its own
        # ego lite space, plus LOCAL_LANE_CAP local lane (QC, planning, prompting, MCP). Six sessions froze
        # the 16GB Mac on 2026-10-24, so the total stays bounded. Same project + same lane is one.
        owners = [dict(o, project=str(p), provider=generation_settings.project_provider(p))
                  for p in project_dirs() for o in active_lane_owners(p)]
        cap = lane_sessions.BROWSER_LANE_CAP if resource == 'browser' else lane_sessions.LOCAL_LANE_CAP
        same_lane = [o for o in owners if o['lane'] == lane and o['project'] == str(project)]
        same_kind = [o for o in owners
                     if owner_resource(o['lane'], o.get('phase'), o.get('route_key'),
                                       provider=o.get('provider')) == resource]
        if same_lane or len(same_kind) >= cap:
            raise SystemExit(
                f'SEQUENTIAL_OWNER_EXISTS: {"this project lane is already running" if same_lane else f"{len(same_kind)} {resource} lane owner(s) running"} '
                f'(caps: {lane_sessions.BROWSER_LANE_CAP} browser + {lane_sessions.LOCAL_LANE_CAP} local lane): '
                + json.dumps(same_lane or same_kind, ensure_ascii=False))
        # Hard dispatch gates: single source of truth lives in lane_gates.gate_check
        # so `dispatch`, `gate`, `next`, and lanes doing manual work all apply the
        # SAME judgment. Rail: Director -> Music -> Planner -> Image -> Image QC ->
        # Seedance -> Seedance QC -> Editor -> Package.
        ok, skip_reason = lane_gates.gate_check(project, lane)
        non_bypassable = lane_gates.non_bypassable_reason(project, skip_reason or '')
        if not ok and not non_bypassable and (lane_gates.gate_level(lane) == 'soft' or getattr(args, 'force', False)):
            # Soft gate (new ordering check) or explicit --force: warn, do not block.
            append_jsonl(project / 'queues' / 'retry_router_queue.jsonl', {
                'ts': dt.datetime.now().isoformat(), 'event': 'lane_dispatch_soft_gate_warning',
                'lane': lane, 'reason': skip_reason, 'forced': bool(getattr(args, 'force', False)),
            })
            ok, skip_reason = True, None
        if not ok:
            append_jsonl(project / 'queues' / 'retry_router_queue.jsonl', {
                'ts': dt.datetime.now().isoformat(), 'event': 'lane_dispatch_skipped_by_gate', 'lane': lane, 'reason': skip_reason,
            })
            skipped.append({'lane': lane, 'reason': skip_reason})
            continue

        lane_dir = project / 'lanes' / lane
        lane_dir.mkdir(parents=True, exist_ok=True)
        if lane == 'seedance':
            prompt_path = lane_dir / f'prompt.{phase}.md'
            result_path = lane_dir / f'result.{phase}.md'
            log_path = lane_dir / f'run.{phase}.log'
        else:
            prompt_path = lane_dir / 'prompt.md'
            result_path = lane_dir / 'result.md'
            log_path = lane_dir / 'run.log'
        batch, remaining, harvest = [], [], []
        refill = []
        if lane == 'seedance' and phase == 'production' and preprod.is_preprod_project(project):
            released = preprod.released_blocks(project)
            req = getattr(args, 'blocks', None)
            if req:
                unknown = [b for b in req if b not in released]
                if unknown:
                    raise SystemExit(f'BLOCKS_NOT_RELEASED: {unknown}')
                batch = list(req)
            else:
                done = lane_sessions.produced_blocks(project)
                batch = [b for b in released if b not in done]
            if not batch:
                raise SystemExit('SEEDANCE_NOTHING_LEFT: every released block is generated and downloaded; '
                                 'dispatch seedance_qc')
        elif lane == 'seedance' and phase == 'production':
            attested = _attested_seedance_packs(project)
            recovery = json.loads(read(lane_dir / 'recovery_state.json') or '{}')
            resume = lane_gates._seedance_resume_needed(project)
            if not attested and not recovery and not resume:
                raise SystemExit(
                    'SEEDANCE_PRODUCTION_NOT_READY: no current ATTESTED package, recovery '
                    'checkpoint, or in-flight job. Dispatch --phase prompting first.')
        run_due_cleanup(project)  # only after explicit spawn approval and dispatch gates
        previous = lane_dir / lane_sessions.RESULT_NAME
        if previous.exists():
            previous.replace(lane_dir / (lane_sessions.RESULT_NAME + '.prev'))
        if batch and provider == generation_settings.PROVIDER_RUNWAY_UNLIMITED_MANUAL:
            raise SystemExit(
                'MANUAL_BOARD_ONLY: project uses runway_unlimited_manual (web automation 0%). '
                f'Run `video-codex-runtime manual-board --project {project}` to prepare the local HTML board '
                'for owner manual generation, then record downloaded clips via `record-manual-output`.')
        if batch:
            routing = mcp_credit_cycles.select_mcp_provider(
                project=project, runtime_root=PROJECT_ROOT, preferred_provider=provider)
            if not routing.get('ok'):
                raise SystemExit(f"{routing.get('reason_code')}: {routing.get('summary')}")
            prompt_text = lane_sessions.mcp_production_prompt(
                project, batch, remaining, route, provider=provider, routing=routing)
        else:
            prompt_text = make_prompt(project, lane, phase)
        prompt_path.write_text(prompt_text, encoding='utf-8')
        status = {
            'lane': lane, 'status': 'LAUNCHING',
            'launched_at': dt.datetime.now().isoformat(),
            'dispatch_phase': phase or 'lane',
            'model': route['model'],
            'reasoning_effort': route['reasoning_effort'],
            'model_policy_version': route['policy_version'],
            'approved_spawn': approval_token if getattr(args, 'approved_spawn', None) == approval_token
                              else 'standing:' + standing.get('recorded_at', ''),
            'blocks': batch or refill,
            'harvest': harvest,
        }
        write_json(lane_dir / 'model_route.json', {
            **route,
            'approved_spawn': approval_token,
            'selected_at': status['launched_at'],
            'codex_app_label': (
                f"[model-route] {route['model']} {route['reasoning_effort']} "
                f"| {lane}:{phase or 'lane'}"),
        })
        # provider_jobs is the Runway job ledger (harvest reads it); a new session must not erase it
        prev_jobs = (json.loads(read(lane_dir / 'status.json') or '{}') or {}).get('provider_jobs')
        if prev_jobs:
            status['provider_jobs'] = prev_jobs
        write_json(lane_dir / 'status.json', status)
        update_manifest_lane(project, lane, status)

        inner = codex_exec_inner(project, prompt_path, result_path, route)
        # /usr/bin/script gives Codex/non-Codex lane commands a pseudo-tty and records transcript.
        cmd = ['/usr/bin/script', '-q', str(log_path), '/bin/zsh', '-lc', inner]
        out = open(lane_dir / 'supervisor.out', 'ab', buffering=0)
        err = open(lane_dir / 'supervisor.err', 'ab', buffering=0)
        proc = subprocess.Popen(cmd, cwd=str(project), stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                start_new_session=True)  # script needs a non-socket stdin
        (lane_dir / 'pid').write_text(str(proc.pid) + '\n', encoding='utf-8')
        status.update({'status': 'RUNNING', 'pid': proc.pid, 'log': str(log_path), 'prompt': str(prompt_path), 'result': str(result_path)})
        write_json(lane_dir / 'status.json', status)
        update_manifest_lane(project, lane, status)
        append_jsonl(project / 'queues' / 'retry_router_queue.jsonl', {
            'ts': dt.datetime.now().isoformat(),
            'event': 'lane_dispatched',
            'lane': lane,
            'pid': proc.pid,
            'phase': phase or 'lane',
            'model': route['model'],
            'reasoning_effort': route['reasoning_effort'],
            'model_policy_version': route['policy_version'],
            'approved_spawn': approval_token,
        })
        launched.append({
            'lane': lane, 'phase': phase or 'lane', 'pid': proc.pid, 'blocks': batch or refill, 'harvest': harvest,
            'wait': f'video-codex-runtime wait --project {project} --lane {lane}',
            'model': route['model'], 'reasoning_effort': route['reasoning_effort'],
            'log': str(log_path), 'result': str(result_path)})
    print(json.dumps({'project': str(project), 'launched': launched, 'skipped': skipped}, ensure_ascii=False, indent=2))


def lane_alive(project: Path, lane: str):
    pid_path = project / 'lanes' / lane / 'pid'
    return lambda pid: pid_running(pid) and not (pid_path.is_file() and pid_reused(pid, pid_path))


def wait_cmd(args) -> None:
    project = Path(args.project).expanduser().resolve()
    print(json.dumps(lane_sessions.wait(project, args.lane, lane_alive(project, args.lane), args.timeout_min),
                     ensure_ascii=False, indent=2))


def hold_cmd(args) -> None:
    if args.clear:
        out = lane_sessions.clear_hold(args.approval_quote or '')
    else:
        out = lane_sessions.hold_active() or {'hold': None}
    print(json.dumps(out, ensure_ascii=False, indent=2))


# Session summaries are Korean prose written by the lane model; these only back up reason_code.
WARNING_RE = re.compile(r'경고|warning|계정 ?정지|이용 ?정지|suspend|captcha|자동 ?클릭|auto-?click|automat', re.I)
BUSY_RE = re.compile(r'In queue|대기|queue|STALL|정체|비활성|회색|흐리|생성 ?중|진행 ?중|Generating|\d+ ?%', re.I)
PRODUCE_EXIT = {'ALL_DOWNLOADED': 0, 'NOT_RELEASED': 0, 'NEEDS_USER': 2, 'UNCLEAR_WARNING': 2, 'PROVIDER_HOLD': 3,
                'TWO_FAILS_STOP': 4, 'SESSION_TIMEOUT': 4, 'SESSION_LOST': 4, 'DISPATCH_REFUSED': 5,
                'MAX_SESSIONS': 6}


def _now() -> dt.datetime:
    return dt.datetime.now()


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _job_clicked(project: Path, block: str) -> dt.datetime | None:
    stamps = [j.get('clicked_at') or j.get('accepted_at') for j in lane_sessions._provider_jobs(project)
              if str(j.get('block_id')) == block and not j.get('downloaded')]
    stamps = [x for x in stamps if x]
    if not stamps:
        return None
    try:
        when = dt.datetime.fromisoformat(max(stamps).replace('Z', '+00:00'))
        return when.astimezone().replace(tzinfo=None) if when.tzinfo else when
    except ValueError:
        return None


def produce(args) -> None:
    """Retired Unlimited browser production loop (owner 2026-12-05: Unlimited removed; dual MCP only)."""
    project = Path(args.project).expanduser().resolve()
    provider = generation_settings.project_provider(project)
    raise SystemExit(
        f'PRODUCE_UNLIMITED_RETIRED: Runway Unlimited browser `produce` loop is retired (project provider={provider}). '
        'All image/video generation uses quality-first dual MCP (`auto_mcp`: Runway MCP `runwayml` + Higgsfield MCP `higgsfield`). '
        'Run `video-codex-runtime mcp-cycles select --project <p>`, verify each shelf with `preprod shelf-verify`, '
        'generate via the selected MCP with the owner-designated model, ingest via `media_registry.py`, '
        'and record via `video-codex-runtime record-mcp-output --provider <runway_mcp|higgsfield_mcp>`.')


def session_policy_cmd(args) -> None:
    if args.show:
        print(json.dumps(lane_sessions.load_policy(PROJECT_ROOT) or {'auto_lane_sessions': False},
                         ensure_ascii=False, indent=2))
        return
    print(json.dumps(lane_sessions.set_policy(PROJECT_ROOT, bool(args.enable), args.approval_quote),
                     ensure_ascii=False, indent=2))


def status(args) -> None:
    project = Path(args.project).expanduser().resolve()
    rows = []
    for lane in LANES:
        lane_dir = project / 'lanes' / lane
        status_path = lane_dir / 'status.json'
        s = json.loads(read(status_path) or '{}')
        pid = None
        if (lane_dir / 'pid').exists():
            try:
                pid = int(read(lane_dir / 'pid').strip())
            except Exception:
                pid = None
        running = pid_running(pid)
        result_path = Path(str(s.get('result') or lane_dir / 'result.md'))
        log_path = Path(str(s.get('log') or lane_dir / 'run.log'))
        result_exists = result_path.exists() and result_path.stat().st_size > 0
        rows.append({
            'lane': lane,
            'status': s.get('status', 'PENDING'),
            'phase': s.get('dispatch_phase') or s.get('phase') or 'lane',
            'model': s.get('model'),
            'reasoning_effort': s.get('reasoning_effort'),
            'model_policy_version': s.get('model_policy_version'),
            'pid': pid,
            'running': running,
            'monitor_pid': None,
            'monitor_running': False,
            'result_exists': result_exists,
            'result': str(result_path),
            'log': str(log_path),
            'model_route': str(lane_dir / 'model_route.json'),
        })
    manifest = json.loads(read(project / 'manifest.json') or '{}')
    print(json.dumps({
        'project': str(project),
        'phase': manifest.get('project_phase'),
        'music': manifest.get('music'),
        'sequential_agent_mode': manifest.get('sequential_agent_mode', True),
        'block_count': len(manifest.get('blocks') or []),
        'active_owners': active_lane_owners(project),
        'lanes': rows,
    }, ensure_ascii=False, indent=2))


def kill(args) -> None:
    project = Path(args.project).expanduser().resolve()
    killed = []
    for lane in expand_lanes(args.lanes):
        lane_dir = project / 'lanes' / lane
        pid_path = lane_dir / 'pid'
        if not pid_path.exists():
            continue
        pid = int(read(pid_path).strip())
        try:
            os.killpg(pid, signal.SIGTERM)
            killed.append({'lane': lane, 'pid': pid})
            status = {'lane': lane, 'status': 'KILLED', 'killed_at': dt.datetime.now().isoformat(), 'pid': pid}
            prev_jobs = (json.loads(read(lane_dir / 'status.json') or '{}') or {}).get('provider_jobs')
            if prev_jobs:
                status['provider_jobs'] = prev_jobs
            write_json(lane_dir / 'status.json', status)
            update_manifest_lane(project, lane, status)
        except Exception as e:
            killed.append({'lane': lane, 'pid': pid, 'error': str(e)})
    print(json.dumps({'killed': killed}, ensure_ascii=False, indent=2))


def workflow(args) -> None:
    print(json.dumps({
        'workflow': 'Sequential Codex-only video team',
        'default_generation_provider': generation_settings.DEFAULT_GENERATION_PROVIDER,
        'generation_providers': {
            generation_settings.PROVIDER_AUTO_MCP: 'default (Track 1): dual MCP reset-cycle priority router (Runway MCP + Higgsfield MCP, soonest reset first with automatic credit-exhaustion fallback, credit-based scene-optimal duration >= model min, owner-designated model only; Runway image P3 and voice/TTS/SFX always use official Runway MCP)',
            generation_settings.PROVIDER_RUNWAY_MCP: 'opt-in pinned: official Runway MCP (runwayml, https://mcp.runwayml.com/mcp, credits; standard for Runway image & voice/TTS/SFX)',
            generation_settings.PROVIDER_HIGGSFIELD_MCP: 'opt-in pinned: official Higgsfield MCP (higgsfield, https://mcp.higgsfield.ai/mcp, credits)',
            generation_settings.PROVIDER_RUNWAY_UNLIMITED_MANUAL: 'opt-in (Track 2): local manual Runway Unlimited preparation board (`manual-board`, web automation 0%, 15s packing rule; P3 images & Runway voice/TTS/SFX still use Runway MCP)',
        },
        'browser_lanes_non_mcp_only': ['music (Suno generate-only)', 'flow (Google Flow opt-in)'],
        'generation_modes': {
            STANDARD_I2V_MODE: 'per-cut source frames followed by I2V',
            NO_I2V_MODE: 'minimum reusable references; no per-cut frames; prompt-heavy native video',
        },
        'mode': 'one current owner, one lane at a time; next selects a responsibility, not a new agent; dispatch is optional and separately approved',
        'serial_order': LANES,
        'aliases': ALIASES,
        'alias_policy': 'no grouped lane aliases in sequential mode',
        'prompt_ownership': {
            'dedicated_prompt_agent': False,
            'image_prompts': 'owning image_creator lane, fixed before workers start',
            'seedance_prompts': 'owning seedance lane, Korean, validated before Runway operation',
        },
        'model_routing': {
            'policy_version': model_routing.POLICY_VERSION,
            'routes': model_routing.matrix(),
            'seedance_phase_handoff': 'same-owner sequential by default; approved new-owner dispatch preferences: prompting(Astra xhigh), production(session-selected)',
            'auto_spawn_next_phase': False,
        },
        'internal_parallel_exceptions': [
            'image generation only: at most three bounded workers inside one image_creator stage',
            'one 15-minute same-task foreground tool wait while a prepared package waits on a full queue',
        ],
        'seedance_recovery': {
            'controller': '/Users/gnudas/.codex/skills/seedance-prompt-en/scripts/runway_ui_helper.py recovery-checkpoint|recovery-record|recovery-resolve',
            'runtime_helper_role': 'compatibility shim only; Seedance skill owns implementation',
            'scope': 'same bound ego space page, exact existing Runway session, exact block and slot',
            'transport_failure_consumes_attachment_attempt': False,
            'premature_terminal_blocked_rejected': True,
            'queue_wake_reused_for_session_errors': False,
        },
        'queues': QUEUES,
        'safety_gates': [
            'public upload/publish', 'contest/government final submission', 'email send',
            'personal-info form submit', 'payment', 'password/2FA', 'permanent deletion',
        ],
    }, ensure_ascii=False, indent=2))


def report(args) -> None:
    """Print a compact human-readable runtime status board."""
    project = Path(args.project).expanduser().resolve()
    manifest = json.loads(read(project / 'manifest.json') or '{}')
    lines = []
    lines.append(f"[Codex Runtime] {project.name}")
    lines.append(f"project: {project}")
    lines.append(f"phase: {manifest.get('project_phase')}")
    provider = generation_settings.project_provider(project)
    lines.append(f"generation_provider: {provider}")
    if generation_settings.is_mcp_provider(provider):
        routing = mcp_credit_cycles.select_mcp_provider(
            project=project, runtime_root=PROJECT_ROOT, preferred_provider=provider)
        lines.append(f"mcp_routing: {routing.get('reason_code')} | selected={routing.get('selected_provider')} | fallback={routing.get('fallback_provider') or 'none'}")
        lines.append(f"mcp_summary: {routing.get('summary')}")
    lines.append(f"generation_mode: {manifest.get('generation_mode', STANDARD_I2V_MODE)}")
    lines.append(f"sequential_agent_mode: {manifest.get('sequential_agent_mode', True)}")
    lines.append("")
    lines.append("lanes:")
    for lane in LANES:
        lane_dir = project / 'lanes' / lane
        st = json.loads(read(lane_dir / 'status.json') or '{}')
        pid = None
        if (lane_dir / 'pid').exists():
            try:
                pid = int(read(lane_dir / 'pid').strip())
            except Exception:
                pid = None
        running = pid_running(pid)
        result_path = Path(str(st.get('result') or lane_dir / 'result.md'))
        result = result_path.exists() and result_path.stat().st_size > 0
        status_txt = st.get('status', 'PENDING')
        icon = '●' if running else ('✓' if result else ('◌' if status_txt in {'PENDING', ''} else '○'))
        model = st.get('model') or '-'
        effort = st.get('reasoning_effort') or '-'
        phase = st.get('dispatch_phase') or st.get('phase') or 'lane'
        lines.append(
            f"- {icon} {lane:17s} status={status_txt} phase={phase} "
            f"model={model}/{effort} running={str(running).lower()} "
            f"pid={pid or '-'} result={'yes' if result else 'no'}")
    lines.append("")
    lines.append("key paths:")
    lines.append(f"- manifest: {project / 'manifest.json'}")
    lines.append(f"- queues:   {project / 'queues'}")
    lines.append(f"- lanes:    {project / 'lanes'}")
    print('\n'.join(lines))


def image_shards_cmd(args) -> None:
    """Prepare immutable work for the CURRENT owner's built-in imagegen; no spawn."""
    project = Path(args.project).expanduser().resolve()
    lane = args.lane
    if not 1 <= args.max_parallel <= IMAGE_MAX_PARALLEL:
        raise SystemExit(f'IMAGE_WORKER_CAP_EXCEEDED: max-parallel must be 1..{IMAGE_MAX_PARALLEL}')
    ok, reason = lane_gates.gate_check(project, lane)
    if not ok:
        raise SystemExit(reason)
    prompt_dir = project / 'lanes' / lane / 'prompts'
    items = []
    for prompt in sorted(prompt_dir.glob('*.prompt.txt')):
        rid = prompt.name[:-len('.prompt.txt')]
        digest = media_registry.sha256(prompt)
        existing = media_registry.latest_asset(project, rid, kind='image', states={'candidate', 'approved', 'selected'}) if media_registry.is_v4_project(project) else None
        if existing and existing.get('prompt_hash') == digest:
            continue
        refs_path = prompt.parent / f'{rid}.refs.json'
        references = []
        if refs_path.exists():
            raw = json.loads(refs_path.read_text())
            if not isinstance(raw, list) or not raw:
                raise SystemExit('IMAGE_REFERENCE_SIDECAR_INVALID: ' + rid)
            for value in raw:
                ref = Path(value).expanduser().resolve()
                asset = media_registry.asset_for_path(project, ref)
                if (not asset or not asset.get('active') or asset.get('state') not in {'approved', 'selected', 'locked'}
                        or not ref.is_file() or media_registry.sha256(ref) != asset.get('sha256')):
                    raise SystemExit('BLOCKED_CHARACTER_SHEET_ATTACHMENT_NOT_VERIFIED: ' + rid)
                references.append({'asset_id': asset['asset_id'], 'path': str(ref), 'sha256': asset['sha256']})
        items.append({'work_item_id': rid, 'prompt_path': str(prompt), 'prompt_sha256': digest,
                      'references': references, 'attachment_verified_by_generator': False})
    size = args.max_parallel
    result = {'status': 'HANDOFF_TO_CURRENT_OWNER_IMAGEGEN', 'generation_started': False,
              'agents_spawned': 0, 'batches': [items[i:i+size] for i in range(0,len(items),size)],
              'next_action': 'Current owner reads Gongnyang/imagegen skills, rechecks immutable hashes, verifies required image attachments, calls built-in image_gen per item, saves/registers real files, then image QC. No codex thread/start or API fallback.'}
    out = project / 'lanes' / lane / 'imagegen_handoff.json'
    write_json(out, result)
    print(json.dumps({**result, 'handoff_path': str(out)}, ensure_ascii=False, indent=2))


def shards_status_cmd(args) -> None:
    """Fan-in: merge shard statuses; when all finished, finalize lane status/result."""
    project = Path(args.project).expanduser().resolve()
    lane = args.lane
    lane_dir = project / 'lanes' / lane
    shards_dir = lane_dir / 'shards'
    rows, all_done, gen_total, fail_total = [], True, 0, 0
    orchestrator = json.loads(read(shards_dir / 'orchestrator.json') or '{}')
    expected_ids = [row.get('shard') for row in orchestrator.get('shards', []) if row.get('shard')]
    if not expected_ids:
        expected_ids = [sp.name.replace('.status.json', '') for sp in sorted(shards_dir.glob('shard_*.status.json'))]
    for shard_id in expected_ids:
        sp = shards_dir / f'{shard_id}.status.json'
        s = json.loads(read(sp) or '{}')
        pid = None
        pidf = shards_dir / f'{shard_id}.pid'
        if pidf.exists():
            try:
                pid = int(read(pidf).strip())
            except Exception:
                pid = None
        running = pid_running(pid)
        done = sp.exists() and s.get('phase') == 'complete'
        all_done &= (done and not running)
        gen_total += int(s.get('generated_count') or 0)
        fail_total += int(s.get('failure_count') or 0)
        rows.append({'shard': shard_id, 'status': s.get('status', 'STARTING'), 'running': running,
                     'generated': s.get('generated_count', 0), 'failed': s.get('failure_count', 0)})
    out = {'project': str(project), 'lane': lane, 'shards': rows,
           'all_done': all_done, 'generated_total': gen_total, 'failure_total': fail_total}
    if all_done and rows:
        final = 'DONE' if gen_total and not fail_total else ('PARTIAL_BLOCKED' if gen_total else 'BLOCKED')
        status = {'lane': lane, 'status': final,
                  'detail': f'sharded fan-in: {len(rows)} shards, generated={gen_total}, failed={fail_total}',
                  'updated_at': dt.datetime.now().isoformat(),
                  'generated_count': gen_total, 'failure_count': fail_total, 'sharded': True}
        write_json(lane_dir / 'status.json', status)
        update_manifest_lane(project, lane, status)
        out['finalized'] = final
    print(json.dumps(out, ensure_ascii=False, indent=2))


def gate_cmd(args) -> None:
    project = Path(args.project).expanduser().resolve()
    out = []
    for lane in expand_lanes(args.lanes):
        ok, reason = lane_gates.gate_check(project, lane)
        out.append({'lane': lane, 'gate_ok': ok, 'reason': reason})
    print(json.dumps({'project': str(project), 'gates': out}, ensure_ascii=False, indent=2))


def _mcp_action_name(provider: str, kind: str) -> str:
    if provider == generation_settings.PROVIDER_HIGGSFIELD_MCP:
        return 'HIGGSFIELD_MCP_IMAGE_PRODUCTION' if kind == 'image' else 'HIGGSFIELD_MCP_VIDEO_PRODUCTION'
    if provider == generation_settings.PROVIDER_RUNWAY_MCP:
        return 'RUNWAY_MCP_IMAGE_PRODUCTION' if kind == 'image' else 'RUNWAY_MCP_VIDEO_PRODUCTION'
    return 'MCP_IMAGE_PRODUCTION' if kind == 'image' else 'MCP_VIDEO_PRODUCTION'


def stage_context(result: dict) -> dict:
    """Small, advisory context for the action actually selected by next.

    Do not rerun gates, inspect creative files, load the wiki, or change routing.
    Commands are templates, not permission to execute them or approve media.
    """
    pre = 'runtime/docs/preprod_voice_and_prompts.md'
    tracks = 'runtime/docs/tracks_mcp_and_manual.md'
    qc = 'runtime/docs/media_qc_and_4k_gates.md'
    execution = result.get('default_execution') or {}
    action = execution.get('action', '')
    routes = result.get('next_dispatch') or []
    # Session routing filters director; use that same first executable lane.
    if action == 'DISPATCH_LANE_SESSION':
        routes = [r for r in routes if r.get('lane') != 'director']
    route = routes[0] if routes else {}
    lane = execution.get('lane') or route.get('lane')
    phase = execution.get('phase') or route.get('phase')
    if not lane and result.get('user_actions_required'):
        lane = result['user_actions_required'][0].get('lane')
    if action in {'ASK_USER', 'LOCK_STAGE', 'DIRECTOR_IN_MAIN_THREAD'} and execution.get('gate'):
        return {'docs': [pre], 'harnesses': []}
    if 'MCP' in action or action == 'RUNWAY_UNLIMITED_MANUAL_BOARD' or (
            lane == 'seedance' and phase == 'production'):
        docs = [tracks]
        if 'IMAGE_PRODUCTION' in action:
            docs.append(pre)
        return {'docs': docs, 'harnesses': []}
    qc_harnesses = {
        'seedance_qc': [
            'python3 runtime/scripts/clip_cadence_check.py <VIDEO> --fps-target 24',
            'python3 runtime/scripts/audio_sync_harness.py check --wav <WAV> --manifest-json <WORDS_JSON>',
        ],
        # No master assembly is added to the rail. The second command is only
        # relevant to a separately requested 4K handoff, as explained in docs.
        'package': [
            'python3 runtime/scripts/media_registry.py audit --project <PROJECT>',
            'python3 runtime/scripts/post_4k_gate.py check --checklist-json <4K_CHECKLIST_JSON>',
        ],
        'image_qc': [
            'python3 runtime/scripts/media_registry.py audit --project <PROJECT>',
        ],
    }
    if lane in qc_harnesses:
        return {'docs': [qc], 'harnesses': qc_harnesses[lane]}
    if lane in {'music', 'flow'}:
        return {'docs': [tracks, pre] if lane == 'music' else [tracks], 'harnesses': []}
    if lane in {'director', 'planner', 'seedance', 'image_creator_01', 'image_creator_02'}:
        return {'docs': [pre], 'harnesses': []}
    unfinished = [s for s in (result.get('preprod') or {}).get('stages', []) if s.get('state') != 'LOCKED']
    return {'docs': [pre if unfinished else qc], 'harnesses': []}


def next_cmd(args) -> None:
    project = Path(args.project).expanduser().resolve()
    result = lane_gates.next_actions(project)
    provider = generation_settings.project_provider(project)
    result['generation_provider'] = provider
    mcp_routing = (
        mcp_credit_cycles.select_mcp_provider(
            project=project, runtime_root=PROJECT_ROOT, preferred_provider=provider)
        if generation_settings.is_mcp_provider(provider) else None
    )
    if mcp_routing is not None:
        result['mcp_routing'] = mcp_routing
    dispatch = []
    for lane in result.get('next_lanes') or []:
        phase = lane_phase(project, lane)
        dispatch.append(model_routing.resolve(lane, phase))
    result['default_execution'] = {
        'action': 'CONTINUE_IN_CURRENT_CONVERSATION',
        'generation_provider': provider,
        'new_owner': False,
        'new_approval_for_role_change': False,
        'automatic_model_switch': False,
        'authoring_model': 'inherit_session',
        'same_owner_authoring_allowed': True,
        'next_roles': [{'lane': row['lane'], 'phase': row['phase'],
                        'preferred_author_model': row['model'],
                        'author_model_preference_only': True,
                        'author_protocol': 'AGENTS.md §1.3'} for row in dispatch],
        'dispatch_note': 'next_dispatch is optional new-owner routing only. Continue prompting and production here with the actual session model; do not spawn or request routine approval.',
    }
    gate = (lane_sessions.user_gate(project, result.get('preprod') or {})
            if preprod.is_preprod_project(project) else None)
    if gate:
        result['default_execution'] = {
            **gate, 'generation_provider': provider,
            'new_owner': False, 'new_approval_for_role_change': False, 'automatic_model_switch': False,
            'dispatch_note': ('Director: ' + ('show the user the listed file(s), ask once, then record their words with the command.'
                                              if gate['action'] == 'ASK_USER' else 'lock this stage, then run next again.')),
        }
    elif lane_sessions.load_policy(PROJECT_ROOT):
        lanes = [row for row in dispatch if row['lane'] != 'director']
        first = lanes[0] if lanes else None
        is_manual_p3 = (first and provider == generation_settings.PROVIDER_RUNWAY_UNLIMITED_MANUAL
                        and preprod.is_preprod_project(project)
                        and first['lane'].startswith('image_creator_') and first['phase'] == 'production')
        is_manual_p5 = (first and provider == generation_settings.PROVIDER_RUNWAY_UNLIMITED_MANUAL
                        and preprod.is_preprod_project(project)
                        and first['lane'] == 'seedance' and first['phase'] == 'production')
        is_mcp_p3 = (first and generation_settings.is_mcp_provider(provider)
                     and preprod.is_preprod_project(project)
                     and first['lane'].startswith('image_creator_') and first['phase'] == 'production')
        is_mcp_p5 = (first and generation_settings.is_mcp_provider(provider)
                     and preprod.is_preprod_project(project)
                     and first['lane'] == 'seedance' and first['phase'] == 'production')
        if is_manual_p3:
            # Owner 2026-12-05 01:08: Runway image (P3) and voice/TTS/SFX ALWAYS use official Runway MCP.
            rw_routing = mcp_credit_cycles.select_mcp_provider(
                project=project, runtime_root=PROJECT_ROOT,
                preferred_provider=generation_settings.PROVIDER_RUNWAY_MCP)
            result['mcp_routing'] = rw_routing
            if not rw_routing.get('ok'):
                rc = rw_routing.get('reason_code') or 'MCP_CREDITS_EXHAUSTED'
                result['default_execution'] = {
                    'action': rc,
                    'generation_provider': provider,
                    'lane': first['lane'],
                    'phase': 'production',
                    'blocked': True,
                    'reason_code': rc,
                    'selected_provider': None,
                    'fallback_provider': None,
                    'mcp_routing': rw_routing,
                    'new_owner': False,
                    'new_approval_for_role_change': False,
                    'automatic_model_switch': False,
                    'commands': [f"video-codex-runtime mcp-cycles show --project {project}"],
                    'dispatch_note': rw_routing.get('summary') or rc,
                }
            else:
                result['default_execution'] = {
                    'action': 'RUNWAY_MCP_IMAGE_PRODUCTION',
                    'generation_provider': provider,
                    'selected_provider': generation_settings.PROVIDER_RUNWAY_MCP,
                    'selected_mcp_server': 'runwayml',
                    'fallback_provider': None,
                    'mcp_routing': rw_routing,
                    'lane': first['lane'],
                    'phase': 'production',
                    'new_owner': False,
                    'new_approval_for_role_change': False,
                    'automatic_model_switch': False,
                    'commands': [
                        f"video-codex-runtime preprod check --project {project} --stage images  # Runway P3 images always use official Runway MCP (runwayml, owner-designated model), ingest via media_registry.py --provider runway_mcp:<model>, record via record-mcp-output --provider runway_mcp, then dispatch image_qc",
                    ],
                    'dispatch_note': (
                        'Runway image (P3) & voice/TTS/SFX always use official Runway MCP (`runwayml`) even on '
                        '`runway_unlimited_manual` projects (owner 2026-12-05 01:08). Generate pending references with '
                        'the owner-designated model only, ingest, record via record-mcp-output --provider runway_mcp, '
                        'then run image_qc.'
                    ),
                }
        elif is_manual_p5:
            released = preprod.released_blocks(project)
            done = lane_sessions.produced_blocks(project)
            pending = [b for b in released if b not in done]
            result['default_execution'] = {
                'action': 'RUNWAY_UNLIMITED_MANUAL_BOARD',
                'generation_provider': provider,
                'web_automation': False,
                'rule_15s_active': True,
                'lane': 'seedance',
                'phase': 'production',
                'released_blocks': released,
                'pending_blocks': pending,
                'new_owner': False,
                'new_approval_for_role_change': False,
                'automatic_model_switch': False,
                'commands': [
                    f"video-codex-runtime manual-board --project {project}",
                    f"video-codex-runtime record-manual-output --project {project} --block <BLOCK> --model <owner_model> --asset-id <AST_ID>  # after owner manually uploads/generates in regular browser Relaxed Mode (15s rule, single tab, serial), downloads+ffprobe, and media_registry.py ingest --provider runway_unlimited_manual:<model>",
                ],
                'dispatch_note': (
                    'Track 2 = runway_unlimited_manual (web automation 0%, 15s packing rule active). '
                    'Run `manual-board` to generate lanes/seedance/manual_board.html (1-click English prompt copy + '
                    'exact settings + reference PNG paths) and hand it to the owner. Owner manually runs Runway '
                    'Relaxed Mode in a regular browser (1 person · 1 device · single tab · serial), downloads clips, '
                    'then ingest via media_registry.py and record via record-manual-output before seedance_qc.'
                ),
            }
        elif (is_mcp_p3 or is_mcp_p5) and mcp_routing and not mcp_routing.get('ok'):
            rc = mcp_routing.get('reason_code') or 'MCP_CREDITS_EXHAUSTED'
            action = 'MCP_CYCLE_CONFIG_REQUIRED' if rc == 'CYCLE_CONFIG_REQUIRED' else rc
            result['default_execution'] = {
                'action': action,
                'generation_provider': provider,
                'lane': first['lane'],
                'phase': 'production',
                'blocked': True,
                'reason_code': rc,
                'selected_provider': None,
                'fallback_provider': None,
                'priority_order': mcp_routing.get('priority_order'),
                'mcp_routing': mcp_routing,
                'new_owner': False,
                'new_approval_for_role_change': False,
                'automatic_model_switch': False,
                'commands': mcp_routing.get('setup_commands') or [
                    f"video-codex-runtime mcp-cycles show --project {project}",
                ],
                'dispatch_note': mcp_routing.get('summary') or rc,
            }
        elif is_mcp_p3 and mcp_routing:
            selected = mcp_routing['selected_provider']
            fallback = mcp_routing.get('fallback_provider')
            meta = mcp_routing.get('selected_meta') or {}
            ref_hint = (
                'media_import_url for source_photos/sheets'
                if selected == generation_settings.PROVIDER_HIGGSFIELD_MCP else
                'approved source_photos/sheets via Runway MCP'
            )
            fb_hint = f'; fallback to {fallback} if credits run out' if fallback else ''
            result['default_execution'] = {
                'action': _mcp_action_name(provider, 'image'),
                'generation_provider': provider,
                'selected_provider': selected,
                'selected_mcp_server': meta.get('mcp_server'),
                'fallback_provider': fallback,
                'fallback_used': bool(mcp_routing.get('fallback_used')),
                'fallback_reason': mcp_routing.get('fallback_reason'),
                'priority_order': mcp_routing.get('priority_order'),
                'mcp_routing': mcp_routing,
                'lane': first['lane'],
                'phase': 'production',
                'new_owner': False,
                'new_approval_for_role_change': False,
                'automatic_model_switch': False,
                'commands': [
                    f"video-codex-runtime preprod check --project {project} --stage images  # generate pending refs via {meta.get('label', selected)} ({meta.get('mcp_server')}, owner-designated image model, {ref_hint}), ingest via media_registry.py --provider {selected}:<model>, record via record-mcp-output --provider {selected}, then dispatch image_qc",
                ],
                'dispatch_note': (
                    f"MCP route = {provider} -> selected {selected} ({meta.get('mcp_server')}, credits{fb_hint}). "
                    f"{mcp_routing.get('summary')} "
                    'Generate pending references with the owner-designated model only (no comparison runs), '
                    'register candidates in media/04_images_candidates_이미지후보/, then run image_qc.'
                ),
            }
        elif is_mcp_p5 and mcp_routing:
            selected = mcp_routing['selected_provider']
            fallback = mcp_routing.get('fallback_provider')
            meta = mcp_routing.get('selected_meta') or {}
            released = preprod.released_blocks(project)
            done = lane_sessions.produced_blocks(project)
            pending = [b for b in released if b not in done]
            verify_cmds = [f"video-codex-runtime preprod shelf-verify --project {project} --block {b}"
                           for b in (pending or released)]
            ref_hint = (
                'media_import_url for refs, '
                if selected == generation_settings.PROVIDER_HIGGSFIELD_MCP else ''
            )
            verify_cmds.append(
                f"video-codex-runtime record-mcp-output --project {project} --block <BLOCK> --provider {selected} --model <owner_model> --asset-id <AST_ID> [--credits-used <N>] [--remaining-credits <N>]  # after {meta.get('label', selected)} generate ({ref_hint}credit-based duration only), download+ffprobe, and media_registry.py ingest")
            fb_hint = f'; automatic fallback to {fallback} if credits run out' if fallback else ''
            result['default_execution'] = {
                'action': _mcp_action_name(provider, 'video'),
                'generation_provider': provider,
                'selected_provider': selected,
                'selected_mcp_server': meta.get('mcp_server'),
                'fallback_provider': fallback,
                'fallback_used': bool(mcp_routing.get('fallback_used')),
                'fallback_reason': mcp_routing.get('fallback_reason'),
                'priority_order': mcp_routing.get('priority_order'),
                'mcp_routing': mcp_routing,
                'lane': 'seedance',
                'phase': 'production',
                'released_blocks': released,
                'pending_blocks': pending,
                'new_owner': False,
                'new_approval_for_role_change': False,
                'automatic_model_switch': False,
                'commands': verify_cmds,
                'dispatch_note': (
                    f"MCP route = {provider} -> selected {selected} ({meta.get('mcp_server')}, credits, quality-first scene-optimal duration{fb_hint}). "
                    f"{mcp_routing.get('summary')} "
                    'Verify each released block with shelf-verify, generate ONLY with the owner-designated model '
                    '(no comparison runs), ingest into media/06_videos_candidates_영상후보/ with media_registry.py, '
                    f'record via record-mcp-output --provider {selected}, then dispatch seedance_qc.'
                ),
            }
        else:
            result['default_execution'] = {
                'action': 'DISPATCH_LANE_SESSION' if lanes else 'DIRECTOR_IN_MAIN_THREAD',
                'generation_provider': provider,
                'new_owner': bool(lanes),
                'new_approval_for_role_change': False,
                'automatic_model_switch': False,
                'commands': [(f"video-codex-runtime dispatch --project {project} --lanes {row['lane']}"
                              + (f" --phase {row['phase']}" if row['phase'] != 'lane' else '')
                              + f" && video-codex-runtime wait --project {project} --lane {row['lane']}")
                             for row in lanes[:1]],
                'dispatch_note': ('Main thread = director. Start the next lane as its own session, wait, read only '
                                  'session_result.json, talk to the user. Do not do lane work in the main thread.'),
            }
    result['next_dispatch'] = dispatch
    result['stage_context'] = stage_context(result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def model_route_cmd(args) -> None:
    project = Path(args.project).expanduser().resolve() if args.project else None
    if args.lane:
        phase = args.phase
        if args.lane == 'seedance' and phase == 'auto':
            if project is None:
                raise SystemExit('--project is required for seedance --phase auto')
            phase = seedance_phase(project, 'auto')
        elif args.lane.startswith('image_creator_'):
            phase = image_phase(project, phase) if project else (None if phase != 'production' else phase)
        elif args.lane != 'seedance':
            phase = None
        print(json.dumps(model_routing.resolve(args.lane, phase), ensure_ascii=False, indent=2))
        return
    print(json.dumps({
        'policy_version': model_routing.POLICY_VERSION,
        'routes': model_routing.matrix(),
    }, ensure_ascii=False, indent=2))


def validate_cmd(args) -> None:
    project = Path(args.project).expanduser().resolve()
    result = lane_gates.validate_project(project)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result['ok']:
        raise SystemExit(1)


def knowledge_select_cmd(args) -> None:
    project = Path(args.project).expanduser().resolve()
    manifest = json.loads(read(project / 'manifest.json') or '{}')
    config = manifest.get('knowledge_routing') or {}
    receipt = video_knowledge_router.select_knowledge(
        project,
        args.block,
        wiki_root=Path(args.wiki_root or video_knowledge_router.DEFAULT_WIKI_ROOT),
        catalog_path=Path(args.catalog or config.get('catalog')) if (args.catalog or config.get('catalog')) else None,
        attributes_path=Path(args.attributes) if args.attributes else None,
        budget_chars=args.budget_chars or int(config.get('budget_chars') or video_knowledge_router.DEFAULT_BUDGET_CHARS),
        max_selections=args.max_selections or int(
            config.get('max_selections') or video_knowledge_router.DEFAULT_MAX_SELECTIONS),
    )
    print(json.dumps({
        'selection_id': receipt['selection_id'],
        'block_id': receipt['block_id'],
        'context': receipt['context'],
        'receipt': receipt['receipt'],
        'context_chars': receipt['context_chars'],
        'selected_ids': [item['id'] for item in receipt['selected']],
        'warnings': receipt['warnings'],
    }, ensure_ascii=False, indent=2))


def lock_duration_cmd(args) -> None:
    project = Path(args.project).expanduser().resolve()
    result = generation_settings.lock_duration(
        project, args.seconds, args.source, block_id=args.block)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == 'author':
        # `video-codex-runtime author set-mode|mode|run ...` → Claude/Codex authoring mode.
        import claude_author
        sys.argv = [sys.argv[0] + ' author'] + sys.argv[2:]
        raise SystemExit(claude_author.main())
    if len(sys.argv) > 1 and sys.argv[1] == 'preprod':
        # `video-codex-runtime preprod <cmd> ...` forwards to the preprod stage tool.
        import preprod
        sys.argv = [sys.argv[0] + ' preprod'] + sys.argv[2:]
        raise SystemExit(preprod.main())
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('init')
    p.add_argument('--slug', default='')
    p.add_argument('--brief', required=True)
    p.add_argument('--mode', choices=GENERATION_MODES, default=NO_I2V_MODE)
    p.add_argument('--provider', choices=generation_settings.GENERATION_PROVIDERS,
                   default=generation_settings.DEFAULT_GENERATION_PROVIDER,
                   help='generation provider route: auto_mcp (default dual MCP), runway_mcp, higgsfield_mcp, or runway_unlimited_manual (local manual board, web automation 0%, 15s rule)')
    p.add_argument('--no-preprod', dest='preprod', action='store_false',
                   help='legacy rail without the fixed preprod/ stages (new projects use preprod by default)')
    p.add_argument('--author', choices=('claude', 'codex'), default='',
                   help='authoring mode chosen by the user; omit to ask at P0')
    p.set_defaults(func=init_project, preprod=True)

    p = sub.add_parser('set-provider', help='switch a project between auto_mcp (default), runway_mcp, higgsfield_mcp, and runway_unlimited_manual')
    p.add_argument('--project', required=True)
    p.add_argument('--provider', choices=generation_settings.GENERATION_PROVIDERS, required=True)
    p.set_defaults(func=set_provider_cmd)

    p = sub.add_parser('manual-board', help='generate local HTML preparation board (1-click copy + ref PNG paths; web automation 0%) for runway_unlimited_manual')
    p.add_argument('--project', required=True)
    p.add_argument('--blocks', nargs='+', default=None, help='optional subset of released block IDs')
    p.add_argument('--output', default='', help='optional output HTML path (default: lanes/seedance/manual_board.html)')
    p.set_defaults(func=manual_board_cmd)

    p = sub.add_parser('record-manual-output', help='record a manually downloaded Runway Unlimited video candidate into state and review queues')
    p.add_argument('--project', required=True)
    p.add_argument('--block', required=True, help='storyboard block ID (video output)')
    p.add_argument('--model', required=True, help='owner-designated Runway model actually used')
    p.add_argument('--asset-id', required=True, help='registered asset_id from media_registry.py ingest')
    p.set_defaults(func=record_manual_output_cmd)

    p = sub.add_parser('mcp-cycles', help='configure, inspect, and test dual MCP reset-cycle priority routing (Runway MCP + Higgsfield MCP)')
    csub = p.add_subparsers(dest='cycles_action', required=True)

    cp = csub.add_parser('show', help='show merged MCP credit reset cycles and current priority routing')
    cp.add_argument('--project', default='', help='optional project path to include project-level override')
    cp.add_argument('--provider', choices=generation_settings.MCP_PROVIDER_ROUTES, default=None,
                    help='optional routing mode override (auto_mcp|runway_mcp|higgsfield_mcp)')
    cp.add_argument('--now', default=None, help='optional ISO8601 timestamp for deterministic evaluation')
    cp.add_argument('--text', action='store_true', help='print compact human-readable summary instead of JSON')
    cp.set_defaults(func=mcp_cycles_cmd)

    cp = csub.add_parser('set', help='update reset cycle / credits / status for runway_mcp or higgsfield_mcp')
    cp.add_argument('--provider', choices=mcp_credit_cycles.MCP_PROVIDERS, required=True)
    cp.add_argument('--project', default='', help='optional project path (writes project override instead of global config)')
    cp.add_argument('--reset-day', type=int, default=None, help='monthly reset day (1..31; short months clamped)')
    cp.add_argument('--clear-reset-day', action='store_true')
    cp.add_argument('--next-reset-at', default=None, help='explicit ISO8601 next reset timestamp (e.g. 2026-12-10T00:00:00+09:00)')
    cp.add_argument('--clear-next-reset-at', action='store_true')
    cp.add_argument('--credits', default=None, help='remaining credits number (>=0) or "unknown"/"null" to clear')
    cp.add_argument('--min-reserve', type=float, default=None, help='minimum reserve credits threshold (default 0)')
    cp.add_argument('--status', choices=mcp_credit_cycles.VALID_STATUSES, default=None)
    cp.add_argument('--enabled', default=None, help='true or false')
    cp.add_argument('--note', default=None, help='optional note')
    cp.add_argument('--now', default=None, help='optional ISO8601 timestamp for current_routing preview')
    cp.set_defaults(func=mcp_cycles_cmd)

    cp = csub.add_parser('select', help='evaluate which MCP provider should run next (with automatic fallback)')
    cp.add_argument('--project', default='', help='optional project path')
    cp.add_argument('--required', type=float, default=0.0, help='required credits for the upcoming generation (default 0 => > reserve)')
    cp.add_argument('--provider', choices=generation_settings.MCP_PROVIDER_ROUTES, default=None,
                    help='optional routing mode override (auto_mcp|runway_mcp|higgsfield_mcp)')
    cp.add_argument('--now', default=None, help='optional ISO8601 timestamp for deterministic testing')
    cp.add_argument('--text', action='store_true', help='print compact human-readable summary instead of JSON')
    cp.add_argument('--strict', action='store_true', help='exit with code 2 when blocked (CYCLE_CONFIG_REQUIRED or MCP_CREDITS_EXHAUSTED)')
    cp.set_defaults(func=mcp_cycles_cmd)

    p = sub.add_parser('record-mcp-output', help='record a verified Runway MCP or Higgsfield MCP image/video candidate into state and review queues')
    p.add_argument('--project', required=True)
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument('--block', help='storyboard block ID (video output)')
    target.add_argument('--ref', help='image reference ID (image output)')
    p.add_argument('--provider', choices=mcp_credit_cycles.MCP_PROVIDERS, default=None,
                   help='actual MCP provider used (runway_mcp or higgsfield_mcp; inferred from asset/project if omitted)')
    p.add_argument('--model', required=True, help='owner-designated MCP model actually used')
    p.add_argument('--asset-id', required=True, help='registered asset_id from media_registry.py ingest')
    p.add_argument('--job-id', default='', help='optional MCP job/request ID')
    p.add_argument('--credits-used', type=float, default=None, help='optional credits spent on this generation (decrements cached balance if known)')
    p.add_argument('--remaining-credits', type=float, default=None, help='optional live remaining credits reported after generation')
    p.set_defaults(func=record_mcp_output_cmd)

    p = sub.add_parser('archive', help='move a finished project from the local disk to the SSD archive (verified copy, paths rewritten)')
    p.add_argument('--project', required=True)
    p.add_argument('--force', action='store_true', help='move even if lanes are still marked running')
    p.add_argument('--edits', default='', help='also move ~/Documents/Codex/edits/<slug> to the SSD')
    p.set_defaults(func=archive_cmd)

    p = sub.add_parser('unarchive', help='bring an archived SSD project back to the local disk to keep producing')
    p.add_argument('--project', required=True)
    p.add_argument('--force', action='store_true')
    p.set_defaults(func=unarchive_cmd)

    p = sub.add_parser('set-mode', help='switch future unsubmitted blocks between standard I2V and No-I2V')
    p.add_argument('--project', required=True)
    p.add_argument('--mode', choices=GENERATION_MODES, required=True)
    p.set_defaults(func=set_mode)

    p = sub.add_parser('dispatch')
    p.add_argument('--project', required=True)
    p.add_argument('--lanes', nargs='+', required=True, help='exactly one lane for dispatch; multi-lane aliases are rejected')
    p.add_argument('--force', action='store_true', help='bypass eligible rail gates with a warning; v4 MEDIA_HARD_GATE is never bypassed')
    p.add_argument('--phase', choices=['auto', 'prompting', 'production'], default='auto',
                   help='seedance and image_creator_*: auto picks production (GUI/ego lite route) when prompts are ready')
    p.add_argument('--approved-spawn',
                   help='exact current-conversation spawn approval token (not needed under a standing session-policy)')
    p.add_argument('--blocks', nargs='+', help='seedance production: released blocks for this session (default: next 4)')
    p.add_argument('--slots', type=int, default=None,
                   help='seedance production: Runway slots to fill (default 1 for Seedance 2.5 Unlimited, else 2)')
    p.add_argument('--parallel-browserless', action='store_true',
                   help='disabled 2026-10-24: lane sessions run one at a time machine-wide')
    p.set_defaults(func=dispatch)

    p = sub.add_parser('hold', help='show or clear the machine-wide provider hold (Runway warning stop)')
    p.add_argument('--clear', action='store_true')
    p.add_argument('--approval-quote', default='')
    p.set_defaults(func=hold_cmd)

    p = sub.add_parser('produce', help='foreground Seedance submit/harvest loop for released shelf blocks; run in background')
    p.add_argument('--project', required=True)
    p.add_argument('--credits', action='store_true', help='credits mode: parallel slots, short checks')
    p.add_argument('--first-check-min', type=float, default=None, help='minutes after Generate before the first harvest check')
    p.add_argument('--recheck-min', type=float, default=None, help='minutes between checks while a job is still running')
    p.add_argument('--max-sessions', type=int, default=30)
    p.add_argument('--session-timeout-min', type=float, default=60)
    p.add_argument('--owner-wait-sec', type=int, default=180)
    p.set_defaults(func=produce)

    p = sub.add_parser('wait', help='foreground wait for the running lane session; prints its compact session_result')
    p.add_argument('--project', required=True)
    p.add_argument('--lane', required=True, choices=LANES)
    p.add_argument('--timeout-min', type=float, default=10)
    p.set_defaults(func=wait_cmd)

    p = sub.add_parser('session-policy', help='record the user standing approval for director-started lane sessions')
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument('--enable', action='store_true')
    g.add_argument('--disable', action='store_true')
    g.add_argument('--show', action='store_true')
    p.add_argument('--approval-quote', default='')
    p.set_defaults(func=session_policy_cmd)

    p = sub.add_parser('status')
    p.add_argument('--project', required=True)
    p.set_defaults(func=status)

    p = sub.add_parser('kill')
    p.add_argument('--project', required=True)
    p.add_argument('--lanes', nargs='+', required=True)
    p.set_defaults(func=kill)

    p = sub.add_parser('workflow')
    p.set_defaults(func=workflow)

    p = sub.add_parser('model-route', help='show the deterministic lane/phase model policy')
    p.add_argument('--project')
    p.add_argument('--lane', choices=LANES)
    p.add_argument('--phase', choices=['auto', 'prompting', 'production'], default='auto')
    p.set_defaults(func=model_route_cmd)

    p = sub.add_parser('report')
    p.add_argument('--project', required=True)
    p.set_defaults(func=report)

    p = sub.add_parser('dispatch-image-shards', aliases=['prepare-image-batch'], help='prepare immutable image batches for current-owner built-in imagegen; launches no workers')
    p.add_argument('--project', required=True)
    p.add_argument('--lane', default='image_creator_01', choices=['image_creator_01', 'image_creator_02'])
    p.add_argument('--max-parallel', type=int, default=IMAGE_MAX_PARALLEL,
                   help=f'image worker count, hard cap {IMAGE_MAX_PARALLEL}')
    p.set_defaults(func=image_shards_cmd)

    p = sub.add_parser('shards-status', help='fan-in for sharded image production; finalizes lane status when all shards done')
    p.add_argument('--project', required=True)
    p.add_argument('--lane', default='image_creator_01', choices=['image_creator_01', 'image_creator_02'])
    p.set_defaults(func=shards_status_cmd)

    p = sub.add_parser('gate', help='check whether lanes may start work now (same judgment as dispatch)')
    p.add_argument('--project', required=True)
    p.add_argument('--lanes', nargs='+', required=True)
    p.set_defaults(func=gate_cmd)

    p = sub.add_parser('next', help='compute current rail position, next owner lanes, and required user actions')
    p.add_argument('--project', required=True)
    p.set_defaults(func=next_cmd)

    p = sub.add_parser('validate', help='lint state/manifest/lane statuses (enum) and queue files')
    p.add_argument('--project', required=True)
    p.set_defaults(func=validate_cmd)

    p = sub.add_parser('knowledge-select', help='build a token-bounded wiki context packet for one block')
    p.add_argument('--project', required=True)
    p.add_argument('--block', required=True)
    p.add_argument('--attributes')
    p.add_argument('--wiki-root')
    p.add_argument('--catalog')
    p.add_argument('--budget-chars', type=int)
    p.add_argument('--max-selections', type=int)
    p.set_defaults(func=knowledge_select_cmd)

    p = sub.add_parser(
        'lock-duration',
        help='workflow-owned Seedance duration lock; required before prompt attestation')
    p.add_argument('--project', required=True)
    p.add_argument('--seconds', required=True, type=int)
    p.add_argument('--source', required=True)
    p.add_argument('--block', help='optional one-block override; omit for project default')
    p.set_defaults(func=lock_duration_cmd)

    args = ap.parse_args()
    args.func(args)


if __name__ == '__main__':
    main()
