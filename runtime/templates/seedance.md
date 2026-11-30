# Video generation — P4 shelf authoring, then P5 production

**Authoring mode:** if `manifest.authoring.mode` is `claude`, do not write the creative files yourself — run `video-codex-runtime author run --project <p> --stage shelf --block <B>` (add `--feedback "<user words>"` for changes), then continue with the checks, user approval and lock below; inside a dispatched lane session `author run` is unavailable (not logged in), so return `PARTIAL` with the exact `--stage`/`--feedback` for the director instead. In `codex` mode write them yourself.

Authority: 2.5 or unversioned (default, owner 2026-11-24) → `/Users/gnudas/.codex/skills/seedance25-prompt-en/`;
explicit 2.0 → `/Users/gnudas/.codex/skills/seedance-prompt-en/`.
Load only the selected version. Runtime owns rails/provider route/media/safety. Prompts are English only.

## P4 — Author the shelf (no browser, no MCP call)
For every storyboard block, in order:
1. `video-codex-runtime preprod shelf-brief --project <p> --block <B>` → writes
   `preprod/04_shelf/<B>/brief.md`, `settings.json`, `refs.json` (and runs the bounded
   knowledge selection). The brief lists everything the prompt must contain.
2. Write `preprod/04_shelf/<B>/prompt.txt` following the skill's single canonical template:
   first line from the brief; STYLE and IDENTITY blocks verbatim; one binding sentence per
   `@ImageN`; `Shot k (a-bs):` sections with the exact shot size, angle, camera move and
   MUST phrases; end frame. Keep Higgsfield MCP prompts within ~6,500 chars. No file names, gate words or notes.
3. `preprod shelf-check` until clean, then `preprod shelf-lock` (also runs attestation).
When all blocks are locked, show the user every `prompt.txt` (one per block) and ask once;
then `preprod shelf-release --blocks ALL_LOCKED --approval-quote "<user's words>"`.

## P5 — Production (released shelf only; never edit a released prompt)

### Default route: Higgsfield MCP (`higgsfield_mcp`, owner standard since 2026-12-01)
`video-codex-runtime next --project <p>` returns `HIGGSFIELD_MCP_VIDEO_PRODUCTION` for released blocks. For each released block:
1. `video-codex-runtime preprod shelf-verify --project <p> --block <B>` must be `ok`. Any failure → stop that block and return to P4.
2. Confirm the **owner-designated model** in `preprod/04_shelf/<B>/settings.json` / user instruction. Never run unrequested comparison generations across other models.
3. Upload approved reference images from `preprod/04_shelf/<B>/refs.json` via Higgsfield MCP `media_import_url` (or MCP media import) and use the returned IDs.
4. Submit `preprod/04_shelf/<B>/prompt.txt` verbatim (only for MAGI-2, adapt `@ImageN` to `Image N` in the MCP call payload without editing `prompt.txt`) with the locked credit-based `duration_sec` (`>= model min`, 4 s for MAGI-2 / Seedance 2.5).
5. Download the completed video, verify bytes/duration/codec/resolution via `ffprobe`, ingest into `media/06_videos_candidates_영상후보/` via `media_registry.py ingest --kind video --state candidate --work-item-id <B> --origin-lane seedance --provider higgsfield_mcp:<model> --prompt-hash <sha>`, then record via `video-codex-runtime record-mcp-output --project <p> --block <B> --model <model> --asset-id <AST_...> [--job-id <id>]`.
6. Once recorded, `next` advances to `seedance_qc`. Do not open Runway, Aside, Chrome, or ego lite for `higgsfield_mcp`.

### Opt-in route: Higgsfield Web Unlimited (`higgsfield_web`)
Only when free/Unlimited web generation is needed or owner explicitly requests it: verify shelf (`shelf-verify`), operate `https://higgsfield.ai` in this lane's own ego lite space via `ego_bridge.py` (`bind` → `upload` → `submit-once` → `download`), verify Unlimited/free mode and owner-designated model, ffprobe & ingest `--provider higgsfield_web:<model>`, and queue for `seedance_qc`.

### Legacy / recovery route: Runway via ego lite (`runway_ego`, explicit opt-in only)
Only when the project uses `generation_provider=runway_ego`: the director launches `video-codex-runtime produce --project <p>`; read `~/.codex/skills/seedance-prompt-en/production-card.md` and nothing else first: per block one `runway_ui_helper.py run-block --project <p> --block-id <B>`, then one `runway_ui_helper.py generate-once --project <p> --block-id <B>`. Attachment, recovery, exactly-once submit and queue handling are owned by the selected skill's production doc and `browser-operator.md` (ego lite; `runtime/scripts/ego_bridge.py`). Download, ffprobe, ingest into `media/06_videos_candidates_영상후보/`, queue for `seedance_qc`.

Never edit, shorten, translate or "improve" a released prompt during production. If it needs
a change, go back to P4 (or P2 for composition changes), re-lock and get it released again.

## Legacy projects (no `preprod/`)
Author a pack under `lanes/seedance/prompts/` and `prompt_packet_utils.py attest --project <p>` before any production step; the same production rules apply.

Outputs: shelf files + SHELF_LOCK, MCP/provider job evidence, downloaded asset IDs + ffprobe, `status.json`, `result.md`.
