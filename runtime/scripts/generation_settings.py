#!/usr/bin/env python3
"""Workflow-owned immutable generation-duration decisions.

Planner/project state chooses duration. Prompting and Runway operation only
consume and verify the resulting lock.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path


DURATION_LOCK_VERSION = 'seedance_generation_duration_lock_v1_20260819'
MIN_DURATION_SEC = 4
MAX_DURATION_SEC = 30  # Seedance 2.5 / MAGI-2 / Higgsfield ceiling; per-model bounds in MODEL_DURATION_BOUNDS
MODEL_MAX_DURATION_SEC = {'Seedance 2.0': 15, 'Seedance 2.5': 30, 'MAGI-2': 30}
MODEL_MIN_DURATION_SEC = {'Seedance 2.0': 5, 'Seedance 2.5': 4, 'MAGI-2': 4}
PROVIDER_AUTO_MCP = 'auto_mcp'
PROVIDER_RUNWAY_MCP = 'runway_mcp'
PROVIDER_HIGGSFIELD_MCP = 'higgsfield_mcp'
PROVIDER_RUNWAY_UNLIMITED_MANUAL = 'runway_unlimited_manual'
RETIRED_UNLIMITED_PROVIDERS = ('higgsfield_web', 'runway_ego')
MCP_PROVIDERS = (PROVIDER_RUNWAY_MCP, PROVIDER_HIGGSFIELD_MCP)
MCP_PROVIDER_ROUTES = (PROVIDER_AUTO_MCP, PROVIDER_RUNWAY_MCP, PROVIDER_HIGGSFIELD_MCP)
GENERATION_PROVIDERS = (
    PROVIDER_AUTO_MCP,
    PROVIDER_RUNWAY_MCP,
    PROVIDER_HIGGSFIELD_MCP,
    PROVIDER_RUNWAY_UNLIMITED_MANUAL,
)
DEFAULT_GENERATION_PROVIDER = PROVIDER_AUTO_MCP
SOURCE_PREFIXES = ('user:', 'brief:', 'planner_revision:', 'workflow_default:')
SHORTER_OVERRIDE_PREFIXES = ('user:', 'brief:')
DEFAULT_DURATION_SEC = 15  # Applies ONLY to runway_unlimited_manual (Unlimited 15s packing rule).
CHANGE_POLICY = 'default_15_shorter_requires_explicit_user_or_brief'
CREDIT_CHANGE_POLICY = 'credits_scene_needed_duration'
VALID_CHANGE_POLICIES = (CREDIT_CHANGE_POLICY, CHANGE_POLICY)
HIGGSFIELD_MODEL_PREFIX = 'higgsfield:'
RUNWAY_MODEL_PREFIX = 'runway:'


def is_mcp_provider(provider: str | None) -> bool:
    """True when the provider route uses credit-based MCP (auto_mcp, runway_mcp, or higgsfield_mcp)."""
    return str(provider or '').strip() in MCP_PROVIDER_ROUTES


def is_unlimited_manual(project: Path) -> bool:
    """True when the project uses local manual Runway Unlimited board (web automation 0%, 15s rule)."""
    return project_provider(project) == PROVIDER_RUNWAY_UNLIMITED_MANUAL


def model_bounds(model: str | None) -> tuple[int, int] | None:
    """Return (min_sec, max_sec) for a supported generation model, or None if unknown."""
    name = str(model or '').strip()
    if name in MODEL_MAX_DURATION_SEC:
        return MODEL_MIN_DURATION_SEC.get(name, MIN_DURATION_SEC), MODEL_MAX_DURATION_SEC[name]
    for prefix in (HIGGSFIELD_MODEL_PREFIX, RUNWAY_MODEL_PREFIX):
        if name.startswith(prefix) and len(name) > len(prefix):
            return MIN_DURATION_SEC, MAX_DURATION_SEC
    return None


def project_provider(project: Path) -> str:
    """Return the project's active generation provider route.

    Active routes: `auto_mcp` (default dual MCP), `runway_mcp`, `higgsfield_mcp`,
    or `runway_unlimited_manual` (local manual board, web automation 0%, 15s rule).
    Retired automated browser values (`higgsfield_web`, `runway_ego`) or missing fields
    in historical projects safely normalize to `auto_mcp` without crashing.
    """
    project = Path(project).expanduser().resolve()
    concept = _json(project / 'preprod' / '00_concept' / 'concept_lock.json')
    c_prov = str(concept.get('generation_provider') or '').strip()
    if c_prov in GENERATION_PROVIDERS:
        return c_prov
    manifest = _json(project / 'manifest.json')
    m_prov = str(manifest.get('generation_provider') or '').strip()
    if m_prov in GENERATION_PROVIDERS:
        return m_prov
    return DEFAULT_GENERATION_PROVIDER


def is_credit_based(project: Path) -> bool:
    """True for credit-based MCP routes (no 15s rule); False for `runway_unlimited_manual` (15s rule)."""
    project = Path(project).expanduser().resolve()
    if project_provider(project) == PROVIDER_RUNWAY_UNLIMITED_MANUAL:
        concept = _json(project / 'preprod' / '00_concept' / 'concept_lock.json')
        return concept.get('generation_tier') == 'Credits'
    return True


def _json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _write_json_atomic(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    os.replace(temporary, path)


def project_layout(project: Path) -> str:
    project = project.expanduser().resolve()
    if (project / 'manifest.json').is_file() and (project / 'state.json').is_file():
        return 'runtime_v4'
    for candidate in (
        project / 'i2v' / 'seedance' / 'status.json',
        project / 'lanes' / 'seedance' / 'status.json',
        project / 'status.json',
    ):
        if candidate.is_file():
            return 'legacy'
    raise ValueError(f'INVALID_VIDEO_PROJECT: {project}')


def duration_lock_path(project: Path) -> Path:
    project = project.expanduser().resolve()
    if project_layout(project) == 'runtime_v4':
        return project / 'lanes' / 'planner' / 'generation_duration_lock.json'
    if (project / 'i2v' / 'seedance' / 'status.json').is_file():
        return project / 'i2v' / 'seedance' / 'generation_duration_lock.json'
    if (project / 'lanes' / 'seedance' / 'status.json').is_file():
        return project / 'lanes' / 'seedance' / 'generation_duration_lock.json'
    return project / 'generation_duration_lock.json'


def seedance_prompt_dir(project: Path) -> Path:
    project = project.expanduser().resolve()
    if project_layout(project) == 'runtime_v4':
        return project / 'lanes' / 'seedance' / 'prompts'
    if (project / 'i2v' / 'seedance' / 'status.json').is_file():
        return project / 'i2v' / 'seedance' / 'prompts'
    if (project / 'lanes' / 'seedance' / 'status.json').is_file():
        return project / 'lanes' / 'seedance' / 'prompts'
    return project / 'prompts'


def initialize_duration_lock(project: Path) -> dict:
    path = duration_lock_path(project)
    if path.is_file():
        return _json(path)
    if is_credit_based(project):
        value = {
            'schema_version': DURATION_LOCK_VERSION,
            'status': 'LOCKED',
            'billing_mode': 'credits',
            'default_duration_sec': None,
            'block_overrides': {},
            'source': 'user:2026-12-05_credit_mcp_scene_optimal_duration',
            'revision': 1,
            'revision_history': [],
            'updated_at': dt.datetime.now().astimezone().isoformat(timespec='seconds'),
            'change_policy': CREDIT_CHANGE_POLICY,
            'prompt_complexity_may_change_duration': False,
        }
        _write_json_atomic(path, value)
        return value
    # runway_unlimited_manual: Unlimited 15s packing rule applies!
    value = {
        'schema_version': DURATION_LOCK_VERSION,
        'status': 'LOCKED',
        'billing_mode': 'unlimited',
        'default_duration_sec': DEFAULT_DURATION_SEC,
        'block_overrides': {},
        'source': 'workflow_default:seedance_15s',
        'revision': 1,
        'revision_history': [],
        'updated_at': dt.datetime.now().astimezone().isoformat(timespec='seconds'),
        'change_policy': CHANGE_POLICY,
        'prompt_complexity_may_change_duration': False,
    }
    _write_json_atomic(path, value)
    return value


def _valid_duration(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and MIN_DURATION_SEC <= value <= MAX_DURATION_SEC


def _valid_source(value: object) -> bool:
    source = str(value or '').strip()
    return any(source.startswith(prefix) and len(source) > len(prefix)
               for prefix in SOURCE_PREFIXES)


def lock_duration(
    project: Path,
    duration_sec: int,
    source: str,
    *,
    block_id: str | None = None,
) -> dict:
    if not _valid_duration(duration_sec):
        raise ValueError(
            f'DURATION_OUT_OF_RANGE: integer {MIN_DURATION_SEC}..{MAX_DURATION_SEC} required')
    if not _valid_source(source):
        raise ValueError(
            'DURATION_LOCK_SOURCE_INVALID: use user:<evidence>, brief:<artifact>, '
            'or planner_revision:<named-revision>')
    normalized_source = source.strip()
    current = initialize_duration_lock(project)
    credit_mode = is_credit_based(project) or current.get('change_policy') == CREDIT_CHANGE_POLICY
    if not credit_mode and duration_sec < DEFAULT_DURATION_SEC and not normalized_source.startswith(
            SHORTER_OVERRIDE_PREFIXES):
        raise ValueError(
            'SHORTER_DURATION_EXPLICIT_USER_OR_BRIEF_REQUIRED: 15s is the Unlimited rule '
            'for runway_unlimited_manual; 4-14s requires user:<evidence> or brief:<artifact>')
    if not credit_mode and normalized_source.startswith('workflow_default:') and duration_sec != DEFAULT_DURATION_SEC:
        raise ValueError('WORKFLOW_DEFAULT_DURATION_MUST_BE_15')
    path = duration_lock_path(project)
    overrides = dict(current.get('block_overrides') or {})
    if block_id:
        overrides[block_id] = duration_sec
        default = current.get('default_duration_sec')
    else:
        default = duration_sec
    timestamp = dt.datetime.now().astimezone().isoformat(timespec='seconds')
    history = list(current.get('revision_history') or [])
    if current.get('status') == 'LOCKED':
        history.append({
            'revision': current.get('revision'),
            'default_duration_sec': current.get('default_duration_sec'),
            'block_overrides': current.get('block_overrides') or {},
            'source': current.get('source'),
            'updated_at': current.get('updated_at'),
        })
    value = {
        'schema_version': DURATION_LOCK_VERSION,
        'status': 'LOCKED',
        'billing_mode': 'credits' if credit_mode else 'unlimited',
        'default_duration_sec': default,
        'block_overrides': overrides,
        'source': normalized_source,
        'revision': int(current.get('revision') or 0) + 1,
        'revision_history': history,
        'updated_at': timestamp,
        'change_policy': CREDIT_CHANGE_POLICY if credit_mode else CHANGE_POLICY,
        'prompt_complexity_may_change_duration': False,
    }
    _write_json_atomic(path, value)
    return {**value, 'path': str(path)}


def sync_credit_storyboard_durations(project: Path, blocks: list[dict], quote: str) -> dict:
    """In credit-based mode, sync every storyboard block's approved duration_sec into the duration lock."""
    path = duration_lock_path(project)
    current = initialize_duration_lock(project)
    overrides = dict(current.get('block_overrides') or {})
    for block in blocks:
        bid = str(block.get('block_id') or '')
        dur = block.get('duration_sec')
        if bid and _valid_duration(dur):
            overrides[bid] = dur
    timestamp = dt.datetime.now().astimezone().isoformat(timespec='seconds')
    history = list(current.get('revision_history') or [])
    if current.get('status') == 'LOCKED':
        history.append({
            'revision': current.get('revision'),
            'default_duration_sec': current.get('default_duration_sec'),
            'block_overrides': current.get('block_overrides') or {},
            'source': current.get('source'),
            'updated_at': current.get('updated_at'),
        })
    clean_quote = ' '.join(str(quote or '').split())[:80] or 'storyboard_lock'
    value = {
        'schema_version': DURATION_LOCK_VERSION,
        'status': 'LOCKED',
        'billing_mode': 'credits',
        'default_duration_sec': current.get('default_duration_sec'),
        'block_overrides': overrides,
        'source': f'user:storyboard_lock:{clean_quote}',
        'revision': int(current.get('revision') or 0) + 1,
        'revision_history': history,
        'updated_at': timestamp,
        'change_policy': CREDIT_CHANGE_POLICY,
        'prompt_complexity_may_change_duration': False,
    }
    _write_json_atomic(path, value)
    return {**value, 'path': str(path)}


