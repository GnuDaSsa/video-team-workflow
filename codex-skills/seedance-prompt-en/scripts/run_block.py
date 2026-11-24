#!/usr/bin/env python3
"""One released shelf block -> composer armed and preflighted, in one command.

Production is copy-paste: the shelf already fixes prompt, refs and settings.
Doing it as 40-90 model-planned micro steps (each re-reading a huge context)
made a 2-minute task take 10-75 minutes. This runs the proven DOM sequence
deterministically and returns one JSON result. It never clicks Generate: the
operator then runs `generate-once` (one guarded click) after reading `READY`. It stops, without
guessing, whenever a step needs the operator: a slot that must be uploaded
through the native chooser, a setting it cannot set.

Phases (re-runnable with --start):
  attach    clear composer refs, select every slot by the ledger's names from
            Runway Uploads (or Recents, for images generated inside Runway),
            never re-uploading held bytes; verify each slot
  settings  observe model/mode/duration/ratio/resolution/audio/tier; set 15s
  paste     helper paste-prompt (all shelf/pack gates) + settings-verify
  preflight read-only eight-check preflight -> READY
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
import re
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
# Browser transport (ego lite spaces) is owned by the runtime, shared by every browser lane.
_RUNTIME_SCRIPTS = '/Users/gnudas/Documents/Codex/video-team-runtime/runtime/scripts'
if _RUNTIME_SCRIPTS not in sys.path:
    sys.path.append(_RUNTIME_SCRIPTS)
import ego_bridge  # noqa: E402

HELPER = Path(__file__).resolve().parent / 'runway_ui_helper.py'
HELPER_20 = HELPER
HELPER_25 = Path(__file__).resolve().parents[2] / 'seedance25-prompt-en' / 'scripts' / 'runway_ui_helper.py'
PHASES = ('attach', 'settings', 'paste', 'preflight')
# Visible credit label per shelf generation_tier.
TIER_LABEL = {'Explore Mode': 'Unlimited', 'Unlimited': 'Unlimited'}
SELECTOR = '[role=dialog][aria-label="Asset selector"]'


class Stop(Exception):
    def __init__(self, code: str, detail: object = None, next_action: str = ''):
        super().__init__(code)
        self.code, self.detail, self.next_action = code, detail, next_action


def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec='seconds')


class Page:
    """Bound ego-space page: DOM evaluate (<=15 s), Node-side waits and ego Page API actions.
    Space, page label and session identity are re-checked on every call (ego_bridge)."""

    def __init__(self, binding_path: Path):
        self.binding_path = binding_path
        try:
            _path, self.binding = ego_bridge.load_binding(binding_path)
        except ego_bridge.BridgeError as exc:
            raise Stop(str(exc).split(':')[0], str(exc), 'rebind: ego_bridge.py bind --project <p> --lane seedance '
                       '--session-url <same session URL> --open')

    @staticmethod
    def _stop_if_held(error: str) -> None:
        # Another lane (up to 3 run at once) saw a Runway warning: every lane stops here.
        if str(error).startswith('PROVIDER_HOLD'):
            raise Stop('PROVIDER_HOLD', str(error), 'touch nothing; ask the user (hold --clear after their confirmation)')

    def js(self, code: str):
        rc, out, err = ego_bridge.browser_js(code, self.binding_path)
        if rc:
            self._stop_if_held(err)
            raise Stop('BROWSER_DOM_CALL_FAILED', err, 'recovery-record BROWSER_CONTROL_UNAVAILABLE')
        try:
            return json.loads(out)
        except (TypeError, ValueError):
            return out

    def wait(self, condition: str, timeout_ms: int = 8000):
        """Poll a JS function body from Node (ego caps one evaluate at 15 s)."""
        try:
            return ego_bridge.wait_js(condition, timeout_ms, self.binding_path)
        except ego_bridge.BridgeError as exc:
            self._stop_if_held(str(exc))
            raise Stop('BROWSER_DOM_CALL_FAILED', str(exc), 'recovery-record BROWSER_CONTROL_UNAVAILABLE')

    def act(self, body: str):
        """ego Page API code (`page`, `task` in scope; no Playwright locators)."""
        try:
            return ego_bridge.act(body, self.binding_path)
        except ego_bridge.BridgeError as exc:
            self._stop_if_held(str(exc))
            raise Stop('BROWSER_ACTION_FAILED', str(exc), 'recovery-record BROWSER_CONTROL_UNAVAILABLE')


STATE_JS = r"""(() => {
 const vis=e=>e&&e.getClientRects().length;
 const q=s=>document.querySelector(s);
 const ed=[...document.querySelectorAll('[contenteditable][data-lexical-editor]')].filter(vis);
 const bs=[...document.querySelectorAll('button')].filter(vis);
 const gen=bs.filter(e=>e.innerText.trim()==='Generate');
 return {model:q('button[aria-label="Video models"]')?.innerText.trim()||null,
  duration:q('button[aria-label="Duration"]')?.innerText.trim()||null,
  // 2026-11-13 Runway UI: ratio+resolution share one button ("16:9 · 720p"), the multi-reference
  // checkbox became the "Input mode" radio tab, and Audio moved into the Advanced Settings popover.
  ratio:(q('button[aria-label="Aspect ratio"]')?.innerText.trim())||(q('button[aria-label="Aspect ratio and resolution"]')?.innerText.split('·')[0].trim())||null,
  resolution:(q('button[aria-label="Resolution"]')?.innerText.trim())||(q('button[aria-label="Aspect ratio and resolution"]')?.innerText.split('·')[1]?.trim())||null,
  multi_reference:q('input[value="multi-reference"]')?.checked??([...document.querySelectorAll('[role=radiogroup][aria-label="Input mode"] [role=radio]')].find(e=>e.innerText.trim()==='Reference')?.getAttribute('aria-checked')==='true'?true:null),
  audio:q('button[aria-label="Audio"]')?.getAttribute('aria-pressed')??(window.__rbAudio??null),
  tier:q('#credit-info-button')?.innerText.trim()||null,
  refs:bs.map(e=>(e.getAttribute('aria-label')||'').match(/^View Image (\d+) larger$/)).filter(Boolean).map(m=>Number(m[1])),
  prompt:ed.length===1?ed[0].innerText:null, editors:ed.length,
  dialogs:[...document.querySelectorAll('[role=dialog]')].filter(vis).map(e=>e.getAttribute('aria-label')||'dialog'),
  generate:gen.map(e=>({disabled:e.disabled||e.getAttribute('aria-disabled')==='true'})),
  alerts:[...document.querySelectorAll('[role=alert]')].filter(vis).map(e=>e.innerText).slice(0,4)};
})()"""


def _wait_js(condition: str, timeout_ms: int = 8000) -> str:
    return ('(async()=>{const t0=Date.now();while(Date.now()-t0<%d){const v=(()=>{%s})();'
            'if(v)return v;await new Promise(r=>setTimeout(r,250));}return null;})()'
            % (timeout_ms, condition))


def _image_dims(path: Path) -> tuple[int, int] | None:
    out = subprocess.run(['sips', '-g', 'pixelWidth', '-g', 'pixelHeight', str(path)],
                         capture_output=True, text=True).stdout
    w = re.search(r'pixelWidth:\s*(\d+)', out)
    h = re.search(r'pixelHeight:\s*(\d+)', out)
    return (int(w.group(1)), int(h.group(1))) if w and h else None


def _helper(binding: Path, *argv: str) -> dict:
    p = subprocess.run([sys.executable, str(HELPER), '--binding', str(binding), *argv],
                       capture_output=True, text=True, timeout=180)
    try:
        value = json.loads(p.stdout[p.stdout.find('{'):]) if '{' in p.stdout else {}
    except ValueError:
        value = {'raw': p.stdout[-800:]}
    value.setdefault('ok', p.returncode == 0)
    if p.returncode:
        value['ok'] = False
        value.setdefault('error', (p.stderr or p.stdout)[-800:])
    return value


# --- phases ----------------------------------------------------------------

def phase_attach(ctx: dict, page: Page, log: list, from_slot: int = 1) -> None:
    import runway_ui_helper as h
    bundle = h.prepare_upload_bundle(ctx['project'], ctx['block'], ctx['pack_path'])
    state = page.js(STATE_JS)
    refs = sorted(state.get('refs') or [])
    if from_slot > 1:
        if refs != list(range(1, from_slot)):
            raise Stop('FROM_SLOT_STATE_MISMATCH', {'refs': refs, 'from_slot': from_slot},
                       'composer must hold exactly the earlier slots; re-run from attach')
    elif refs:
        for k in reversed(refs):
            page.js('(()=>{const b=document.querySelector(\'button[aria-label="Remove Image %d"]\');'
                    'if(!b)throw Error("REMOVE_MISSING");b.click();return true})()' % k)
        log.append({'step': 'clear_composer_refs', 'removed': refs})
    for index, slot in enumerate(bundle['slots'], start=1):
        if int(re.sub(r'\D', '', slot['reference_token'])) != index:
            raise Stop('PACK_TOKENS_NOT_CONSECUTIVE', bundle['slots'])
        if index < from_slot:
            continue
        scan_for_warning(ctx, page, f'run-block before attach {slot["reference_token"]}')
        file_path = Path(bundle['bundle_dir']) / slot['alias_name']
        if slot['attach'] != 'SELECT_EXISTING_RUNWAY_UPLOAD':
            raise Stop('SLOT_NEEDS_NATIVE_UPLOAD',
                       {'slot': slot['reference_token'], 'file': str(file_path)}, _upload_next(file_path, index))
        _select_from_uploads(ctx, page, slot, index, file_path, log)


def _upload_next(file_path: Path, index: int) -> str:
    return (f'ego_bridge.py upload --binding <lanes/seedance/browser_binding.json> --file {file_path} --block <B> '
            f'(background, browser-operator.md), verify Image{index} enlarged, '
            f'record-runway-attach --path {file_path} --name {file_path.name} --how uploaded, '
            f'then run-block --start attach --from-slot {index + 1}')


def _select_from_uploads(ctx: dict, page: Page, slot: dict, index: int, file_path: Path, log: list) -> None:
    import runway_ui_helper as h
    opened = page.wait(
        'if(document.querySelector(\'%s\'))return "open";'
        # 2026-11-13: Runway added an "Input mode" radio tab also labelled "Reference"; prefer the
        # add-reference slot, and never count role=radio tabs as the opener.
        'const t=[...document.querySelectorAll(\'button[data-tour-target="tool-add-reference"]\')].filter(e=>e.getClientRects().length);'
        'const b=t.length?t:[...document.querySelectorAll("button")].filter(e=>e.getClientRects().length&&e.getAttribute("role")!=="radio"&&e.innerText.trim()==="Reference");'
        'if(b.length>=1&&!window.__rbOpen){window.__rbOpen=1;b[0].click();}return null;' % SELECTOR, 8000)
    page.js('(()=>{window.__rbOpen=0;return true})()')
    if opened != 'open':
        raise Stop('ASSET_SELECTOR_NOT_OPENED', {'slot': slot['reference_token']})
    pills = slot.get('search_pills') or {}
    for name in slot['search_names']:
        # Uploads for RW_/uploaded names; Recents for images generated inside Runway.
        pill = pills.get(name) or 'Uploads'
        page.js('(()=>{const d=document.querySelector(\'%s\');const b=[...d.querySelectorAll("button")]'
                '.filter(e=>e.innerText.trim()===%s);if(b.length!==1)throw Error("FILTER_PILL");'
                'b[0].click();return true})()' % (SELECTOR, json.dumps(pill)))
        # 2026-11-13: the search box can render a beat after the dialog/pill switch.
        if page.wait('return document.querySelector(\'%s input[type=search]\')?"ok":null;' % SELECTOR, 8000) != 'ok':
            raise Stop('ASSET_SEARCH_NOT_RENDERED', {'slot': slot['reference_token'], 'pill': pill})
        page.act('await page.fill(%s,%s);await page.press(%s,"Enter");return true;'
                 % (json.dumps(SELECTOR + ' input[type=search]'), json.dumps(name),
                    json.dumps(SELECTOR + ' input[type=search]')))
        count = page.wait(
            'const d=document.querySelector(\'%s\');if(!d)return null;'
            'const n=[...d.querySelectorAll("[role=button]")].filter(e=>e.innerText.split("\\n").some(l=>l.trim()===%s)).length;'
            'return n?n:null;' % (SELECTOR, json.dumps(name)), 6000) or 0
        if not count:
            h.record_runway_attach(slot['sha256'], name, 'missing', project=str(ctx['project']),
                                   block_id=ctx['block'], asset_id=slot['asset_id'])
            log.append({'step': 'uploads_search', 'slot': slot['reference_token'], 'name': name, 'pill': pill,
                        'rows': 0})
            continue
        if count > 1 and not name.startswith('RW_'):
            raise Stop('LEGACY_NAME_AMBIGUOUS', {'slot': slot['reference_token'], 'name': name, 'pill': pill,
                                                 'rows': count},
                       'select the matching row by enlarged thumbnail, record-runway-attach --how reused, '
                       f'then run-block --start attach --from-slot {index + 1}')
        # 2026-11-13: the row can still be moving while thumbnails load ("No valid clickable point").
        # Retry the real double-click after a settle wait, then fall back to a DOM dblclick event.
        for attempt in range(3):
            try:
                time.sleep(0.6 + 0.9 * attempt)
                page.act('await page.dblclick(%s,{label:"select exact upload row"});return true;'
                         % json.dumps(SELECTOR + ' [role=button]:has-text(%s) >> nth=0' % json.dumps(name)))
                break
            except Stop:
                if attempt < 2:
                    continue
                page.js('(()=>{const d=document.querySelector(\'%s\');const r=[...d.querySelectorAll("[role=button]")]'
                        '.find(e=>e.innerText.split("\\n").some(l=>l.trim()===%s));if(!r)throw Error("ROW_MISSING");'
                        'r.dispatchEvent(new MouseEvent("dblclick",{bubbles:true,cancelable:true,view:window}));return true})()'
                        % (SELECTOR, json.dumps(name)))
                log.append({'step': 'dom_dblclick_fallback', 'slot': slot['reference_token'], 'name': name})
        landed = page.wait(
            'return document.querySelector(\'button[aria-label="View Image %d larger"]\')?"ok":null;' % index, 20000)
        if landed != 'ok':
            raise Stop('SLOT_NOT_FILLED_AFTER_SELECT', {'slot': slot['reference_token'], 'name': name})
        _verify_slot(page, index, file_path, slot, log)
        h.record_runway_attach(slot['sha256'], name, 'reused', project=str(ctx['project']),
                               block_id=ctx['block'], asset_id=slot['asset_id'])
        log.append({'step': 'attached_from_uploads', 'slot': slot['reference_token'], 'name': name, 'pill': pill,
                    'rows': count})
        return
    page.js('(()=>{const b=[...document.querySelectorAll(\'%s button[aria-label="Close"]\')];'
            'if(b[0])b[0].click();return true})()' % SELECTOR)
    raise Stop('SLOT_NEEDS_NATIVE_UPLOAD',
               {'slot': slot['reference_token'], 'file': str(file_path), 'searched': slot['search_names']},
               _upload_next(file_path, index))


def _verify_slot(page: Page, index: int, file_path: Path, slot: dict, log: list) -> None:
    """Enlarged overlay must show an image with the bundle file's aspect ratio."""
    seen = page.js(
        '(async()=>{const b=document.querySelector(\'button[aria-label="View Image %d larger"]\');b.click();'
        'const ok=i=>i.getClientRects().length&&i.clientWidth>300&&i.complete&&i.naturalWidth>0;'
        # the enlarged image lives in the modal; page cards behind it also pass the size test
        'const t0=Date.now();let im=null;while(Date.now()-t0<8000){im=[...document.querySelectorAll(\'[role="dialog"] img,[aria-modal="true"] img\')].find(ok);'
        'if(!im&&Date.now()-t0>4000)im=[...document.images].filter(ok).sort((a,b)=>b.clientWidth*b.clientHeight-a.clientWidth*a.clientHeight)[0];if(im)break;await new Promise(r=>setTimeout(r,250));}'
        'return im?{w:im.naturalWidth,h:im.naturalHeight}:null;})()' % index)
    shot = f'rb_{re.sub(r"[^A-Za-z0-9_-]", "_", slot.get("block", ""))}{slot["reference_token"]}_{int(time.time())}.png'
    # ego writes the PNG straight to an absolute path (the Aside REPL folder vanished, 11-14).
    try:
        out_dir = Path.home() / 'RunwayUpload' / '_enlarged'
        out_dir.mkdir(parents=True, exist_ok=True)
        screenshot = page.act('return await page.screenshot({path:%s});' % json.dumps(str(out_dir / shot)))
        if not screenshot or not Path(screenshot).is_file():
            screenshot = None
    except (Stop, ValueError, TypeError):
        screenshot = None
    page.js('(()=>{const c=[...document.querySelectorAll(\'button[aria-label="Close"]\')]'
            '.filter(e=>e.getClientRects().length);if(c[0])c[0].click();return true})()')
    dims = _image_dims(file_path)
    if not seen or not dims:
        raise Stop('SLOT_IMAGE_NOT_VERIFIED', {'slot': slot['reference_token'], 'seen': seen, 'file': dims})
    if abs(seen['w'] / seen['h'] - dims[0] / dims[1]) > 0.02:
        raise Stop('SLOT_IMAGE_ASPECT_MISMATCH', {'slot': slot['reference_token'], 'seen': seen, 'file': dims},
                   'remove that slot; the Uploads row is not this file')
    log.append({'step': 'slot_verified', 'slot': slot['reference_token'], 'overlay': seen, 'file': dims,
                'enlarged_screenshot': screenshot})


