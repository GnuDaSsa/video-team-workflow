#!/usr/bin/env python3
"""Deterministic ego-browser (ego lite) bridge for every video-team browser lane.

Replaces the Aside CLI bridge (2026-11-23 user: "모든 브라우저 컨트롤 로직을 에고라이트로
바꾸자" — Aside kept jumping to the front). ego lite gives each agent its own TaskSpace,
so a lane never takes the user's window, keyboard or pointer.

Contract (same guarantees as the Aside bridge):
- One lane = one ego TaskSpace named ``vt-<project dir>-<lane>``; one bound Page (label
  ``p1``…) per binding. The user's own space (ownership ``user``) is never touched.
- Every call re-lists the spaces, requires the bound agent-owned space and exactly one tab
  whose URL is the bound session, re-reads ``page.url()`` and re-checks the location inside
  the DOM callback. Drift, a missing/duplicated session, or a space handed to the user fails
  closed. There is no "front tab" / "active tab" fallback.
- ``ego-browser nodejs`` scripts only; no Playwright, no second browser, no API route.
- Uploads go through ``page.setInputFiles`` on the page's file input (no OS chooser, no
  focus, no keystrokes) and are refused for bytes the Runway Uploads ledger already holds.
- ``page.evaluate`` is capped at 15 s by ego; waits poll from Node (``wait_js``).
- Login / CAPTCHA / 2FA: ``handoff`` gives the space to the user and stops. Account or
  automation warnings stop through the Runway helper's warning scan (ACCOUNT_WARNING).

Binding file: ``<project>/lanes/<lane>/browser_binding.json`` (``RUNWAY_BROWSER_BINDING``).
A legacy Aside binding (``aside_binding.json`` / ``aside_exact_session_v1``) is refused with
``BROWSER_REBIND_REQUIRED``.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import parse_qs, urlparse

MARKER = 'CODEX_EGO_RESULT:'
VERSION = 'ego_space_session_v1'
LEGACY_VERSIONS = {'aside_exact_session_v1'}
CLI = os.environ.get('EGO_BROWSER_CLI') or str(Path.home() / '.local/bin/ego-browser')
BINDING_NAME = 'browser_binding.json'
LEGACY_BINDING_NAME = 'aside_binding.json'
ENV_BINDING = 'RUNWAY_BROWSER_BINDING'
LEGACY_ENV_BINDING = 'RUNWAY_ASIDE_BINDING'
LANES = ('seedance', 'image_creator_01', 'image_creator_02', 'music', 'flow')
# Browser-unavailable reason code for session_result.json (ASIDE_UNAVAILABLE is its legacy alias).
REASON_BROWSER_UNAVAILABLE = 'BROWSER_UNAVAILABLE'
UPLOAD_ALIAS_ROOT = Path(os.environ.get('RUNWAY_UPLOAD_ALIAS_ROOT', str(Path.home() / 'RunwayUpload')))
ASSET_SELECTOR = '[role=dialog][aria-label="Asset selector"]'
UPLOAD_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp'}
DOWNLOAD_EXTENSIONS = {'.mp4', '.mov', '.webm', '.png', '.jpg', '.jpeg', '.webp', '.wav', '.mp3', '.m4a'}
BLANK_URLS = ('', 'about:blank')
BLANK_PREFIXES = ('chrome://newtab', 'chrome://new-tab-page', 'ego://', 'chrome-search://')
# Sites a lane may bind. Runway needs the exact Generate session (one sessionId); the others
# bind an exact host+path (query ignored).
SITES = {
    'app.runwayml.com': 'runway',
    'suno.com': 'path',
    'labs.google': 'path',
    'flow.google.com': 'path',
}
OK_EXIT, USAGE_EXIT, CONTROL_EXIT, WARNING_EXIT, HOLD_EXIT = 0, 2, 3, 5, 6
# Up to 3 browser lanes run at once (owner 2026-11-24). Shared state they could race on:
# - PROVIDER_HOLD (machine-wide): every page call below refuses once it exists, so a warning seen
#   by any lane stops all of them at their next browser action.
# - Runway session leases: one Runway session (sessionId) is driven by one lane space only.
# - Upload attempts: one machine-wide ledger + lock, so two lanes never send the same bytes.
DEFAULT_PROVIDER_HOLD = '/Users/gnudas/Documents/Codex/video-team-runtime/PROVIDER_HOLD.json'
LEASE_DIR = Path(os.environ.get('EGO_SESSION_LEASE_DIR')
                 or '/Users/gnudas/Documents/Codex/video-team-runtime/browser_leases')
UPLOAD_ATTEMPTS_NAME = '_upload_attempts.jsonl'


class BridgeError(ValueError):
    pass


def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec='seconds')


# --- identity -----------------------------------------------------------------

def session_identity(url: str) -> tuple[str, str, str]:
    """Runway Generate session identity: (host, path, sessionId)."""
    p = urlparse(url)
    ids = parse_qs(p.query, keep_blank_values=True).get('sessionId', [])
    if (p.scheme != 'https' or p.netloc != 'app.runwayml.com'
            or not p.path.endswith('/ai-tools/generate') or len(ids) != 1 or not ids[0]):
        raise BridgeError('EGO_EXACT_GENERATE_SESSION_REQUIRED')
    return p.netloc, p.path, ids[0]


def page_identity(url: str) -> dict:
    """{'host','path','session'}; session is None for path-bound sites."""
    p = urlparse(str(url or ''))
    kind = SITES.get(p.netloc)
    if p.scheme != 'https' or not kind:
        raise BridgeError('EGO_SITE_NOT_ALLOWED: ' + (p.netloc or '<none>'))
    if kind == 'runway':
        host, path, session = session_identity(url)
        return {'host': host, 'path': path, 'session': session}
    if not p.path or p.path == '/':
        raise BridgeError('EGO_EXACT_PAGE_PATH_REQUIRED')
    return {'host': p.netloc, 'path': p.path, 'session': None}


def space_name(project: Path, lane: str) -> str:
    """`vt-<project dir>-<lane>`: project dirs are unique (timestamped), lanes differ, so names
    never collide; an over-long slug keeps a hash of the full name instead of a bare cut."""
    full = re.sub(r'[^A-Za-z0-9_-]+', '-', Path(project).name).strip('-')
    slug = full if len(full) <= 80 else full[:71] + '-' + hashlib.sha1(full.encode()).hexdigest()[:8]
    return f'vt-{slug}-{lane}'


def provider_hold_path() -> Path:
    return Path(os.environ.get('VIDEO_TEAM_PROVIDER_HOLD') or DEFAULT_PROVIDER_HOLD).expanduser()


def hold_refusal() -> str:
    """'' or the refusal: an existing (even unreadable) machine hold stops every browser action."""
    path = provider_hold_path()
    if not path.exists():
        return ''
    try:
        reason = json.loads(path.read_text(encoding='utf-8')).get('reason') or 'HOLD'
    except (OSError, ValueError, AttributeError):
        reason = 'UNREADABLE_HOLD_FILE'
    return f'PROVIDER_HOLD: {reason} at {path} — touch nothing; the user clears it after handling the warning'


@contextlib.contextmanager
def _file_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a+') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


# --- transport ----------------------------------------------------------------

def run_node(code: str, timeout: float = 90):
    """Run one ego-browser Node script and return the single marked JSON value."""
    if not Path(CLI).is_file():
        raise BridgeError('EGO_BROWSER_UNAVAILABLE: ego-browser CLI missing at ' + CLI
                          + ' — install/onboard ego lite (ego-browser skill)')
    try:
        p = subprocess.run([CLI, 'nodejs'], input=code, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise BridgeError('EGO_CLI_TRANSPORT_TIMEOUT: observe the same space before any retry; '
                          'never replay a mutation') from exc
    except OSError as exc:
        raise BridgeError('EGO_CLI_TRANSPORT_ERROR: ' + str(exc)) from exc
    # ego-browser prints script console output on stdout or stderr depending on version; scan both.
    lines = (p.stdout or '').splitlines() + (p.stderr or '').splitlines()
    matches = [line.split(MARKER, 1)[1] for line in lines if line.startswith(MARKER)]
    if p.returncode and not matches:
        raise BridgeError('EGO_CLI_CONTROL_FAILED: ' + (p.stderr or p.stdout)[-500:])
    if len(matches) != 1:
        raise BridgeError('EGO_CLI_RESULT_MISSING_OR_AMBIGUOUS: ' + (p.stderr or p.stdout)[-300:])
    try:
        value = json.loads(matches[0])
    except (ValueError, TypeError) as exc:
        raise BridgeError('EGO_CLI_RESULT_INVALID_JSON') from exc
    if isinstance(value, dict) and '__ego_bridge_error' in value:
        raise BridgeError(str(value['__ego_bridge_error']))
    return value


_PRELUDE = r'''const __MARK = %(marker)s;
const __out = v => console.log(__MARK + JSON.stringify(v === undefined ? null : v));
const __err = e => __out({__ego_bridge_error: String((e && e.code ? e.code + ': ' : '') + ((e && e.message) || e))});
'''

_SAME_JS = r'''const EXPECT = %(expect)s;
const same = raw => { try {
  const u = new URL(String(raw));
  if (u.protocol !== 'https:' || u.host !== EXPECT.host || u.pathname !== EXPECT.path) return false;
  if (EXPECT.session === null) return true;
  const ids = u.searchParams.getAll('sessionId');
  return ids.length === 1 && ids[0] === EXPECT.session;
} catch { return false; } };
'''


def load_binding(binding_path: Path | None = None) -> tuple[Path, dict]:
    raw = str(binding_path or os.environ.get(ENV_BINDING) or os.environ.get(LEGACY_ENV_BINDING) or '')
    path = Path(raw).expanduser() if raw else None
    if path is None or not path.is_file():
        raise BridgeError('BROWSER_BINDING_REQUIRED: run ego_bridge.py bind for this project lane')
    try:
        binding = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise BridgeError('BROWSER_BINDING_UNREADABLE') from exc
    if not isinstance(binding, dict):
        raise BridgeError('BROWSER_BINDING_UNREADABLE')
    if binding.get('version') in LEGACY_VERSIONS:
        raise BridgeError('BROWSER_REBIND_REQUIRED: legacy Aside binding; run ego_bridge.py bind '
                          '--project <p> --lane <lane> --session-url <same session URL>')
    if binding.get('version') != VERSION:
        raise BridgeError('BROWSER_BINDING_VERSION_MISMATCH')
    for key in ('project', 'lane', 'space_id', 'space_name', 'page_label', 'session_url'):
        if binding.get(key) in (None, ''):
            raise BridgeError('BROWSER_BINDING_FIELD_MISSING: ' + key)
    if not re.fullmatch(r'p[0-9]+', str(binding['page_label'])) or type(binding['space_id']) is not int:
        raise BridgeError('BROWSER_BINDING_FIELD_INVALID')
    page_identity(binding['session_url'])
    return path.resolve(), binding


def binding_script(binding: dict, body: str) -> str:
    """Node script: verify the bound space/page/session, then run ``body`` (JS returning a value)
    with ``task`` and ``page`` in scope."""
    expect = page_identity(binding['session_url'])
    return (_PRELUDE % {'marker': json.dumps(MARKER)}) + r'''try {
''' + (_SAME_JS % {'expect': json.dumps(expect)}) + r'''const SPACE_ID = %(space)s, SPACE_NAME = %(name)s, LABEL = %(label)s;
const entry = (await listTaskSpaces()).find(s => s.id === SPACE_ID);
if (!entry) throw new Error('EGO_BOUND_SPACE_MISSING');
if (entry.name !== SPACE_NAME) throw new Error('EGO_BOUND_SPACE_RENAMED');
if (entry.ownership !== 'agent') throw new Error('EGO_SPACE_UNDER_USER_CONTROL: ' + entry.ownership);
const task = await taskSpace(SPACE_ID);
const hits = (await task.tabs()).filter(t => same(t.url));
if (hits.length !== 1 || hits[0].label !== LABEL) throw new Error('EGO_BOUND_SESSION_MISSING_OR_AMBIGUOUS');
const page = task.page(LABEL);
if (!same(await page.url())) throw new Error('EGO_BOUND_SESSION_CHANGED');
const value = await (async () => { %(body)s
})();
__out(value);
} catch (error) { __err(error); }
''' % {'space': json.dumps(binding['space_id']), 'name': json.dumps(binding['space_name']),
       'label': json.dumps(binding['page_label']), 'body': body}


def _dom_guard_args(binding: dict) -> dict:
    expect = page_identity(binding['session_url'])
    return {'host': expect['host'], 'path': expect['path'], 'session': expect['session']}


_DOM_GUARD = ('const u=new URL(location.href);'
              'if(u.protocol!=="https:"||u.host!==a.host||u.pathname!==a.path||(a.session!==null&&'
              '(u.searchParams.getAll("sessionId").length!==1||u.searchParams.get("sessionId")!==a.session)))'
              'throw new Error("EGO_SESSION_CHANGED_BEFORE_DOM");')


def act(body: str, binding_path: Path | None = None, *, timeout: float = 90):
    """Run ego Page/TaskSpace API code (``page``, ``task`` in scope) on the bound page."""
    _path, binding = load_binding(binding_path)
    if hold_refusal():
        raise BridgeError(hold_refusal())
    return run_node(binding_script(binding, body), timeout=timeout)


def browser_js(js: str, binding_path: Path | None = None, *, require_active: bool = False,
               require_focused: bool = True) -> tuple[int, str, str]:
    """Evaluate page JavaScript (<=15 s) in the bound page. Same (rc, out, err) shape as the
    Aside bridge; ``require_active``/``require_focused`` are accepted for compatibility and
    ignored: an ego space page never needs window focus."""
    del require_active, require_focused
    try:
        _path, binding = load_binding(binding_path)
        if hold_refusal():
            return 3, '', hold_refusal()
        args = dict(_dom_guard_args(binding), code=js)
        body = ('return await page.evaluate((a) => {' + _DOM_GUARD + 'return (0,eval)(a.code);}, '
                + json.dumps(args, ensure_ascii=False) + ');')
        result = run_node(binding_script(binding, body))
        return 0, result if isinstance(result, str) else json.dumps(result, ensure_ascii=False), ''
    except (BridgeError, OSError, KeyError, TypeError) as exc:
        return 3, '', str(exc)


def wait_js(condition: str, timeout_ms: int = 8000, binding_path: Path | None = None):
    """Poll ``condition`` (a JS function body returning a truthy value) from Node until truthy or
    timeout; each evaluate stays far below ego's 15 s cap. Returns the value or None."""
    _path, binding = load_binding(binding_path)
    if hold_refusal():
        raise BridgeError(hold_refusal())
    args = dict(_dom_guard_args(binding), cond=condition)
    body = ('const a = ' + json.dumps(args, ensure_ascii=False) + ';'
            'const t0 = Date.now(); let v = null;'
            'while (Date.now() - t0 < ' + str(int(timeout_ms)) + ') {'
            ' v = await page.evaluate((a) => {' + _DOM_GUARD + 'return (0,eval)("(()=>{" + a.cond + "})()");}, a);'
            ' if (v) return v; await page.waitForTimeout(250); }'
            'return null;')
    return run_node(binding_script(binding, body), timeout=timeout_ms / 1000 + 60)