def validate_duration_lock(project: Path) -> tuple[list[str], dict]:
    path = duration_lock_path(project)
    value = _json(path)
    errors: list[str] = []
    if not value:
        return [f'duration_lock_missing:{path}'], {}
    if value.get('schema_version') != DURATION_LOCK_VERSION:
        errors.append(f'duration_lock_wrong_schema:{value.get("schema_version")}')
    if value.get('status') != 'LOCKED':
        errors.append(f'duration_lock_not_locked:{value.get("status")}')
    policy = value.get('change_policy')
    credit_mode = policy == CREDIT_CHANGE_POLICY
    default = value.get('default_duration_sec')
    overrides = value.get('block_overrides') or {}
    if default is not None and not _valid_duration(default):
        errors.append(f'duration_lock_invalid_default:{default}')
    if not isinstance(overrides, dict):
        errors.append('duration_lock_overrides_not_object')
        overrides = {}
    for block, seconds in overrides.items():
        if not block or not _valid_duration(seconds):
            errors.append(f'duration_lock_invalid_override:{block}={seconds}')
    shorter_values = (
        (isinstance(default, int) and default < DEFAULT_DURATION_SEC)
        or any(isinstance(seconds, int) and seconds < DEFAULT_DURATION_SEC
               for seconds in overrides.values())
    )
    source = str(value.get('source') or '').strip()
    if not credit_mode and shorter_values and not source.startswith(SHORTER_OVERRIDE_PREFIXES):
        errors.append('duration_lock_shorter_without_explicit_user_or_brief')
    if not credit_mode and default is None and not overrides:
        errors.append('duration_lock_has_no_default_or_overrides')
    if not _valid_source(value.get('source')):
        errors.append('duration_lock_source_invalid')
    if not isinstance(value.get('revision'), int) or value.get('revision') < 1:
        errors.append(f'duration_lock_revision_invalid:{value.get("revision")}')
    if policy not in VALID_CHANGE_POLICIES:
        errors.append(f'duration_lock_change_policy_invalid:{policy}')
    if value.get('prompt_complexity_may_change_duration') is not False:
        errors.append('duration_lock_prompt_complexity_override_not_false')
    try:
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        sha = None
    snapshot = {
        'schema_version': value.get('schema_version'),
        'path': str(path),
        'sha256': sha,
        'status': value.get('status'),
        'billing_mode': value.get('billing_mode') or ('credits' if credit_mode else 'unlimited'),
        'change_policy': policy,
        'default_duration_sec': default,
        'block_overrides': overrides,
        'source': value.get('source'),
        'revision': value.get('revision'),
    }
    return errors, snapshot