def expected_settings(settings: dict) -> dict:
    tier = settings.get('generation_tier')
    if tier and tier not in TIER_LABEL:
        raise Stop('TIER_NOT_AUTOMATABLE', tier, 'set the tier by hand; run-block only arms free tiers')
    return {'model': settings.get('model', 'Seedance 2.0'), 'duration': f"{int(settings['duration_sec'])}s",
            'ratio': settings.get('aspect_ratio'), 'resolution': settings.get('resolution'),
            'multi_reference': (settings.get('mode') or '').lower() == 'multi-reference',
            'audio': 'true' if str(settings.get('audio', '')).upper() == 'ON' else 'false',
            'tier': TIER_LABEL.get(tier) if tier else None}


def settings_diff(state: dict, want: dict) -> dict:
    return {k: {'want': v, 'seen': state.get(k)} for k, v in want.items()
            if v is not None and state.get(k) != v}


AUDIO_PROBE_JS = r"""(() => {
 const vis=e=>e&&e.getClientRects().length;
 const stateOf=c=>{const a=c.getAttribute('aria-checked')??c.getAttribute('aria-pressed')??c.getAttribute('data-state')??c.getAttribute('data-selected');
  if(a!==null&&a!==undefined)return /^(true|on|checked)$/i.test(a);if(c.tagName==='INPUT')return !!c.checked;return null;};
 const ctl='[role=switch],input[type=checkbox],button[aria-pressed],[aria-checked],[data-state],[data-selected]';
 // 1) a control whose own label mentions audio
 for (const c of [...document.querySelectorAll(ctl)]) {
  const lab=(c.getAttribute('aria-label')||'')+' '+(c.id?(document.querySelector('label[for="'+c.id+'"]')?.innerText||''):'');
  if(/audio|sound/i.test(lab)&&(vis(c)||c.tagName==='INPUT')){const on=stateOf(c);if(on!==null){window.__rbAudioEl=c;return {found:true,on,how:'label',tag:c.tagName,lab:lab.trim().slice(0,40)};}}
 }
 // 2) visible text exactly "Audio": walk up to 5 ancestors for a toggle
 const texts=[...document.querySelectorAll('span,p,label,div')].filter(e=>vis(e)&&/^(generate )?(audio|sound)$/i.test((e.innerText||'').trim()));
 for (const t of texts) {
  let n=t;
  for (let i=0;i<5&&n;i++,n=n.parentElement) {
   const c=[...n.querySelectorAll(ctl)].find(x=>vis(x)||x.tagName==='INPUT');
   if(c){const on=stateOf(c);if(on!==null){window.__rbAudioEl=c;return {found:true,on,how:'text+'+i,tag:c.tagName,role:c.getAttribute('role')};}}
  }
 }
 const pop=[...document.querySelectorAll('[role=dialog],[role=menu],[data-trigger],[class*=opover]')].filter(vis).map(e=>e.outerHTML.slice(0,1500));
 return {found:false,texts:texts.length,pop};
})()"""


