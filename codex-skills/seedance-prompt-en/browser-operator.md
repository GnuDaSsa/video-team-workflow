# Browser exact-session operator (ego lite) — shared by 2.0 and 2.5

Replaces `aside-operator.md` (2026-11-23 user: "모든 브라우저 컨트롤 로직을 에고라이트로
바꾸자"; Aside kept jumping in front of the user's work). Transport:
`/Users/gnudas/Documents/Codex/video-team-runtime/runtime/scripts/ego_bridge.py` (`B` below).
The selected version helper consumes this contract; 2.5 does not fork it.

## A. One owner, one space, one bound page

- Each browser lane owns one ego lite TaskSpace, `vt-<project dir>-<lane>`. ego gives the
  space its own browser surface: no window focus, keyboard, pointer or clipboard of the user
  is taken. The user's own space (ownership `user`) is never read or operated.
- Only `B` commands (deterministic `ego-browser nodejs` scripts). No raw `ego-browser`
  improvisation in production, no Aside, Chrome, Safari, in-app browser, Computer Use,
  osascript, API generation, second owner or background observer.
- Every `B` call re-lists spaces, requires the bound agent-owned space, exactly one tab whose
  URL is the bound session (Runway: one exact `sessionId`), re-reads `page.url()` and checks
  location again inside the DOM callback. A switched/missing/duplicated session or a space the
  user took over fails closed. There is no front-tab fallback.
- `page.evaluate` is capped at 15 s by ego; `B wait` polls from Node instead.
- Up to three browser lanes run at once (owner 2026-11-24), on one Runway account:
  - one Runway session per lane space: `bind` takes a machine-wide session lease
    (`EGO_SESSION_LEASED` when another live binding drives that `sessionId`);
  - uploads check-and-claim under one machine-wide lock and attempt ledger
    (`~/RunwayUpload/_upload_attempts.jsonl`), and the Uploads ledger is written under a lock,
    so two lanes never send the same bytes;
  - account slots are shared: produce/dispatch count other projects' recent undownloaded jobs
    (`ACCOUNT_SLOTS_BUSY`);
  - PROVIDER_HOLD is machine-wide: once any lane sees a warning, every `B` page call and
    `run-block`/`generate-once` step of every lane refuses with `PROVIDER_HOLD`.

1. Read current project state, selected version, attested pack and current board.
2. `python3 B spaces` (read-only). For a resumed project, the binding names the space; a
   legacy `aside_binding.json` is never reused: rebind to the **same** session URL from it.
3. Bind once:

```bash
python3 B bind --project '<absolute project>' --lane seedance \
  --session-url '<exact https Generate URL with sessionId>' --open
export RUNWAY_BROWSER_BINDING='<project>/lanes/seedance/browser_binding.json'
python3 B verify --binding "$RUNWAY_BROWSER_BINDING"
```

`--open` navigates only a blank page of the lane's own space to that URL (never a page with
other work). `bind` stores project-local metadata only; it never creates a Runway session.
`LOGIN_REQUIRED` → `python3 B handoff --binding … --reason "Runway 로그인"`, return NEEDS_USER
with the exact action; after the user says done, `python3 B resume --binding …`.
`--binding <path>` may instead precede the selected helper's subcommand.
Do not store account/session URLs in public repository evidence.

### New-project bootstrap is routine, not a new browser owner

Only before any binding, checkpoint, accepted/uncertain Generate or project queue:
- In the lane space, open the Runway Generate tool, inspect board and composer, and use the
  actual visible new-session control for the requested new project. Preserve any previous
  exact session URL; do not erase, close or repurpose old media.
- Verify the new exact URL and empty session, then `bind` it before attaching anything. A
  failed or uncertain action is observed once before recovery, never blindly repeated.
- This is not permission for an account switch, credit purchase, public upload or extra agent.

### Bounded observation

```bash
python3 B observe --binding "$RUNWAY_BROWSER_BINDING" --record
```

One guarded read: modal surface, reference slots, editor count/characters, Generate
affordance → `lanes/seedance/ui_observation.json` (timestamp + binding hash). After an
action, observe again before choosing the next one. Never replay a mutation because a call
timed out or printed an error. `COMPOSER` and an enabled Generate never authorize submission.
`B snapshot` gives the accessibility tree when a semantic target must be found.

## B. Observe → act once → verify, for each block

| Stage | Evidence required before advancing |
|---|---|
| BIND | exact project/space/page/session, one owner |
| CHECKPOINT | current attestation/prompt hash, registered deck, slots, settings |
| ATTACH | each expected modality/token mapped to approved asset; enlarged visible thumbnail verified |
| PROMPT | unique visible Lexical editor; matching text is a no-write success, otherwise empty before one paste; no visible dialog; NFC content/hash equality |
| SETTINGS | fresh closed model/mode/time/ratio/audio/resolution where exposed, matched to current pack |
| GENERATE | `generate-once`: READY run-block <30 min, no active job, no unresolved click, fresh eight-check preflight, one enabled Generate, intent written before the one click |
| ACCEPT | matching newly accepted provider card/output; evidence distinguishes old cards |
| HARVEST | `B download` into project `media/`, bytes/hash/ffprobe/registry before processed acknowledgement |

Use the selected helper's `recovery-checkpoint` before ATTACH, then
`prepare-upload-bundle --project <p> --block-id <B> --pack <attested pack>` once per block.
It writes APFS clones into `~/RunwayUpload/<project>/<B>/` named `RW_<sha12>.<ext>` plus
`bundle.json`. Never attach a file from `media/`, Downloads, /tmp or any other folder.