def expected_duration(project: Path, block_id: str) -> tuple[list[str], dict]:
    errors, snapshot = validate_duration_lock(project)
    if errors:
        return errors, snapshot
    overrides = snapshot.get('block_overrides') or {}
    duration = overrides.get(block_id, snapshot.get('default_duration_sec'))
    if duration is None and snapshot.get('change_policy') == CREDIT_CHANGE_POLICY:
        snapshot = {**snapshot, 'block_id': block_id, 'expected_duration_sec': None}
        return errors, snapshot
    if not _valid_duration(duration):
        errors.append(f'duration_lock_no_value_for_block:{block_id}')
    snapshot = {**snapshot, 'block_id': block_id, 'expected_duration_sec': duration}
    return errors, snapshot


def validate_pack_duration(pack: dict, project: Path) -> tuple[list[str], dict]:
    block = str(pack.get('block_id') or '')
    errors, snapshot = expected_duration(project, block)
    actual = pack.get('duration_sec')
    expected = snapshot.get('expected_duration_sec')
    if not _valid_duration(actual):
        errors.append(f'pack_duration_invalid:{actual}')
    elif not errors and expected is None:
        errors.append(f'duration_lock_no_value_for_block:{block}')
    elif not errors and actual != expected:
        errors.append(
            f'pack_duration_lock_mismatch:expected={expected},actual={actual}')
    snapshot = {**snapshot, 'pack_duration_sec': actual}
    return errors, snapshot