def _probe_audio(page: Page, log: list, want_on: bool) -> None:
    """Read the Audio toggle (2026-11-13: a hidden input[aria-label=Audio] is readable without opening
    Advanced Settings). Open the popover only if needed, and always close it again before paste."""
    if page.js("(()=>!!document.querySelector('button[aria-label=\"Audio\"]'))()"):
        return
    probe = page.js(AUDIO_PROBE_JS)
    opened = False
    if not probe.get('found') or (want_on and not probe.get('on')):
        page.js("(()=>{const b=document.querySelector('button[aria-label=\"Advanced Settings\"]');"
                "if(!b)throw Error('ADVANCED_SETTINGS_MISSING');if(b.getAttribute('aria-expanded')!=='true')b.click();return true})()")
        opened = True
        time.sleep(0.8)
        probe = page.js(AUDIO_PROBE_JS)
        if probe.get('found') and want_on and not probe.get('on'):
            page.js('(()=>{if(!window.__rbAudioEl)throw Error("AUDIO_EL");window.__rbAudioEl.click();return true})()')
            time.sleep(0.5)
            probe = page.js(AUDIO_PROBE_JS)
            log.append({'step': 'audio_switched_on', 'probe': probe})
    page.js("(()=>{window.__rbAudio=%s;return true})()" % (
        json.dumps('true' if probe.get('on') else 'false') if probe.get('found') else 'null'))
    _close_advanced(page)
    log.append({'step': 'audio_probe', 'probe': {k: v for k, v in probe.items() if k != 'pop'}, 'opened': opened})