# --- binding ------------------------------------------------------------------

def _login_probe_js() -> str:
    return r'''await page.evaluate(() => {
  const host = location.host, path = location.pathname;
  const text = (document.body && document.body.innerText || '').slice(0, 4000);
  const buttons = [...document.querySelectorAll('a,button')].filter(e => e.getClientRects().length)
    .map(e => (e.innerText || '').trim().toLowerCase());
  if (host === 'app.runwayml.com')
    return path.includes('/teams/guest/') || buttons.includes('login') || buttons.includes('log in');
  if (host === 'suno.com') return (buttons.includes('sign in') || buttons.includes('sign up')) && !text.includes('Library');
  return /\b(sign in|log in)\b/i.test(buttons.join(' ')) && !/sign out|log out/i.test(text);
})'''


def _lease_path(identity: dict) -> Path:
    key = f"{identity['host']}{identity['path']}?sessionId={identity['session']}"
    return LEASE_DIR / (hashlib.sha256(key.encode()).hexdigest()[:20] + '.json')


def _lease_holder_live(lease: dict) -> bool:
    """A lease counts while its holder's binding still names that session."""
    try:
        binding = json.loads((Path(lease['project']) / 'lanes' / lease['lane'] / BINDING_NAME).read_text(encoding='utf-8'))
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return binding.get('session_url') == lease.get('session_url')


