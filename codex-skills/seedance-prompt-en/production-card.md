# Production card — released shelf blocks (P5)

This card is the whole procedure for producing released preprod shelf blocks.
It replaces reading `SKILL.md`, runtime `AGENTS.md`, `browser-operator.md`,
`seedance-production.md`, helper source or `--help`, and the wiki during P5.
Open one of those only when a STOPPED result names it. Every extra read is
re-sent with every later step; that, not Runway, is what made a block take 40 min.

P5 runs in its own **lane session** started by the director (`video-codex-runtime
dispatch --lanes seedance`), at most 2 blocks per session (Runway runs two active generations per
account; the session gets only the free slots); never in the long director thread. Write notes once, at the end of the batch, not between blocks.

`H` = `python3 ~/.codex/skills/seedance-prompt-en/scripts/runway_ui_helper.py`
`B` = `python3 /Users/gnudas/Documents/Codex/video-team-runtime/runtime/scripts/ego_bridge.py`
Browser = ego lite only, this lane's own space `vt-<project dir>-seedance`; never Aside, Chrome,
Computer Use or osascript. Nothing here needs window focus. Seedance 2.5 (the default) and 2.0 use
the same `H`: it adopts the project's model guard (2.5 when the storyboard is unpinned) and
`run-block` routes 2.5 shelves through the `seedance25-prompt-en` adapter.

## Once per batch
1. `video-codex-runtime next --project <p>` → `seedance`, `OK_PRODUCTION_COPY_PASTE_ONLY`.
2. Session exactly as the handoff doc says (the bound session, or the one new session it
   authorizes). Bind once (a leftover `aside_binding.json` is never reused; same URL):
   `B bind --project <p> --lane seedance --session-url <exact url> --open`.
   `LOGIN_REQUIRED` → `B handoff --binding <p>/lanes/seedance/browser_binding.json --reason "Runway 로그인"`, NEEDS_USER.

## Per block (B01, B02, … in order)
1. `H run-block --project <p> --block-id <B>` — one call does shelf-verify,
   upload bundle, attaches every slot from Runway **Uploads** (or **Recents** for
   images generated in Runway) by the ledger's names (never re-uploads bytes
   Runway holds), checks each enlarged slot,
   sets/checks settings, pastes the shelf prompt, settings-verify, preflight.
2. `READY` → view the `enlarged_screenshot` of each slot once (identity and
   environment are the approved refs). Then `H generate-once --project <p> --block-id <B>`
   (the only Generate click; it re-runs the preflight and writes the intent first), and
   confirm the matching new card (In queue / Generating) with `B observe`/`B snapshot`. Then
   `H record-generate --project <p> --block-id <B> --state IN_QUEUE|GENERATING` (bookkeeping only).
   No card after a short look → `H recovery-record --project <p> --block-id <B> --incident RUNWAY_UI_STALE`;
   never click twice (a second `generate-once` is refused until the board is reconciled).
3. Next block. Do not re-read docs between blocks.

## STOPPED → do exactly this
| stop | action |
|---|---|
| `SLOT_NEEDS_NATIVE_UPLOAD` | `B upload --binding <p>/lanes/seedance/browser_binding.json --file <RW_file> --block <B>` (background; refuses held bytes / a second send), verify enlarged, `H record-runway-attach --path <file> --name <RW_ name> --how uploaded`, then the `next_action` command (`--from-slot N`). |
| `LEGACY_NAME_AMBIGUOUS` | Pick the row whose enlarged image is the ref, `record-runway-attach --how reused`, then `--from-slot N+1`. |
| `SLOT_IMAGE_*`, `SLOT_NOT_FILLED_AFTER_SELECT` | Remove that slot, re-run `run-block` once; twice → treat as `SLOT_NEEDS_NATIVE_UPLOAD`. |
| `SETTINGS_NEED_OPERATOR` | Set the listed controls by hand, then `run-block --start settings`. |
| `TIER_NOT_AUTOMATABLE`, credit/payment prompt | Stop the batch; ask the user. Never spend credits. |
| `ACCOUNT_WARNING`, `PROVIDER_HOLD` | Runway 경고/정지 문구가 보이면 클릭·첨부 없이 즉시 ACCOUNT_WARNING으로 중단. 경고를 닫거나 우회하지 말고 사용자에게 알린다; 재개는 사용자 확인 후 `video-codex-runtime hold --clear`로만. |
| `SHELF_VERIFY_FAILED` | Stop that block; it goes back to P4. Never edit a released prompt. |
| `BROWSER_*`, `EGO_*`, `ASSET_SELECTOR_NOT_OPENED` | `H recovery-record --project <p> --block-id <B> --incident BROWSER_CONTROL_UNAVAILABLE` and follow its rung, then re-run. `BROWSER_REBIND_REQUIRED` → `B bind … --open` with the same session URL. `EGO_SPACE_UNDER_USER_CONTROL` → NEEDS_USER (the user is using that space). ego lite not running → PARTIAL / `BROWSER_UNAVAILABLE`. |
| `PREFLIGHT_FAILED` | Fix only the listed item, `run-block --start preflight`. |
| `GENERATE_GATE_CLOSED`, `GENERATE_CLICK_UNCERTAIN` | Read the board: matching card → `record-generate`; none → `recovery-record --incident RUNWAY_UI_STALE`, then `generate-once --after-no-card`. Never another click path. |

Every run is appended to `lanes/seedance/run_block/runs.jsonl` (with seconds per run).

## After the last block of this session
Write the session result and end. Download/harvest, Seedance QC and package are
each their own later session, started by the director.