def _close_advanced(page: Page) -> None:
    for _ in range(3):
        if not page.js("(()=>document.querySelector('button[aria-label=\"Advanced Settings\"]')?.getAttribute('aria-expanded')==='true')()"):
            return
        page.js("(()=>{document.querySelector('button[aria-label=\"Advanced Settings\"]').click();return true})()")
        time.sleep(0.4)
    page.act("await page.keyboard.press('Escape');return true;")


def phase_settings(ctx: dict, page: Page, log: list) -> None:
    want = expected_settings(ctx['settings'])
    _probe_audio(page, log, want.get('audio') == 'true')
    diff = settings_diff(page.js(STATE_JS), want)
    if 'duration' in diff:
        page.js('(()=>{const b=document.querySelector(\'button[aria-label="Duration"]\');'
                'if(!b)throw Error("DURATION");b.click();return true})()')
        page.act('const s=\'input[aria-label="Duration in seconds"]\';await page.fill(s,%s);'
                 'await page.press(s,"Enter");await page.keyboard.press("Escape");return true;'
                 % json.dumps(str(int(ctx['settings']['duration_sec']))))
        log.append({'step': 'set_duration', 'value': want['duration']})
        diff = settings_diff(page.js(STATE_JS), want)
    if diff:
        raise Stop('SETTINGS_NEED_OPERATOR', diff, 'set these visible controls by hand, then run-block --start settings')
    log.append({'step': 'settings_match'})