def acquire_session_lease(project: Path, lane: str, session_url: str, space: str) -> dict | None:
    """One Runway session per lane space machine-wide; returns the lease (None for non-Runway)."""
    identity = page_identity(session_url)
    if identity['session'] is None:
        return None
    path = _lease_path(identity)
    with _file_lock(LEASE_DIR / '.lock'):
        if path.is_file():
            try:
                held = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                held = {}
            same = held.get('project') == str(project) and held.get('lane') == lane
            if held and not same and _lease_holder_live(held):
                raise BridgeError(f"EGO_SESSION_LEASED: {held.get('project')} / {held.get('lane')} already drives this "
                                  'Runway session; use another session (one session per lane space)')
        lease = {'project': str(project), 'lane': lane, 'space_name': space, 'session_url': session_url,
                 'leased_at': _now()}
        _write_json_atomic(path, lease)
    return lease


def release_session_lease(binding: dict) -> None:
    try:
        identity = page_identity(binding['session_url'])
    except BridgeError:
        return
    if identity['session'] is None:
        return
    path = _lease_path(identity)
    with _file_lock(LEASE_DIR / '.lock'):
        try:
            held = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return
        if held.get('project') == binding['project'] and held.get('lane') == binding['lane']:
            path.unlink(missing_ok=True)


