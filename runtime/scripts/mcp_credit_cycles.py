#!/usr/bin/env python3
"""Dual MCP credit reset-cycle configuration and priority router (Runway MCP + Higgsfield MCP).

Owner 2026-12-05 policy:
- Both Runway MCP (`runwayml`, https://mcp.runwayml.com/mcp) and Higgsfield MCP
  (`higgsfield`, https://mcp.higgsfield.ai/mcp) are credit-based.
- Prioritize whichever enabled MCP provider's credit cycle resets SOONER so expiring
  credits are consumed first; automatically fall back to the second MCP provider once
  the primary provider's usable credits are exhausted or blocked.
- Block cleanly with `MCP_CREDITS_EXHAUSTED` when both are unavailable; never switch
  to unapproved models or unauthorized paid checkout.
"""
from __future__ import annotations

import calendar
import datetime as dt
import json
import os
from pathlib import Path
from typing import Any

import generation_settings

SCHEMA_VERSION = 'mcp_credit_cycles_v1_20261205'
KST = dt.timezone(dt.timedelta(hours=9))
DEFAULT_RUNTIME_ROOT = Path('/Users/gnudas/Documents/Codex/video-team-runtime')
CYCLES_FILENAME = 'mcp_credit_cycles.json'

MCP_PROVIDERS = (
    generation_settings.PROVIDER_RUNWAY_MCP,
    generation_settings.PROVIDER_HIGGSFIELD_MCP,
)
VALID_STATUSES = ('ok', 'exhausted', 'hold', 'disconnected')

PROVIDER_META: dict[str, dict[str, str]] = {
    generation_settings.PROVIDER_RUNWAY_MCP: {
        'mcp_server': 'runwayml',
        'endpoint': 'https://mcp.runwayml.com/mcp',
        'label': 'Runway MCP',
    },
    generation_settings.PROVIDER_HIGGSFIELD_MCP: {
        'mcp_server': 'higgsfield',
        'endpoint': 'https://mcp.higgsfield.ai/mcp',
        'label': 'Higgsfield MCP',
    },
}


def default_provider_entry() -> dict[str, Any]:
    return {
        'enabled': True,
        'reset_day': None,
        'next_reset_at': None,
        'remaining_credits': None,
        'min_reserve_credits': 0,
        'status': 'ok',
        'updated_at': None,
    }


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _write_json_atomic(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    os.replace(tmp, path)


def global_cycles_path(runtime_root: Path | None = None) -> Path:
    if runtime_root is not None:
        return Path(runtime_root).expanduser().resolve() / CYCLES_FILENAME
    env = os.environ.get('VIDEO_TEAM_MCP_CYCLES_PATH', '').strip()
    if env:
        return Path(env).expanduser().resolve()
    return DEFAULT_RUNTIME_ROOT / CYCLES_FILENAME


def project_cycles_path(project: Path) -> Path:
    return Path(project).expanduser().resolve() / CYCLES_FILENAME


def normalize_now(now: dt.datetime | str | None = None) -> dt.datetime:
    if now is None:
        return dt.datetime.now(KST)
    if isinstance(now, str):
        return parse_iso_datetime(now, default_tz=KST)
    if now.tzinfo is None:
        return now.replace(tzinfo=KST)
    return now


def parse_iso_datetime(value: str, *, default_tz: dt.tzinfo = KST) -> dt.datetime:
    text = str(value or '').strip()
    if not text:
        raise ValueError('EMPTY_ISO_DATETIME')
    if text.endswith('Z') or text.endswith('z'):
        text = text[:-1] + '+00:00'
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f'INVALID_ISO_DATETIME: {value}') from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=default_tz)
    return parsed


def _clamped_datetime(
    year: int,
    month: int,
    day: int,
    tz: dt.tzinfo,
    hour: int = 0,
    minute: int = 0,
    second: int = 0,
) -> dt.datetime:
    last_day = calendar.monthrange(year, month)[1]
    return dt.datetime(year, month, min(day, last_day), hour, minute, second, tzinfo=tz)


def _advance_month(year: int, month: int) -> tuple[int, int]:
    if month == 12:
        return year + 1, 1
    return year, month + 1