def clear_stale_prompt(page: Page, log: list) -> None:
    """Runway keeps the previous block's prompt after Generate; paste-prompt refuses a
    non-empty editor, so empty the one visible Lexical editor first and re-observe."""
    read = ("(()=>{const a=[...document.querySelectorAll('[contenteditable][data-lexical-editor]')]"
            ".filter(e=>e.getClientRects().length);return a.length===1?(a[0].innerText||'').trim().length:-1})()")
    before = page.js(read)
    if not before or before < 0:
        return
    # Delete through a Lexical beforeinput event on a full selection first; ego page keyboard
    # input (no window focus needed) is the fallback.
    page.js("(()=>{const e=[...document.querySelectorAll('[contenteditable][data-lexical-editor]')]"
            ".filter(x=>x.getClientRects().length)[0];e.focus();const r=document.createRange();"
            "r.selectNodeContents(e);const s=window.getSelection();s.removeAllRanges();s.addRange(r);"
            "e.dispatchEvent(new InputEvent('beforeinput',{inputType:'deleteContentBackward',bubbles:true,cancelable:true}));"
            "return true})()")
    time.sleep(0.5)
    after = page.js(read)
    if after:
        page.act("await page.keyboard.press('Backspace');return true;")
        after = page.js(read)
    if after:
        # 2026-11-13: a DOM range selection no longer reaches Lexical; use a real click + Cmd+A.
        for _ in range(2):
            page.act("await page.click('[contenteditable][data-lexical-editor] >> nth=0',{label:'focus prompt editor'});"
                     "await page.keyboard.press('ControlOrMeta+A');await page.keyboard.press('Backspace');return true;")
            time.sleep(0.4)
            after = page.js(read)
            if not after:
                break
    if after:
        raise Stop('PROMPT_CLEAR_FAILED', {'before_chars': before, 'after_chars': after})
    log.append({'step': 'cleared_stale_prompt', 'before_chars': before})