def bind(project: Path, lane: str, session_url: str, *, open_url: bool = False,
         name: str | None = None) -> dict:
    project = Path(project).expanduser().resolve()
    if not (project / 'manifest.json').is_file():
        raise BridgeError('BROWSER_PROJECT_MANIFEST_REQUIRED')
    if lane not in LANES:
        raise BridgeError('BROWSER_LANE_INVALID: ' + lane)
    expect = page_identity(session_url)
    sname = name or space_name(project, lane)
    if hold_refusal():
        raise BridgeError(hold_refusal())
    acquire_session_lease(project, lane, session_url, sname)
    script = (_PRELUDE % {'marker': json.dumps(MARKER)}) + 'try {\n' + (_SAME_JS % {'expect': json.dumps(expect)}) + r'''
const NAME = %(name)s, URL_ = %(url)s, OPEN = %(open)s;
const BLANK = %(blank)s, PREFIX = %(prefix)s;
const isBlank = u => BLANK.includes(u || '') || PREFIX.some(p => String(u || '').startsWith(p));
const entry = (await listTaskSpaces()).find(s => s.name === NAME);
if (entry && entry.ownership !== 'agent') throw new Error('EGO_SPACE_UNDER_USER_CONTROL: ' + entry.ownership + ' (ask the user; resume with ego_bridge.py resume)');
const task = await taskSpace(entry ? entry.id : NAME);
let tabs = await task.tabs();
let hits = tabs.filter(t => same(t.url));
let opened = false;
if (hits.length === 0 && OPEN) {
  // Navigate only a blank managed page of this lane's own space; never repurpose a page with other work.
  const blank = tabs.filter(t => t.label && isBlank(t.url));
  if (blank.length < 1) throw new Error('EGO_BIND_NO_BLANK_PAGE: this space already shows other pages; ask the director');
  await task.page(blank[0].label).goto(URL_, {timeout: 60000});
  await task.page(blank[0].label).waitForTimeout(2500);
  opened = true;
  tabs = await task.tabs();
  hits = tabs.filter(t => same(t.url));
}
if (hits.length !== 1) {
  const p = tabs.find(t => t.label) ;
  const loginNeeded = p ? await (async () => { const page = task.page(p.label); return %(login)s; })() : null;
  throw new Error((loginNeeded ? 'LOGIN_REQUIRED: ' : 'EGO_BIND_SESSION_NOT_FOUND_OR_AMBIGUOUS: ') + JSON.stringify(tabs.map(t => ({label: t.label || null, url: t.url}))));
}
let label = hits[0].label;
if (!label) label = (await task.adopt(hits[0].page)).label;
const page = task.page(label);
if (!same(await page.url())) throw new Error('EGO_BIND_OBSERVATION_MISMATCH');
const loginNeeded = %(login)s;
__out({space_id: task.spaceId, space_name: NAME, page_label: label, url: await page.url(),
       title: await page.title(), opened, login_required: !!loginNeeded});
} catch (error) { __err(error); }
''' % {'name': json.dumps(sname), 'url': json.dumps(session_url), 'open': 'true' if open_url else 'false',
       'blank': json.dumps(list(BLANK_URLS)), 'prefix': json.dumps(list(BLANK_PREFIXES)),
       'login': _login_probe_js()}
    observed = run_node(script, timeout=150)
    if observed.get('login_required'):
        raise BridgeError('LOGIN_REQUIRED: the user signs in inside ego lite space ' + sname
                          + ' (ego_bridge.py handoff), then the lane re-runs bind')
    if page_identity(observed['url']) != expect:
        raise BridgeError('EGO_BIND_OBSERVATION_MISMATCH')
    binding = {'version': VERSION, 'transport': 'ego-browser', 'project': str(project), 'lane': lane,
               'space_id': observed['space_id'], 'space_name': sname, 'page_label': observed['page_label'],
               'session_url': session_url, 'bound_at': _now(), 'opened_by_bind': bool(observed.get('opened'))}
    out = project / 'lanes' / lane / BINDING_NAME
    out.parent.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(out, binding)
    return {'ok': True, 'binding': str(out), 'space_id': binding['space_id'], 'space_name': sname,
            'page_label': binding['page_label'], 'title': observed.get('title'),
            'opened': bool(observed.get('opened'))}


def require_project(project: Path | None = None, prompt_file: Path | None = None) -> dict:
    _path, binding = load_binding()
    bound = Path(binding['project']).expanduser().resolve()
    if project is not None and Path(project).expanduser().resolve() != bound:
        raise BridgeError('BROWSER_BINDING_PROJECT_MISMATCH')
    if prompt_file is not None and not Path(prompt_file).resolve().is_relative_to(bound):
        raise BridgeError('BROWSER_PROMPT_OUTSIDE_BOUND_PROJECT')
    return binding


def default_binding(project: Path, lane: str = 'seedance') -> Path:
    """Project-local binding path; a leftover Aside binding is reported, never reused."""
    project = Path(project).expanduser().resolve()
    path = project / 'lanes' / lane / BINDING_NAME
    if not path.is_file() and (project / 'lanes' / lane / LEGACY_BINDING_NAME).is_file():
        raise BridgeError('BROWSER_REBIND_REQUIRED: only a legacy Aside binding exists; run ego_bridge.py bind '
                          f'--project {project} --lane {lane} --session-url <same session URL> --open')
    return path


# --- read-only observation ----------------------------------------------------

OBSERVE_JS = r"""(() => {
 const visible = e => e.getClientRects().length > 0;
 const dialogs = [...document.querySelectorAll('[role="dialog"], [role="alertdialog"], dialog[open], [aria-modal="true"]')].filter(visible);
 const assetSelector = dialogs.some(e => e.getAttribute('aria-label') === 'Asset selector');
 const editors = [...document.querySelectorAll('[contenteditable][data-lexical-editor]')].filter(visible);
 const buttons = [...document.querySelectorAll('button')].filter(visible);
 const slots = buttons.map(e => (e.getAttribute('aria-label') || '').match(/^View (Image|Video|Audio) (\d+) larger$/)).filter(Boolean).map(m => ({modality:m[1], index:Number(m[2])}));
 const generate = buttons.filter(e => (e.getAttribute('aria-label') || e.innerText || '').trim() === 'Generate');
 return {schema:1, surface:assetSelector?'ASSET_SELECTOR':dialogs.length?'DIALOG':editors.length===1?'COMPOSER':'UNKNOWN',
  dialog_count:dialogs.length, editor_count:editors.length,
  prompt_characters:editors.length===1?(editors[0].textContent || '').length:null,
  references:slots.slice(0,32), references_truncated:slots.length>32,
  generate:{count:generate.length, enabled:generate.length===1?!generate[0].disabled && generate[0].getAttribute('aria-disabled')!=='true':null},
  native_chooser:'NOT_OBSERVED_BY_DOM'};
})()"""