def next_monthly_reset(
    reset_day: int,
    now: dt.datetime,
    *,
    tz: dt.tzinfo | None = None,
    hour: int = 0,
    minute: int = 0,
    second: int = 0,
) -> dt.datetime:
    if not isinstance(reset_day, int) or isinstance(reset_day, bool) or not 1 <= reset_day <= 31:
        raise ValueError(f'INVALID_RESET_DAY: {reset_day} (expected integer 1..31)')
    ref_tz = tz or now.tzinfo or KST
    local_now = now.astimezone(ref_tz)
    candidate = _clamped_datetime(local_now.year, local_now.month, reset_day, ref_tz, hour, minute, second)
    if candidate > local_now:
        return candidate
    ny, nm = _advance_month(local_now.year, local_now.month)
    return _clamped_datetime(ny, nm, reset_day, ref_tz, hour, minute, second)


def compute_next_reset(entry: dict[str, Any], now: dt.datetime) -> dt.datetime | None:
    """Compute the next reset timestamp strictly after `now` with short-month clamping."""
    now = normalize_now(now)
    raw_next = entry.get('next_reset_at')
    raw_day = entry.get('reset_day')

    if raw_next:
        parsed = parse_iso_datetime(str(raw_next), default_tz=now.tzinfo or KST)
        if parsed > now:
            return parsed
        # Explicit timestamp is in the past: roll forward monthly using reset_day (or parsed.day).
        roll_day = int(raw_day) if isinstance(raw_day, int) and not isinstance(raw_day, bool) else parsed.day
        return next_monthly_reset(
            roll_day,
            now,
            tz=parsed.tzinfo or now.tzinfo or KST,
            hour=parsed.hour,
            minute=parsed.minute,
            second=parsed.second,
        )

    if raw_day is not None:
        return next_monthly_reset(int(raw_day), now, tz=now.tzinfo or KST)

    return None