def _close_lightbox(page: Page, log: list) -> None:
    """2026-11-13: a result lightbox left open (produce harvest / manual review) makes paste-prompt refuse
    with BLOCKING_DIALOG. Close only the lightbox, via its own Close button, and only when it carries no
    provider warning text (warnings are never dismissed by the lane)."""
    js = ("(()=>{const d=[...document.querySelectorAll('[role=dialog]')].filter(e=>e.getClientRects().length)"
          ".find(e=>e.querySelector('button[aria-label=\"Close lightbox\"]'));if(!d)return 'none';"
          "if(/autoclicker|terms of use|suspend|captcha/i.test(d.innerText))return 'warning';"
          "d.querySelector('button[aria-label=\"Close lightbox\"]').click();return 'closed'})()")
    for _ in range(2):
        r = page.js(js)
        if r == 'warning':
            raise Stop('ACCOUNT_WARNING', {'where': 'lightbox'}, 'STOP: tell the user')
        if r != 'closed':
            return
        log.append({'step': 'closed_result_lightbox'})
        time.sleep(0.6)


def phase_paste(ctx: dict, page: Page, log: list) -> None:
    _close_lightbox(page, log)
    clear_stale_prompt(page, log)
    pasted = _helper(ctx['binding_path'], 'paste-prompt', '--replace', '--file', str(ctx['prompt_path']),
                     '--pack', str(ctx['pack_path']))
    if not pasted.get('ok'):
        raise Stop('PASTE_FAILED', pasted)
    verified = _helper(ctx['binding_path'], 'settings-verify', '--project', str(ctx['project']),
                       '--block', ctx['block'], '--visible-model', ctx['settings'].get('model', 'Seedance 2.0'),
                       '--duration-sec', str(int(ctx['settings']['duration_sec'])))
    if not verified.get('ok'):
        raise Stop('SETTINGS_VERIFY_FAILED', verified)
    log.append({'step': 'pasted_and_settings_verified'})


def preflight_errors(state: dict, want: dict, prompt: str, n_refs: int) -> list[str]:
    norm = lambda t: re.sub(r'\s+', '', t or '')  # noqa: E731
    fail = []
    if state.get('editors') != 1 or norm(state.get('prompt')) != norm(prompt):
        fail.append('PROMPT_MISMATCH')
    if state.get('dialogs'):
        fail.append('DIALOG_OPEN')
    fail += [f'SETTING_{k}' for k in settings_diff(state, want)]
    if sorted(state.get('refs') or []) != list(range(1, n_refs + 1)):
        fail.append('REF_COUNT')
    gen = state.get('generate') or []
    if len(gen) != 1 or gen[0].get('disabled'):
        fail.append('GENERATE_NOT_READY')
    return fail


def phase_preflight(ctx: dict, page: Page, log: list) -> None:
    scan_for_warning(ctx, page, 'run-block before Generate (preflight)')
    state = page.js(STATE_JS)
    fail = preflight_errors(state, expected_settings(ctx['settings']),
                            ctx['prompt_path'].read_text(encoding='utf-8'), len(ctx['refs']))
    if fail:
        raise Stop('PREFLIGHT_FAILED', fail)
    log.append({'step': 'preflight_ok'})


# --- driver ----------------------------------------------------------------

def load_context(project: Path, block: str) -> dict:
    project = project.expanduser().resolve()
    shelf = project / 'preprod/04_shelf' / block
    if not shelf.is_dir():
        raise Stop('NOT_A_SHELF_BLOCK', str(shelf), 'run-block only arms released preprod shelf blocks')
    import preprod
    errors = preprod.verify_shelf(project, block)
    if errors:
        raise Stop('SHELF_VERIFY_FAILED', errors, 'return to P4; never edit a released prompt')
    try:
        binding = ego_bridge.default_binding(project, 'seedance')
    except ego_bridge.BridgeError as exc:
        raise Stop('BROWSER_REBIND_REQUIRED', str(exc), str(exc).split(': ', 1)[-1])
    if not binding.is_file():
        raise Stop('BROWSER_BINDING_REQUIRED', str(binding),
                   'ego_bridge.py bind --project <p> --lane seedance --session-url <exact Runway session URL> --open')
    pack = json.loads((shelf / 'pack.json').read_text(encoding='utf-8'))
    settings = json.loads((shelf / 'settings.json').read_text(encoding='utf-8'))
    global HELPER
    # Seedance 2.5 shelves go through the 2.5 model-policy adapter (same UI code, 2.5 model guard).
    HELPER = HELPER_25 if settings.get('model') == 'Seedance 2.5' else HELPER_20
    return {'project': project, 'block': block, 'binding_path': binding, 'pack_path': shelf / 'pack.json',
            'prompt_path': shelf / 'prompt.txt', 'refs': pack.get('reference_role_map') or [],
            'settings': settings}


def scan_for_warning(ctx: dict, page: Page, where: str) -> None:
    """Visible-text account-warning check; a hit writes the HOLD file and stops the run."""
    import runway_ui_helper as h
    found = h.detect_account_warning(*h.parse_warning_payload(page.js(h.WARNING_TEXT_JS)))
    if found:
        result = h.account_warning_result(found, ctx['project'], ctx['block'], where)
        raise Stop('ACCOUNT_WARNING', result, result['next_action'])