def validate_observation(value):
    if not isinstance(value, dict) or value.get('schema') != 1:
        raise BridgeError('EGO_OBSERVATION_INVALID')
    if value.get('surface') not in {'ASSET_SELECTOR', 'DIALOG', 'COMPOSER', 'UNKNOWN'}:
        raise BridgeError('EGO_OBSERVATION_INVALID_SURFACE')
    for key in ('dialog_count', 'editor_count'):
        if type(value.get(key)) is not int or value[key] < 0:
            raise BridgeError('EGO_OBSERVATION_INVALID_COUNT')
    chars = value.get('prompt_characters')
    if chars is not None and (type(chars) is not int or chars < 0):
        raise BridgeError('EGO_OBSERVATION_INVALID_LENGTH')
    refs = value.get('references')
    if not isinstance(refs, list) or len(refs) > 32 or type(value.get('references_truncated')) is not bool:
        raise BridgeError('EGO_OBSERVATION_INVALID_REFERENCES')
    clean = []
    for ref in refs:
        if (not isinstance(ref, dict) or ref.get('modality') not in ('Image', 'Video', 'Audio')
                or type(ref.get('index')) is not int or ref['index'] < 1):
            raise BridgeError('EGO_OBSERVATION_INVALID_REFERENCE')
        clean.append({'modality': ref['modality'], 'index': ref['index']})
    generate = value.get('generate')
    if (not isinstance(generate, dict) or type(generate.get('count')) is not int or generate['count'] < 0
            or (generate.get('enabled') is not None and type(generate.get('enabled')) is not bool)):
        raise BridgeError('EGO_OBSERVATION_INVALID_GENERATE')
    return {k: value[k] for k in ('surface', 'dialog_count', 'editor_count', 'prompt_characters',
                                  'references_truncated')} | {
        'references': clean, 'generate': {'count': generate['count'], 'enabled': generate.get('enabled')},
        'native_chooser': 'NOT_OBSERVED_BY_DOM'}


def observe(binding_path: Path, record: bool = False) -> dict:
    binding_path, binding = load_binding(binding_path)
    project = Path(binding['project']).expanduser().resolve()
    if record and (binding_path != project / 'lanes' / binding['lane'] / BINDING_NAME
                   or not (project / 'manifest.json').is_file()):
        raise BridgeError('EGO_OBSERVATION_RECORD_PROJECT_MISMATCH')
    before = binding_path.read_bytes()
    rc, out, err = browser_js(OBSERVE_JS, binding_path)
    if rc:
        raise BridgeError(err or 'EGO_OBSERVATION_FAILED')
    value = validate_observation(json.loads(out))
    receipt = {'schema': 'browser_ui_observation_v1', 'transport': 'ego-browser', 'ok': True,
               'observed_at': _now(), 'binding_sha256': hashlib.sha256(before).hexdigest(),
               'read_only': True, 'execution_authorized': False, 'provider_acceptance_verified': False,
               **value}
    if binding_path.read_bytes() != before:
        raise BridgeError('EGO_BINDING_CHANGED_DURING_OBSERVATION')
    if record:
        _write_json_atomic(project / 'lanes' / binding['lane'] / 'ui_observation.json', receipt)
    return receipt


def snapshot(binding_path: Path | None = None, full: bool = False) -> str:
    opts = '{scope: "full_page"}' if full else ''
    return act(f'return await page.snapshot({opts});', binding_path)


def screenshot(binding_path: Path | None, out: Path) -> str:
    out = Path(out).expanduser()
    if not out.is_absolute():
        raise BridgeError('EGO_SCREENSHOT_PATH_MUST_BE_ABSOLUTE')
    return act('return await page.screenshot({path: %s});' % json.dumps(str(out)), binding_path)


# --- guarded mutations ----------------------------------------------------------

def _helper():
    import runway_ui_helper as h  # lazy: the helper imports this module
    return h


def _stop_on_hold_or_warning(binding: dict, binding_path: Path, where: str) -> dict | None:
    """PROVIDER_HOLD or a visible account/automation warning → stop before touching anything."""
    h = _helper()
    hold = h.read_provider_hold()
    if hold is not None:
        return {'ok': False, 'exit': HOLD_EXIT, **h.provider_hold_result(hold)}
    rc, out, err = browser_js(h.WARNING_TEXT_JS, binding_path)
    if rc:
        raise BridgeError(err)
    found = h.detect_account_warning(*h.parse_warning_payload(out))
    if found:
        result = h.account_warning_result(found, binding['project'], None, where)
        return {'ok': False, 'exit': WARNING_EXIT, **result}
    return None


def _forbidden_click(selector: str) -> bool:
    return bool(re.search(r'generate|create|submit|publish|upload|buy|purchase|upgrade|subscribe|delete|remove account',
                          selector, re.I))


def click(selector: str, binding_path: Path | None = None, label: str = 'video team step') -> dict:
    """One guarded click. Generate/Create/Submit/purchase/delete-like targets are refused here:
    Generate goes only through run_block.py generate-once."""
    if _forbidden_click(selector) or _forbidden_click(label):
        raise BridgeError('EGO_CLICK_TARGET_FORBIDDEN: Generate/submit/purchase/delete never go through click')
    path, binding = load_binding(binding_path)
    stop = _stop_on_hold_or_warning(binding, path, 'click')
    if stop:
        return stop
    receipt = act('const r = await page.click(%s, {label: %s}); return {ok: true, popups: (r && r.popups) || [], '
                  'dialog: (r && r.dialog) || null};' % (json.dumps(selector), json.dumps(label[:40])), path)
    return receipt


def fill(selector: str, text: str, binding_path: Path | None = None) -> dict:
    path, binding = load_binding(binding_path)
    stop = _stop_on_hold_or_warning(binding, path, 'fill')
    if stop:
        return stop
    return act('await page.fill(%s, %s); return {ok: true};' % (json.dumps(selector), json.dumps(text)), path)