**Reuse before upload (user rule: never re-upload what Runway already holds).**
The ledger `~/RunwayUpload/_runway_library.json` records which bytes Runway holds and under
which visible names (Runway-generated images under their generation name, in `Recents`).
- `attach: SELECT_EXISTING_RUNWAY_UPLOAD`: run-block selects the exact name from Asset
  selector → `Uploads`/`Recents`, verifies the enlarged thumbnail, records `--how reused`. No
  row → `--how missing`, next name. Never pick a same-looking `exec-<uuid>` or unlisted item.
- `SLOT_NEEDS_NATIVE_UPLOAD` (name kept for compatibility) = upload the bundle file in the
  background:

```bash
python3 B upload --binding "$RUNWAY_BROWSER_BINDING" --file ~/RunwayUpload/<project>/<B>/RW_<sha12>.png --block <B>
```

  It sets the file on the Asset selector's own file input (`page.setInputFiles`; no OS
  chooser, focus, IME or keys). It refuses bytes the ledger holds
  (`UPLOAD_BLOCKED_ALREADY_IN_RUNWAY_UPLOADS` = select instead), files outside the block
  bundle or with a wrong `RW_<sha12>` name, and a second send of the same bytes
  (`UPLOAD_ATTEMPT_UNRESOLVED`: search Uploads for that name first; only when no row exists,
  re-run with `--confirm-not-uploaded`). Then verify the enlarged slot and
  `record-runway-attach --path <file> --name <RW_ name> --how uploaded`.
- `picker-go`/`picker-select` are retired (`NATIVE_CHOOSER_RETIRED`). Never use clipboard
  images or drag.

`paste-prompt --file <BLOCK>_prompt.txt --pack <attested-pack>` stays one bounded input
transaction (pre-read, no-write `PROMPT_ALREADY_MATCHED`, otherwise one paste into an empty
editor and committed-text/hash read-back; a visible dialog blocks it). An uncertain call,
resume or changed UI requires `read-prompt`, never a blind re-paste.

`settings-verify` rechecks the pack, attestation/lock hashes and the visible duration/model
controls. After the refresh rung, `recovery-resolve` returns
`RUN_SETTINGS_VERIFY_BEFORE_GENERATE`: a reload resets Runway's duration, so Generate stays
closed until settings-verify passes again.

### Generate exactly once

`runway_ui_helper.py generate-once --project <p> --block-id <B>` (`--dry-run` runs every gate
and resolves the button without clicking). It appends `lanes/seedance/generate_intents.jsonl`
(fsynced) **before** the click, marks the single enabled Generate and clicks it once on the
bound page. `GENERATE_PRIOR_CLICK_UNRESOLVED` / `GENERATE_CLICK_UNCERTAIN`: read the board;
matching card → `record-generate`; no card → `recovery-record --incident RUNWAY_UI_STALE`,
then `generate-once --after-no-card`. Never click twice for one transaction. Other lanes'
generation clicks (Suno Create, Flow, Seedream image) use `B submit-once --key <unique key>`;
a key is never clicked twice. `B click` refuses Generate/Create/submit/purchase/delete targets.

### Resume must reconcile the composer, not only the URL

On resume, compare the visible composer prompt hash, reference count/order and settings
against the intended attested block before clearing, attaching or Generate. The same session
URL can contain another project's unsent composer: preserve it, identify its owner, never
submit it under this block or erase it to restore a stale checkpoint. Unresolved ownership
needs exact user selection. Verified completed cards of the bound project may still be
harvested without changing the composer.

## C. Uncertainty is not permission to repeat

- Missing marker, CLI timeout, space/session mismatch: no alternate route and no blind replay
  of a mutating call. Re-verify the same binding, observe, then follow the recovery
  controller (`recovery-record --incident BROWSER_CONTROL_UNAVAILABLE`).
- A click without a matching new card is `ACTIVE_CLICK_NO_CARD`. Read cards and toast; keep
  block/cursor unchanged.
- Gray means not eligible *now*. Inspect exposed error/tooltip and active cards. Record an
  observed capacity toast as `RUNWAY_QUEUE_CAPACITY_TOAST`, or the control's explicit
  capacity tooltip as `RUNWAY_QUEUE_CAPACITY_TOOLTIP`; never relabel one as the other.
  These labels never authorize Credits Mode.
- Login/CAPTCHA/2FA/payment/account/permission: `B handoff`, record the exact human action,
  stop. Runway automation/suspension warning: every `B` mutation and helper command stops
  with ACCOUNT_WARNING and writes PROVIDER_HOLD; never dismiss or work around it.
- ego lite not running / `ego-browser` missing: `BROWSER_UNAVAILABLE`; the user starts ego lite.
- Record outcome/evidence and next step in project `status.json` / `result.md`. Redact
  prompt bodies, account URLs and unrelated browser data from release logs.
- Before any binding or Generate, unresolved session ambiguity is a preproduction user-action
  block: `production_started=false`, empty `provider_jobs`, held `blocked_attested_blocks`,
  `preproduction_block` code `BLOCKED_RUNWAY_SESSION_SELECTION_REQUIRED` with the exact
  `required_user_action`. Never fabricate a board sync.
- Project finished (package done): `B release` closes the lane space.