def run(project: Path, block: str, *, start: str = 'attach', from_slot: int = 1) -> dict:
    import runway_ui_helper as h
    hold = h.read_provider_hold()
    if hold is not None:  # touch nothing: no log file, no browser
        return {'block': block, 'ok': False, 'outcome': 'STOPPED', 'stop': 'PROVIDER_HOLD',
                'reason_code': 'PROVIDER_HOLD', 'hold': hold, 'hold_file': str(h.provider_hold_path()),
                'next_action': 'Ask the user; clear only with `video-codex-runtime hold --clear` after their confirmation.'}
    t0 = time.monotonic()
    log: list = []
    result = {'block': block, 'started_at': _now(), 'start': start}
    try:
        ctx = load_context(project, block)
        page = Page(ctx['binding_path'])
        scan_for_warning(ctx, page, 'run-block start')
        _close_lightbox(page, log)
        for phase in PHASES[PHASES.index(start):]:
            if phase == 'attach':
                phase_attach(ctx, page, log, from_slot)
            elif phase == 'settings':
                phase_settings(ctx, page, log)
            elif phase == 'paste':
                phase_paste(ctx, page, log)
            else:
                phase_preflight(ctx, page, log)
        result.update(ok=True, outcome='READY',
                      next_action='operator clicks Generate once (seedance-production exactly-once rules), '
                                  'confirms the matching card, then the next block')
    except Stop as stop:
        result.update(ok=False, outcome='STOPPED', stop=stop.code, detail=stop.detail, next_action=stop.next_action)
        if stop.code in ('ACCOUNT_WARNING', 'PROVIDER_HOLD'):
            result['reason_code'] = stop.code
    result['steps'] = log
    result['seconds'] = round(time.monotonic() - t0, 1)
    try:
        out = Path(project).expanduser().resolve() / 'lanes/seedance/run_block'
        out.mkdir(parents=True, exist_ok=True)
        with (out / 'runs.jsonl').open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(result, ensure_ascii=False, default=str) + '\n')
    except OSError:
        pass
    return result


GENERATE_INTENTS_REL = Path('lanes/seedance/generate_intents.jsonl')
READY_MAX_AGE_SECONDS = 30 * 60


def _jsonl(path: Path) -> list[dict]:
    rows = []
    if path.is_file():
        for line in path.read_text(encoding='utf-8').splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def _append_intent(project: Path, row: dict) -> None:
    import os
    path = project / GENERATE_INTENTS_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + '\n')
        handle.flush()
        os.fsync(handle.fileno())


def _parse_time(value: str) -> dt.datetime | None:
    try:
        when = dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return when if when.tzinfo else when.astimezone()


def generate_gate(project: Path, block: str, *, after_no_card: bool = False) -> list[str]:
    """Pure exactly-once checks (no browser). Empty list = a click may be attempted."""
    import runway_ui_helper as h
    project = Path(project).expanduser().resolve()
    errors = []
    if h.read_provider_hold() is not None:
        return ['PROVIDER_HOLD']
    runs = [r for r in _jsonl(project / 'lanes/seedance/run_block/runs.jsonl') if r.get('block') == block]
    last = runs[-1] if runs else {}
    started = _parse_time(last.get('started_at', '')) if last else None
    if last.get('outcome') != 'READY':
        errors.append('RUN_BLOCK_NOT_READY')
    elif not started or (dt.datetime.now().astimezone() - started).total_seconds() > READY_MAX_AGE_SECONDS:
        errors.append('RUN_BLOCK_READY_STALE')
    jobs = [j for j in json.loads((project / 'state.json').read_text(encoding='utf-8')).get('provider_jobs', [])
            if str(j.get('block_id')) == block] if (project / 'state.json').is_file() else []
    if any(not j.get('downloaded') for j in jobs):
        errors.append('GENERATE_JOB_ALREADY_ACTIVE')
    intents = [i for i in _jsonl(project / GENERATE_INTENTS_REL) if i.get('block') == block]
    if intents:
        last_intent = _parse_time(intents[-1].get('ts', ''))
        resolved = any((_parse_time(j.get('clicked_at') or '') or dt.datetime.min.replace(tzinfo=dt.timezone.utc))
                       >= (last_intent or dt.datetime.max.replace(tzinfo=dt.timezone.utc)) for j in jobs)
        if not resolved:
            stale = [e for e in _jsonl(project / 'lanes/seedance/recovery_events.jsonl')
                     if e.get('block_id') == block and e.get('incident') == 'RUNWAY_UI_STALE'
                     and (_parse_time(e.get('recorded_at') or e.get('ts') or '') or
                          dt.datetime.min.replace(tzinfo=dt.timezone.utc)) >= (last_intent or
                          dt.datetime.max.replace(tzinfo=dt.timezone.utc))]
            if not (after_no_card and stale):
                errors.append('GENERATE_PRIOR_CLICK_UNRESOLVED')
    return errors