def press(key: str, binding_path: Path | None = None, selector: str | None = None) -> dict:
    if re.search(r'enter|return', key, re.I) and selector is None:
        raise BridgeError('EGO_PRESS_ENTER_NEEDS_SELECTOR: Enter must target an exact field, never the page')
    path, binding = load_binding(binding_path)
    stop = _stop_on_hold_or_warning(binding, path, 'press')
    if stop:
        return stop
    if selector:
        return act('await page.press(%s, %s); return {ok: true};' % (json.dumps(selector), json.dumps(key)), path)
    return act('await page.keyboard.press(%s); return {ok: true};' % json.dumps(key), path)


def submit_once(selector: str, key: str, binding_path: Path | None = None, *, dry_run: bool = False,
                label: str = 'submit once') -> dict:
    """Exactly-once generation submit for Suno/Flow/Seedream-image lanes (Runway Seedance video
    uses run_block.py generate-once, which also runs the shelf preflight). ``key`` names the one generation (e.g. ``song-set-1``); a key
    already in ``lanes/<lane>/submit_intents.jsonl`` is refused whatever its outcome, so an
    uncertain click is reconciled on the board, never replayed."""
    if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,80}', key or ''):
        raise BridgeError('SUBMIT_KEY_INVALID')
    path, binding = load_binding(binding_path)
    if binding['lane'] == 'seedance':
        raise BridgeError('SUBMIT_ONCE_NOT_FOR_SEEDANCE: use runway_ui_helper.py generate-once')
    intents = Path(binding['project']) / 'lanes' / binding['lane'] / 'submit_intents.jsonl'
    if intents.is_file() and any(json.loads(line).get('key') == key
                                 for line in intents.read_text(encoding='utf-8').splitlines() if line.strip()):
        raise BridgeError('SUBMIT_ALREADY_ATTEMPTED: ' + key + ' — read the board; never click it again')
    stop = _stop_on_hold_or_warning(binding, path, 'submit-once')
    if stop:
        return stop
    if dry_run:
        # Resolve the exact target without clicking: hover requires exactly one actionable match.
        found = act('await page.waitForSelector(%s, {state: "visible", timeout: 5000});'
                    'await page.hover(%s, {label: "check submit target"}); return {ok: true, target_unique: true};'
                    % (json.dumps(selector), json.dumps(selector)), path)
        return {'ok': True, 'dry_run': True, 'key': key, 'selector': selector, **found}
    _append_jsonl(intents, {'ts': _now(), 'state': 'CLICKING', 'key': key, 'selector': selector})
    try:
        value = act('const r = await page.click(%s, {label: %s}); return {ok: true, dialog: (r && r.dialog) || null};'
                    % (json.dumps(selector), json.dumps(label[:40])), path)
    except BridgeError as exc:
        _append_jsonl(intents, {'ts': _now(), 'state': 'UNCERTAIN', 'key': key, 'error': str(exc)[:300]})
        raise
    _append_jsonl(intents, {'ts': _now(), 'state': 'CLICKED', 'key': key})
    return {**value, 'key': key, 'next_action': 'confirm the new item on the board and record it; never re-click'}


def _upload_root() -> Path:
    return Path(os.environ.get('RUNWAY_UPLOAD_ALIAS_ROOT') or UPLOAD_ALIAS_ROOT).expanduser()


def _attempts_path(binding: dict | None = None) -> Path:
    """Machine-wide (one Runway account): concurrent lanes must see each other's sends."""
    del binding
    return _upload_root() / UPLOAD_ATTEMPTS_NAME


def _append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + '\n')
        handle.flush()
        os.fsync(handle.fileno())


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def upload_guard(file_path: Path, binding: dict, *, confirm_not_uploaded: bool = False) -> dict:
    """Pure checks before a background upload; returns {'sha256', 'name'} or raises."""
    file_path = Path(file_path).expanduser()
    if not file_path.is_absolute() or not file_path.is_file():
        raise BridgeError('UPLOAD_FILE_MISSING_OR_RELATIVE')
    project = Path(binding['project']).expanduser().resolve()
    root = _upload_root().resolve()
    if not file_path.resolve().is_relative_to(root / project.name):
        raise BridgeError(f'UPLOAD_OUTSIDE_BUNDLE: only files of {root / project.name}/<BLOCK>/ (prepare-upload-bundle)')
    if file_path.is_symlink():
        raise BridgeError('UPLOAD_SYMLINK_REFUSED')
    # prepare-upload-bundle names files RW_<SHA12 uppercase hex>.<ext>; older/ad-hoc bundles used lowercase hex
    match = re.fullmatch(r'RW_([0-9A-Fa-f]{12})(\.[A-Za-z]+)', file_path.name)
    if not match or match.group(2).lower() not in UPLOAD_EXTENSIONS:
        raise BridgeError('UPLOAD_NAME_NOT_RW_SHA12')
    digest = _sha256(file_path)
    if digest[:12].upper() != match.group(1).upper():
        raise BridgeError('UPLOAD_NAME_HASH_MISMATCH')
    reason = _helper().upload_block_reason(file_path)
    if reason:
        raise BridgeError(reason)
    if not confirm_not_uploaded:
        attempts = _attempts_path(binding)
        rows = []
        if attempts.is_file():
            for line in attempts.read_text(encoding='utf-8').splitlines():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
        if any(r.get('sha256') == digest for r in rows):
            raise BridgeError('UPLOAD_ATTEMPT_UNRESOLVED: these bytes were already sent once. Open Asset selector > '
                              f'Uploads and search {file_path.name}; a row → record-runway-attach --how uploaded and '
                              'select it; only if no row exists re-run upload with --confirm-not-uploaded')
    return {'sha256': digest, 'name': file_path.name}