def _merge_provider(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key in ('enabled', 'reset_day', 'next_reset_at', 'remaining_credits',
                'min_reserve_credits', 'status', 'updated_at', 'note'):
        if key in override:
            merged[key] = override[key]
    return merged


def load_cycles(
    *,
    project: Path | None = None,
    runtime_root: Path | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Load global MCP credit cycles and merge optional project-level overrides."""
    providers = {p: default_provider_entry() for p in MCP_PROVIDERS}
    sources: list[str] = []

    gpath = global_cycles_path(runtime_root)
    if gpath.is_file():
        gdata = _read_json(gpath)
        gprovs = gdata.get('providers') if isinstance(gdata.get('providers'), dict) else {}
        for p in MCP_PROVIDERS:
            if isinstance(gprovs.get(p), dict):
                providers[p] = _merge_provider(providers[p], gprovs[p])
        sources.append(str(gpath))

    if project is not None:
        ppath = project_cycles_path(project)
        if ppath.is_file():
            pdata = _read_json(ppath)
            pprovs = pdata.get('providers') if isinstance(pdata.get('providers'), dict) else {}
            for p in MCP_PROVIDERS:
                if isinstance(pprovs.get(p), dict):
                    providers[p] = _merge_provider(providers[p], pprovs[p])
            sources.append(str(ppath))

    return {
        'schema_version': SCHEMA_VERSION,
        'providers': providers,
    }, sources


def _validate_non_negative_number(value: Any, name: str) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'INVALID_{name.upper()}: {value}')
    if value < 0:
        raise ValueError(f'NEGATIVE_{name.upper()}: {value}')
    return int(value) if isinstance(value, int) or float(value).is_integer() else round(float(value), 4)


def update_provider_cycle(
    provider: str,
    *,
    project: Path | None = None,
    runtime_root: Path | None = None,
    enabled: bool | None = None,
    reset_day: int | None = None,
    clear_reset_day: bool = False,
    next_reset_at: str | None = None,
    clear_next_reset_at: bool = False,
    remaining_credits: int | float | None = None,
    clear_remaining_credits: bool = False,
    min_reserve_credits: int | float | None = None,
    status: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """Create or update a provider's reset cycle / credit entry (global or project override)."""
    if provider not in MCP_PROVIDERS:
        raise ValueError(f'UNKNOWN_MCP_PROVIDER: {provider}; valid={MCP_PROVIDERS}')
    if reset_day is not None and (
        isinstance(reset_day, bool) or not isinstance(reset_day, int) or not 1 <= reset_day <= 31
    ):
        raise ValueError(f'INVALID_RESET_DAY: {reset_day} (expected integer 1..31)')
    if next_reset_at is not None:
        # Validate ISO8601 format and normalize string.
        next_reset_at = parse_iso_datetime(next_reset_at, default_tz=KST).isoformat(timespec='seconds')
    if remaining_credits is not None:
        remaining_credits = _validate_non_negative_number(remaining_credits, 'remaining_credits')
    if min_reserve_credits is not None:
        min_reserve_credits = _validate_non_negative_number(min_reserve_credits, 'min_reserve_credits')
    if status is not None and status not in VALID_STATUSES:
        raise ValueError(f'INVALID_STATUS: {status}; valid={VALID_STATUSES}')

    target = project_cycles_path(project) if project is not None else global_cycles_path(runtime_root)
    data = _read_json(target)
    if not data:
        data = {
            'schema_version': SCHEMA_VERSION,
            'providers': {} if project is not None else {p: default_provider_entry() for p in MCP_PROVIDERS},
        }
    providers = data.setdefault('providers', {})
    entry = dict(providers.get(provider) or (default_provider_entry() if project is None else {}))

    if enabled is not None:
        entry['enabled'] = bool(enabled)
    if clear_reset_day:
        entry['reset_day'] = None
    elif reset_day is not None:
        entry['reset_day'] = reset_day
    if clear_next_reset_at:
        entry['next_reset_at'] = None
    elif next_reset_at is not None:
        entry['next_reset_at'] = next_reset_at
    if clear_remaining_credits:
        entry['remaining_credits'] = None
    elif remaining_credits is not None:
        entry['remaining_credits'] = remaining_credits
    if min_reserve_credits is not None:
        entry['min_reserve_credits'] = min_reserve_credits
    if status is not None:
        entry['status'] = status
    if note is not None:
        entry['note'] = note

    ts = dt.datetime.now(KST).isoformat(timespec='seconds')
    entry['updated_at'] = ts
    providers[provider] = entry
    data['schema_version'] = SCHEMA_VERSION
    data['updated_at'] = ts
    _write_json_atomic(target, data)
    return {
        'path': str(target),
        'scope': 'project' if project is not None else 'global',
        'provider': provider,
        'entry': entry,
    }


def record_credit_usage(
    provider: str,
    *,
    credits_used: int | float | None = None,
    remaining_credits: int | float | None = None,
    project: Path | None = None,
    runtime_root: Path | None = None,
) -> dict[str, Any] | None:
    """Sync remaining credits after an MCP generation (explicit remaining or decrement by used)."""
    if provider not in MCP_PROVIDERS:
        raise ValueError(f'UNKNOWN_MCP_PROVIDER: {provider}')
    if credits_used is None and remaining_credits is None:
        return None

    # Prefer project override file only if that project already overrides this provider.
    target_project: Path | None = None
    if project is not None:
        ppath = project_cycles_path(project)
        if ppath.is_file():
            pdata = _read_json(ppath)
            if isinstance((pdata.get('providers') or {}).get(provider), dict):
                target_project = project

    if remaining_credits is not None:
        new_rem = _validate_non_negative_number(remaining_credits, 'remaining_credits')
        return update_provider_cycle(
            provider,
            project=target_project,
            runtime_root=runtime_root,
            remaining_credits=new_rem,
        )

    used = _validate_non_negative_number(credits_used, 'credits_used')
    merged, _ = load_cycles(project=project, runtime_root=runtime_root)
    cur = merged['providers'][provider].get('remaining_credits')
    if cur is None:
        return None
    new_rem = max(0, round(float(cur) - float(used), 4))
    if float(new_rem).is_integer():
        new_rem = int(new_rem)
    return update_provider_cycle(
        provider,
        project=target_project,
        runtime_root=runtime_root,
        remaining_credits=new_rem,
    )


def _evaluate_provider(
    provider: str,
    entry: dict[str, Any],
    now: dt.datetime,
    required_credits: float,
) -> dict[str, Any]:
    enabled = bool(entry.get('enabled', True))
    status = str(entry.get('status') or 'ok').strip()
    if status not in VALID_STATUSES:
        status = 'disconnected'
    reserve = float(entry.get('min_reserve_credits') or 0)
    rem_raw = entry.get('remaining_credits')
    remaining = None if rem_raw is None else float(rem_raw)
    usable = None if remaining is None else max(0.0, round(remaining - reserve, 4))

    next_reset = compute_next_reset(entry, now)
    sec_until = None if next_reset is None else round((next_reset - now).total_seconds(), 2)
    days_until = None if sec_until is None else round(sec_until / 86400.0, 2)
    hours_until = None if sec_until is None else round(sec_until / 3600.0, 2)

    available = True
    unavailable_reason: str | None = None
    if not enabled:
        available = False
        unavailable_reason = 'disabled'
    elif status != 'ok':
        available = False
        unavailable_reason = f'status:{status}'
    elif remaining is not None:
        if required_credits > 0:
            if usable is None or usable < required_credits:
                available = False
                unavailable_reason = (
                    f'insufficient_credits(remaining={_fmt_num(remaining)},'
                    f'reserve={_fmt_num(reserve)},required={_fmt_num(required_credits)})'
                )
        elif remaining <= reserve:
            available = False
            unavailable_reason = (
                f'credits_exhausted(remaining={_fmt_num(remaining)},reserve={_fmt_num(reserve)})'
            )

    return {
        'provider': provider,
        **PROVIDER_META[provider],
        'enabled': enabled,
        'status': status,
        'reset_day': entry.get('reset_day'),
        'next_reset_at': next_reset.isoformat(timespec='seconds') if next_reset else None,
        'seconds_until_next_reset': sec_until,
        'hours_until_next_reset': hours_until,
        'days_until_next_reset': days_until,
        'remaining_credits': rem_raw,
        'min_reserve_credits': entry.get('min_reserve_credits', 0),
        'usable_credits': (_fmt_num_val(usable) if usable is not None else None),
        'available': available,
        'unavailable_reason': unavailable_reason,
        'credits_unconfirmed': remaining is None,
        'updated_at': entry.get('updated_at'),
        'note': entry.get('note'),
    }


def _fmt_num_val(v: float) -> int | float:
    return int(v) if float(v).is_integer() else round(float(v), 4)


def _fmt_num(v: float | int) -> str:
    return str(int(v)) if float(v).is_integer() else f'{float(v):g}'


def _setup_commands(providers: list[str], project: Path | None = None) -> list[str]:
    proj_flag = f' --project {project}' if project is not None else ''
    return [
        f'video-codex-runtime mcp-cycles set --provider {p} --reset-day <1-31> [--credits <N>]{proj_flag}'
        for p in providers
    ]


def select_mcp_provider(
    *,
    project: Path | None = None,
    runtime_root: Path | None = None,
    required_credits: float = 0.0,
    now: dt.datetime | str | None = None,
    preferred_provider: str | None = None,
) -> dict[str, Any]:
    """Select the active MCP provider based on reset-cycle priority and credit availability.

    - `preferred_provider` in `('runway_mcp', 'higgsfield_mcp')`: evaluate that pinned
      provider without failing on unconfigured cycle dates (preserves existing single-MCP
      project compatibility).
    - `preferred_provider` None or `'auto_mcp'`: rank by soonest `next_reset_at` (with
      deterministic tie-breaking), select rank 1 if available, otherwise fall back to rank 2,
      otherwise block with `MCP_CREDITS_EXHAUSTED`.
    """
    ref_now = normalize_now(now)
    req = float(required_credits or 0.0)
    if req < 0:
        raise ValueError(f'NEGATIVE_REQUIRED_CREDITS: {required_credits}')
    mode = str(preferred_provider or generation_settings.PROVIDER_AUTO_MCP).strip()
    if mode not in generation_settings.MCP_PROVIDER_ROUTES:
        raise ValueError(f'NOT_AN_MCP_PROVIDER_ROUTE: {mode}')

    data, sources = load_cycles(project=project, runtime_root=runtime_root)
    evals = {
        p: _evaluate_provider(p, data['providers'][p], ref_now, req)
        for p in MCP_PROVIDERS
    }
    warnings: list[str] = []

    # 1. Explicit pinned MCP provider (`runway_mcp` or `higgsfield_mcp`)
    if mode in MCP_PROVIDERS:
        info = evals[mode]
        info['rank'] = 1
        other = [p for p in MCP_PROVIDERS if p != mode][0]
        evals[other]['rank'] = None
        if info['next_reset_at'] is None:
            warnings.append(f'CYCLE_UNCONFIGURED:{mode}')
        if info['available']:
            if info['credits_unconfirmed']:
                warnings.append(f'CREDITS_UNCONFIRMED:{mode}')
            summary = (
                f"{mode} 고정 선택 (서버: {info['mcp_server']}"
                + (f", 다음 리셋 {info['next_reset_at']} D-{info['days_until_next_reset']}일"
                   if info['next_reset_at'] else ', 리셋일 미설정')
                + (f", 잔여 {_fmt_num(info['remaining_credits'])}"
                   if info['remaining_credits'] is not None else ', 잔여 크레딧 미확인')
                + ')'
            )
            return {
                'ok': True,
                'blocked': False,
                'mode': mode,
                'reason_code': 'PINNED_PROVIDER_SELECTED',
                'selected_provider': mode,
                'selected_meta': PROVIDER_META[mode],
                'fallback_provider': None,
                'fallback_used': False,
                'fallback_from': None,
                'fallback_reason': None,
                'priority_order': [mode],
                'required_credits': _fmt_num_val(req),
                'evaluated_at': ref_now.isoformat(timespec='seconds'),
                'providers': evals,
                'warnings': warnings,
                'setup_commands': _setup_commands([mode], project) if info['next_reset_at'] is None else [],
                'summary': summary,
                'config_sources': sources,
            }
        reason_code = (
            'MCP_CREDITS_EXHAUSTED'
            if info['unavailable_reason'] and (
                'credits' in info['unavailable_reason'] or info['unavailable_reason'] == 'status:exhausted'
            )
            else 'MCP_PROVIDER_UNAVAILABLE'
        )
        summary = (
            f"{mode} 사용 불가 ({info['unavailable_reason']}). "
            f"명시 고정 프로바이더이므로 자동 전환하지 않고 차단합니다. "
            f"다른 MCP로 전환하려면 `set-provider --provider auto_mcp`를 사용하세요."
        )
        return {
            'ok': False,
            'blocked': True,
            'mode': mode,
            'reason_code': reason_code,
            'selected_provider': None,
            'selected_meta': None,
            'fallback_provider': None,
            'fallback_used': False,
            'fallback_from': None,
            'fallback_reason': info['unavailable_reason'],
            'priority_order': [mode],
            'required_credits': _fmt_num_val(req),
            'evaluated_at': ref_now.isoformat(timespec='seconds'),
            'providers': evals,
            'warnings': warnings,
            'setup_commands': [],
            'summary': summary,
            'config_sources': sources,
        }

    # 2. Automatic reset-cycle priority routing (`auto_mcp`)
    configured = [p for p in MCP_PROVIDERS if evals[p]['next_reset_at'] is not None]
    unconfigured = [p for p in MCP_PROVIDERS if evals[p]['next_reset_at'] is None]

    if not configured:
        cmds = _setup_commands(list(MCP_PROVIDERS))
        summary = (
            'CYCLE_CONFIG_REQUIRED: runway_mcp와 higgsfield_mcp의 월간 리셋 일자가 모두 미설정입니다. '
            '먼저 두 프로바이더의 리셋 일자를 `video-codex-runtime mcp-cycles set`으로 등록하세요.'
        )
        return {
            'ok': False,
            'blocked': True,
            'mode': mode,
            'reason_code': 'CYCLE_CONFIG_REQUIRED',
            'selected_provider': None,
            'selected_meta': None,
            'fallback_provider': None,
            'fallback_used': False,
            'fallback_from': None,
            'fallback_reason': 'no_reset_cycles_configured',
            'priority_order': list(MCP_PROVIDERS),
            'missing_cycle_providers': list(MCP_PROVIDERS),
            'required_credits': _fmt_num_val(req),
            'evaluated_at': ref_now.isoformat(timespec='seconds'),
            'providers': evals,
            'warnings': ['CYCLE_CONFIG_REQUIRED'],
            'setup_commands': cmds,
            'summary': summary,
            'config_sources': sources,
        }

    if unconfigured:
        warnings.append('CYCLE_CONFIG_PARTIAL:missing=' + ','.join(unconfigured))

    def _rank_key(p: str) -> tuple:
        ev = evals[p]
        sec = ev['seconds_until_next_reset']
        has_cycle = 0 if sec is not None else 1
        reset_sort = sec if sec is not None else float('inf')
        usable = ev['usable_credits']
        has_confirmed_pos = 0 if (usable is not None and usable > 0) else 1
        neg_usable = -float(usable) if usable is not None else 0.0
        # Deterministic final tie-breaker: runway_mcp (0), higgsfield_mcp (1).
        tie_idx = MCP_PROVIDERS.index(p)
        return (has_cycle, reset_sort, has_confirmed_pos, neg_usable, tie_idx)

    priority_order = sorted(MCP_PROVIDERS, key=_rank_key)
    for idx, p in enumerate(priority_order, 1):
        evals[p]['rank'] = idx

    primary, secondary = priority_order[0], priority_order[1]
    p_ev, s_ev = evals[primary], evals[secondary]

    if p_ev['available']:
        if p_ev['credits_unconfirmed']:
            warnings.append(f'CREDITS_UNCONFIRMED:{primary}')
        fallback = secondary if s_ev['available'] else None
        fb_note = (
            f"폴백: {secondary} (다음 리셋 {s_ev['next_reset_at'] or '미설정'})"
            if fallback else
            f"폴백 불가({secondary}: {s_ev['unavailable_reason']})"
        )
        summary = (
            f"{primary} 1순위 선택 (다음 리셋 {p_ev['next_reset_at']}, "
            f"D-{p_ev['days_until_next_reset']}일, "
            + (f"잔여 {_fmt_num(p_ev['remaining_credits'])}" if p_ev['remaining_credits'] is not None else '잔여 미확인')
            + f" / {fb_note})"
        )
        return {
            'ok': True,
            'blocked': False,
            'mode': mode,
            'reason_code': 'PRIMARY_SELECTED',
            'selected_provider': primary,
            'selected_meta': PROVIDER_META[primary],
            'fallback_provider': fallback,
            'fallback_used': False,
            'fallback_from': None,
            'fallback_reason': None,
            'priority_order': priority_order,
            'missing_cycle_providers': unconfigured,
            'required_credits': _fmt_num_val(req),
            'evaluated_at': ref_now.isoformat(timespec='seconds'),
            'providers': evals,
            'warnings': warnings,
            'setup_commands': _setup_commands(unconfigured) if unconfigured else [],
            'summary': summary,
            'config_sources': sources,
        }

    if s_ev['available']:
        if s_ev['credits_unconfirmed']:
            warnings.append(f'CREDITS_UNCONFIRMED:{secondary}')
        summary = (
            f"1순위 {primary} 소진/불가({p_ev['unavailable_reason']}) → "
            f"2순위 {secondary} 자동 폴백 선택 ("
            + (f"다음 리셋 {s_ev['next_reset_at']}, D-{s_ev['days_until_next_reset']}일"
               if s_ev['next_reset_at'] else '리셋일 미설정')
            + (f", 잔여 {_fmt_num(s_ev['remaining_credits'])}" if s_ev['remaining_credits'] is not None else ', 잔여 미확인')
            + ')'
        )
        return {
            'ok': True,
            'blocked': False,
            'mode': mode,
            'reason_code': 'FALLBACK_SELECTED',
            'selected_provider': secondary,
            'selected_meta': PROVIDER_META[secondary],
            'fallback_provider': None,
            'fallback_used': True,
            'fallback_from': primary,
            'fallback_reason': p_ev['unavailable_reason'],
            'priority_order': priority_order,
            'missing_cycle_providers': unconfigured,
            'required_credits': _fmt_num_val(req),
            'evaluated_at': ref_now.isoformat(timespec='seconds'),
            'providers': evals,
            'warnings': warnings,
            'setup_commands': _setup_commands(unconfigured) if unconfigured else [],
            'summary': summary,
            'config_sources': sources,
        }

    # Both unavailable -> fail closed with MCP_CREDITS_EXHAUSTED
    earliest_reset = min(
        (ev['next_reset_at'] for ev in evals.values() if ev['next_reset_at']),
        default=None,
    )
    summary = (
        f"MCP_CREDITS_EXHAUSTED: 양쪽 MCP 프로바이더 모두 사용 불가 — "
        f"{primary}({p_ev['unavailable_reason']}), {secondary}({s_ev['unavailable_reason']}). "
        + (f"가장 빠른 다음 리셋: {earliest_reset}. " if earliest_reset else '')
        + '미승인 모델 전환 또는 무단 유료 결제를 금지하고 owner 확인을 대기합니다.'
    )
    return {
        'ok': False,
        'blocked': True,
        'mode': mode,
        'reason_code': 'MCP_CREDITS_EXHAUSTED',
        'selected_provider': None,
        'selected_meta': None,
        'fallback_provider': None,
        'fallback_used': False,
        'fallback_from': primary,
        'fallback_reason': f"{primary}:{p_ev['unavailable_reason']}; {secondary}:{s_ev['unavailable_reason']}",
        'priority_order': priority_order,
        'missing_cycle_providers': unconfigured,
        'earliest_next_reset_at': earliest_reset,
        'required_credits': _fmt_num_val(req),
        'evaluated_at': ref_now.isoformat(timespec='seconds'),
        'providers': evals,
        'warnings': warnings,
        'setup_commands': _setup_commands(unconfigured) if unconfigured else [],
        'summary': summary,
        'config_sources': sources,
    }


def format_human_summary(decision: dict[str, Any]) -> str:
    lines = [
        f"[Dual MCP Router] mode={decision.get('mode')} | status={decision.get('reason_code')}",
        f"evaluated_at: {decision.get('evaluated_at')}",
        f"summary: {decision.get('summary')}",
    ]
    if decision.get('selected_provider'):
        meta = decision.get('selected_meta') or {}
        lines.append(
            f"selected: {decision['selected_provider']} (server={meta.get('mcp_server')}, "
            f"fallback={decision.get('fallback_provider') or 'none'}, "
            f"fallback_used={decision.get('fallback_used')})"
        )
    if decision.get('fallback_reason'):
        lines.append(f"fallback_reason: {decision['fallback_reason']}")
    lines.append('providers:')
    for p in decision.get('priority_order') or list(MCP_PROVIDERS):
        ev = (decision.get('providers') or {}).get(p) or {}
        lines.append(
            f"  - #{ev.get('rank') or '-'} {p} ({ev.get('mcp_server')}): "
            f"enabled={ev.get('enabled')} status={ev.get('status')} "
            f"reset_day={ev.get('reset_day')} next_reset={ev.get('next_reset_at') or 'UNSET'} "
            f"(D-{ev.get('days_until_next_reset') if ev.get('days_until_next_reset') is not None else '?'}) "
            f"credits={ev.get('remaining_credits')} reserve={ev.get('min_reserve_credits')} "
            f"available={ev.get('available')}"
            + (f" [{ev.get('unavailable_reason')}]" if ev.get('unavailable_reason') else '')
        )
    if decision.get('warnings'):
        lines.append('warnings: ' + ', '.join(decision['warnings']))
    if decision.get('setup_commands'):
        lines.append('setup_commands:')
        for cmd in decision['setup_commands']:
            lines.append(f'  {cmd}')
    return '\n'.join(lines)