def generate_once(project: Path, block: str, *, dry_run: bool = False, after_no_card: bool = False) -> dict:
    """The single Generate click of one READY block, through the bound ego page.

    Gates: no PROVIDER_HOLD, latest run-block for the block is READY (<30 min), no active job,
    no unresolved earlier click (an intent row is written and fsynced BEFORE the click), no
    visible warning, and a fresh eight-check preflight with exactly one enabled Generate.
    ``--dry-run`` runs every gate and resolves the button without clicking.
    """
    project = Path(project).expanduser().resolve()
    result = {'block': block, 'started_at': _now(), 'dry_run': dry_run}
    try:
        errors = generate_gate(project, block, after_no_card=after_no_card)
        if 'PROVIDER_HOLD' in errors:
            raise Stop('PROVIDER_HOLD', errors, 'touch nothing; ask the user (hold --clear after their confirmation)')
        if errors:
            raise Stop('GENERATE_GATE_CLOSED', errors,
                       'GENERATE_PRIOR_CLICK_UNRESOLVED → read the board: matching card → record-generate; '
                       'no card → recovery-record --incident RUNWAY_UI_STALE, then generate-once --after-no-card')
        ctx = load_context(project, block)
        page = Page(ctx['binding_path'])
        scan_for_warning(ctx, page, 'generate-once (before click)')
        state = page.js(STATE_JS)
        fail = preflight_errors(state, expected_settings(ctx['settings']),
                                ctx['prompt_path'].read_text(encoding='utf-8'), len(ctx['refs']))
        if fail:
            raise Stop('PREFLIGHT_FAILED', fail, 'run-block --start preflight')
        nonce = 'vtgen' + str(int(time.time() * 1000))
        marked = page.js("(()=>{const g=[...document.querySelectorAll('button')].filter(e=>e.getClientRects().length"
                         "&&e.innerText.trim()==='Generate'&&!e.disabled&&e.getAttribute('aria-disabled')!=='true');"
                         "if(g.length!==1)return g.length;g[0].setAttribute('data-vt-generate',%s);return 'marked'})()"
                         % json.dumps(nonce))
        if marked != 'marked':
            raise Stop('GENERATE_NOT_UNIQUE', {'enabled_generate_buttons': marked})
        if dry_run:
            page.js("(()=>{document.querySelectorAll('[data-vt-generate]').forEach(e=>e.removeAttribute('data-vt-generate'));return true})()")
            result.update(ok=True, outcome='GENERATE_READY_DRY_RUN', next_action='no click was made')
            return result
        pack = json.loads(ctx['pack_path'].read_text(encoding='utf-8'))
        _append_intent(project, {'ts': _now(), 'block': block, 'state': 'CLICKING',
                                 'prompt_sha256': pack.get('prompt_sha256')})
        try:
            page.act('await page.click(%s,{label:"Generate once"});return true;'
                     % json.dumps('[data-vt-generate="%s"]' % nonce))
        except Stop as stop:
            _append_intent(project, {'ts': _now(), 'block': block, 'state': 'UNCERTAIN', 'error': str(stop.detail)[:300]})
            raise Stop('GENERATE_CLICK_UNCERTAIN', stop.detail,
                       'do NOT click again: read the board; card → record-generate, none → recovery-record RUNWAY_UI_STALE')
        _append_intent(project, {'ts': _now(), 'block': block, 'state': 'CLICKED'})
        result.update(ok=True, outcome='CLICKED', clicked_at=_now(),
                      next_action='confirm the matching new card, then record-generate --state IN_QUEUE|GENERATING')
    except Stop as stop:
        result.update(ok=False, outcome='STOPPED', stop=stop.code, detail=stop.detail, next_action=stop.next_action)
        if stop.code in ('ACCOUNT_WARNING', 'PROVIDER_HOLD'):
            result['reason_code'] = stop.code
    return result


def record_generate(project: Path, block: str, state: str, clicked_at: str = '') -> dict:
    """Bookkeeping only (no browser): the operator clicked Generate once and saw the matching card."""
    if state not in {'IN_QUEUE', 'GENERATING'}:
        raise Stop('STATE_INVALID', state)
    ctx = load_context(project, block)
    pack = json.loads(ctx['pack_path'].read_text(encoding='utf-8'))
    binding = json.loads(ctx['binding_path'].read_text(encoding='utf-8'))
    now = _now()
    refs = [r.get('asset_id') for r in ctx['refs']]
    job = {'block_id': block, 'status': state, 'visible_state': state,
           'prompt_sha256': pack.get('prompt_sha256'), 'reference_asset_ids': refs, 'references': refs,
           'session_url': binding.get('session_url'), 'click_count': 1, 'clicked_at': clicked_at or now,
           'accepted_at': now, 'accepted_prompt_exact': True, 'downloaded': False,
           'quality_verdict': 'NOT_REVIEWED', 'settings': ctx['settings'],
           'local_output_id': block + '_output1', 'via': 'run-block'}
    written = []
    for rel in ('state.json', 'manifest.json', 'lanes/seedance/status.json'):
        path = ctx['project'] / rel
        if not path.is_file():
            continue
        doc = json.loads(path.read_text(encoding='utf-8'))
        jobs = doc.setdefault('provider_jobs', [])
        # a director-requested retake is a new job: number it after the block's earlier outputs
        take = sum(1 for j in jobs if j.get('block_id') == block) + 1
        jobs.append({**job, 'local_output_id': f'{block}_output{take}'})
        doc['provider_job_count'] = len(jobs)
        doc['updated_at'] = now
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        tmp.replace(path)
        written.append(rel)
    return {'ok': True, 'block': block, 'state': state, 'written': written}