def upload(file_path: Path, binding_path: Path | None = None, *, confirm_not_uploaded: bool = False,
           block: str = '') -> dict:
    """Background upload of one RW_ bundle file into the Asset selector's file input."""
    path, binding = load_binding(binding_path)
    if not SITES.get(urlparse(binding['session_url']).netloc) == 'runway':
        raise BridgeError('UPLOAD_RUNWAY_ONLY')
    stop = _stop_on_hold_or_warning(binding, path, 'upload')
    if stop:
        return stop
    attempts = _attempts_path(binding)
    # Check-and-claim under one machine-wide lock: a parallel lane sending the same bytes sees
    # this SENDING row and gets UPLOAD_ATTEMPT_UNRESOLVED instead of a duplicate upload.
    with _file_lock(_upload_root() / '_upload_attempts.lock'):
        checked = upload_guard(file_path, binding, confirm_not_uploaded=confirm_not_uploaded)
        _append_jsonl(attempts, {'ts': _now(), 'state': 'SENDING', 'block': block,
                                 'project': binding['project'], 'lane': binding['lane'], **checked})
    selector_input = ASSET_SELECTOR + ' input[type=file]'
    body = r'''
const SEL = %(sel)s, INPUT = %(input)s, FILE = %(file)s;
const has = () => page.evaluate((s) => !!document.querySelector(s), SEL);
if (!(await has())) {
  await page.evaluate(() => {
    const t = [...document.querySelectorAll('button[data-tour-target="tool-add-reference"],[aria-label="Add an image reference"]')]
      .filter(e => e.getClientRects().length);
    if (t.length) t[0].click();
  });
  await page.waitForSelector(SEL, {state: 'visible', timeout: 10000});
}
await page.waitForSelector(INPUT, {state: 'attached', timeout: 10000});
const count = await page.evaluate((s) => document.querySelectorAll(s).length, INPUT);
if (count !== 1) throw new Error('UPLOAD_FILE_INPUT_AMBIGUOUS: ' + count);
await page.setInputFiles(INPUT, [FILE]);
return {ok: true, input_count: count};
''' % {'sel': json.dumps(ASSET_SELECTOR), 'input': json.dumps(selector_input), 'file': json.dumps(str(Path(file_path).expanduser()))}
    try:
        value = act(body, path, timeout=120)
    except BridgeError as exc:
        _append_jsonl(attempts, {'ts': _now(), 'state': 'UNCERTAIN', 'error': str(exc)[:300], 'block': block, **checked})
        raise
    _append_jsonl(attempts, {'ts': _now(), 'state': 'SENT', 'block': block, **checked})
    return {'ok': True, **checked, **value,
            'next_action': 'verify the enlarged slot image, then runway_ui_helper.py record-runway-attach '
                           f'--path {file_path} --name {checked["name"]} --how uploaded'}


def download(selector: str, dest: Path, binding_path: Path | None = None, timeout_ms: int = 60000) -> dict:
    """Arm the download event, click one exact download control, save into project media/."""
    path, binding = load_binding(binding_path)
    dest = Path(dest).expanduser()
    project = Path(binding['project']).expanduser().resolve()
    if not dest.is_absolute() or not dest.resolve().is_relative_to(project / 'media'):
        raise BridgeError('DOWNLOAD_DEST_OUTSIDE_PROJECT_MEDIA')
    if dest.suffix.lower() not in DOWNLOAD_EXTENSIONS:
        raise BridgeError('DOWNLOAD_EXTENSION_NOT_ALLOWED')
    if dest.exists():
        raise BridgeError('DOWNLOAD_DEST_EXISTS: never overwrite media')
    if re.search(r'generate|create|submit|delete', selector, re.I):
        raise BridgeError('EGO_CLICK_TARGET_FORBIDDEN')
    stop = _stop_on_hold_or_warning(binding, path, 'download')
    if stop:
        return stop
    body = r'''
const waiting = page.waitForEvent("download", {timeout: %(t)d});
await page.click(%(sel)s, {label: "download finished clip"});
const d = await waiting;
await d.saveAs(%(dest)s);
return {ok: true, url_host: (() => { try { return new URL(d.url()).host; } catch { return null; } })(),
        suggested_filename: d.suggestedFilename()};
''' % {'t': int(timeout_ms), 'sel': json.dumps(selector), 'dest': json.dumps(str(dest))}
    value = act(body, path, timeout=timeout_ms / 1000 + 90)
    if not dest.is_file() or dest.stat().st_size == 0:
        raise BridgeError('DOWNLOAD_FILE_MISSING_AFTER_SAVE')
    return {**value, 'path': str(dest), 'bytes': dest.stat().st_size, 'sha256': _sha256(dest),
            'next_action': 'ffprobe, register in media registry, then mark the job downloaded'}


def handoff(binding_path: Path | None, reason: str) -> dict:
    """Give the lane's space to the user (login/CAPTCHA/2FA/permission) and stop."""
    path, binding = load_binding(binding_path)
    script = (_PRELUDE % {'marker': json.dumps(MARKER)}) + r'''try {
const entry = (await listTaskSpaces()).find(s => s.id === %(id)s);
if (!entry || entry.name !== %(name)s) throw new Error('EGO_BOUND_SPACE_MISSING');
if (entry.ownership !== 'agent') { __out({ok: true, already: entry.ownership}); }
else { const task = await taskSpace(%(id)s); await task.handOff(); __out({ok: true, handed_off: true}); }
} catch (error) { __err(error); }
''' % {'id': json.dumps(binding['space_id']), 'name': json.dumps(binding['space_name'])}
    value = run_node(script)
    return {**value, 'space_name': binding['space_name'], 'reason': reason,
            'user_action': f'ego lite에서 “{binding["space_name"]}” Space를 열어 {reason}을(를) 직접 마친 뒤 '
                           '“완료”라고 알려 달라. 그 다음 ego_bridge.py resume.'}


def resume(binding_path: Path | None) -> dict:
    """After the user confirmed, take the delegated space back and re-verify the binding."""
    path, binding = load_binding(binding_path)
    script = (_PRELUDE % {'marker': json.dumps(MARKER)}) + r'''try {
const entry = (await listTaskSpaces()).find(s => s.id === %(id)s);
if (!entry || entry.name !== %(name)s) throw new Error('EGO_BOUND_SPACE_MISSING');
if (entry.ownership === 'agentDelegatedToUser') await takeOverTaskSpace(%(id)s);
else if (entry.ownership !== 'agent') throw new Error('EGO_SPACE_UNDER_USER_CONTROL: ' + entry.ownership);
__out({ok: true, ownership_before: entry.ownership});
} catch (error) { __err(error); }
''' % {'id': json.dumps(binding['space_id']), 'name': json.dumps(binding['space_name'])}
    value = run_node(script)
    rc, out, err = browser_js('JSON.stringify({title: document.title})', path)
    if rc:
        raise BridgeError(err)
    return {**value, 'verified': json.loads(out)}


def release(binding_path: Path | None) -> dict:
    """Project finished: close the lane's space (all its pages) and retire the binding."""
    path, binding = load_binding(binding_path)
    script = (_PRELUDE % {'marker': json.dumps(MARKER)}) + r'''try {
const entry = (await listTaskSpaces()).find(s => s.id === %(id)s);
if (!entry) { __out({ok: true, already_closed: true}); }
else if (entry.ownership !== 'agent' || entry.name !== %(name)s) throw new Error('EGO_SPACE_NOT_OURS');
else { const task = await taskSpace(%(id)s); await task.finish({keep: []}); __out({ok: true, closed: true}); }
} catch (error) { __err(error); }
''' % {'id': json.dumps(binding['space_id']), 'name': json.dumps(binding['space_name'])}
    value = run_node(script)
    release_session_lease(binding)
    path.replace(path.with_name('browser_binding.released.json'))
    return value


def spaces() -> list:
    script = (_PRELUDE % {'marker': json.dumps(MARKER)}) + r'''try {
__out((await listTaskSpaces()).map(s => ({id: s.id, name: s.name, ownership: s.ownership})));
} catch (error) { __err(error); }
'''
    return run_node(script)


def _write_json_atomic(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, prefix='.' + path.name + '-',
                                         delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    b = sub.add_parser('bind', help='bind this lane to its own ego space + exact session page')
    b.add_argument('--project', type=Path, required=True)
    b.add_argument('--lane', default='seedance', choices=LANES)
    b.add_argument('--session-url', required=True)
    b.add_argument('--open', action='store_true', help='navigate a blank page of the lane space to the URL')
    sub.add_parser('spaces', help='read-only list of ego spaces')
    for name, helptext in (('verify', 'read title/url through the guarded binding'),
                           ('observe', 'one guarded read-only composer observation'),
                           ('snapshot', 'accessibility snapshot of the bound page'),
                           ('screenshot', 'PNG of the bound page'),
                           ('js', 'evaluate page JS (<=15 s) in the bound page'),
                           ('wait', 'poll a JS condition body until truthy'),
                           ('click', 'one guarded click (never Generate/submit/purchase/delete)'),
                           ('fill', 'fill one exact field'), ('press', 'press one key'),
                           ('submit-once', 'exactly-once generation click for Suno/Flow (key-ledgered)'),
                           ('upload', 'background upload of one RW_ bundle file (Runway)'),
                           ('download', 'click one download control, save under project media/'),
                           ('handoff', 'give the space to the user for login/CAPTCHA/2FA'),
                           ('resume', 'take the space back after the user confirmed'),
                           ('release', 'project done: close the lane space')):
        s = sub.add_parser(name, help=helptext)
        s.add_argument('--binding', type=Path)
        if name == 'observe':
            s.add_argument('--record', action='store_true')
        if name == 'snapshot':
            s.add_argument('--full', action='store_true')
        if name == 'screenshot':
            s.add_argument('--out', type=Path, required=True)
        if name in ('js', 'wait'):
            s.add_argument('--code', required=True)
        if name == 'wait':
            s.add_argument('--timeout-ms', type=int, default=8000)
        if name in ('click', 'fill', 'download', 'submit-once'):
            s.add_argument('--selector', required=True)
        if name == 'submit-once':
            s.add_argument('--key', required=True)
            s.add_argument('--dry-run', action='store_true')
        if name == 'click':
            s.add_argument('--label', default='video team step')
        if name == 'fill':
            s.add_argument('--text', required=True)
        if name == 'press':
            s.add_argument('--key', required=True)
            s.add_argument('--selector')
        if name == 'upload':
            s.add_argument('--file', type=Path, required=True)
            s.add_argument('--block', default='')
            s.add_argument('--confirm-not-uploaded', action='store_true')
        if name == 'download':
            s.add_argument('--dest', type=Path, required=True)
        if name == 'handoff':
            s.add_argument('--reason', required=True)
    args = p.parse_args()
    try:
        if args.cmd == 'bind':
            value = bind(args.project, args.lane, args.session_url, open_url=args.open)
        elif args.cmd == 'spaces':
            value = spaces()
        elif args.cmd == 'verify':
            rc, out, err = browser_js('JSON.stringify({title:document.title,url:location.href})', args.binding)
            if rc:
                raise BridgeError(err)
            value = json.loads(out)
        elif args.cmd == 'observe':
            value = observe(args.binding, args.record)
        elif args.cmd == 'snapshot':
            print(snapshot(args.binding, args.full))
            return OK_EXIT
        elif args.cmd == 'screenshot':
            value = {'ok': True, 'path': screenshot(args.binding, args.out)}
        elif args.cmd == 'js':
            rc, out, err = browser_js(args.code, args.binding)
            if rc:
                raise BridgeError(err)
            print(out)
            return OK_EXIT
        elif args.cmd == 'wait':
            value = {'ok': True, 'value': wait_js(args.code, args.timeout_ms, args.binding)}
        elif args.cmd == 'click':
            value = click(args.selector, args.binding, args.label)
        elif args.cmd == 'fill':
            value = fill(args.selector, args.text, args.binding)
        elif args.cmd == 'press':
            value = press(args.key, args.binding, args.selector)
        elif args.cmd == 'submit-once':
            value = submit_once(args.selector, args.key, args.binding, dry_run=args.dry_run)
        elif args.cmd == 'upload':
            value = upload(args.file, args.binding, confirm_not_uploaded=args.confirm_not_uploaded, block=args.block)
        elif args.cmd == 'download':
            value = download(args.selector, args.dest, args.binding)
        elif args.cmd == 'handoff':
            value = handoff(args.binding, args.reason)
        elif args.cmd == 'resume':
            value = resume(args.binding)
        else:
            value = release(args.binding)
    except (BridgeError, OSError, KeyError, TypeError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False))
        return CONTROL_EXIT
    print(json.dumps(value, ensure_ascii=False, indent=2))
    if isinstance(value, dict) and value.get('exit'):
        return int(value['exit'])
    return OK_EXIT


if __name__ == '__main__':
    raise SystemExit(main())
