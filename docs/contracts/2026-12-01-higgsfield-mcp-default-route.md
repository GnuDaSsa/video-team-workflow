# Contract: Switch Default Video-Team Generation Path to Higgsfield MCP

- Date: 2026-12-01
- Owner directive: `"이제 생성경로는 힉스필드 mcp로 잡아야할것같아 이거는 전체 워크플로우에 수정적용해야해.."`
- Canonical repo: `/Users/gnudas/Documents/Codex/video-team-workflow`
- Live deployment targets: `/Users/gnudas/Documents/Codex/video-team-runtime`, `~/.codex/skills/{videodirector,seedance-prompt-en,seedance25-prompt-en}`, `~/.codex/AGENTS.md`

## Scope

1. **Default generation route (`higgsfield_mcp`)**:
   - New projects (`video-codex-runtime init`) default to `--provider higgsfield_mcp`.
   - Image (P3) and video (P5) generation run via official Higgsfield MCP (`higgsfield`, `https://mcp.higgsfield.ai/mcp`).
   - Credit-based duration policy (`AGENTS.md §1.4`): no 15-second lock floor; block duration = sum of needed shots (`>= model min`, 4s for MAGI-2 / Seedance 2.5 / `higgsfield:*`, 5s for Seedance 2.0); storyboard lock automatically syncs per-block durations into `generation_duration_lock.json`.
   - Owner-designated model is mandatory; unrequested multi-model comparison runs are prohibited.
   - Reference images/character sheets/real `source_photos[]` are imported via `media_import_url` (or MCP media import); generated candidates are downloaded, verified (`ffprobe` for video), registered in `media/` + `asset_registry.sqlite` (`--provider higgsfield_mcp:<model>`), recorded via `video-codex-runtime record-mcp-output`, and gated by `image_qc` / `seedance_qc`.
   - `next` returns `HIGGSFIELD_MCP_IMAGE_PRODUCTION` (P3) and `HIGGSFIELD_MCP_VIDEO_PRODUCTION` (P5, with `shelf-verify` and `record-mcp-output` commands) instead of the Runway `produce` loop.
   - `produce` refuses non-Runway projects with `PRODUCE_RUNWAY_ONLY`.
   - `higgsfield_mcp` image/video production is a `local` (non-browser) resource and is not blocked by Runway `PROVIDER_HOLD` or `EGO_MIGRATION_INCOMPLETE`.

2. **Preserved auxiliary & legacy routes**:
   - `higgsfield_web`: opt-in for free/Unlimited generation on `higgsfield.ai` via Ego Lite (`ego_bridge.py`).
   - `music` (Suno, generate-only, no download/select) and `flow` (Google Flow, explicit opt-in): Ego Lite unchanged.
   - `runway_ego`: explicit legacy/recovery opt-in (and fallback for pre-existing projects without `generation_provider`); preserves 15s Unlimited duration lock, `produce` loop, `runway_ui_helper.py`, `PROVIDER_HOLD`, and `EGO_MIGRATION_INCOMPLETE`.

3. **Out of scope / read-only**:
   - Bot `SOUL.md` files under `~/.orca/bots/` and `/Users/gnudas/claude-work/orca-video-bots/README.md` are inspected read-only and reported as recommendations only.
   - No remote `git push`, no PR, no live paid Higgsfield generation calls, no deletion of existing project media.

## Verification

- `python3 -m py_compile runtime/scripts/*.py`
- `python3 -m unittest discover -s runtime/tests -v`
- `zsh -n tools/deploy_skills_to_codex.sh`
- `git diff --check`
- Live CLI smoke test (`video-codex-runtime init`, `preprod`, `next`, `record-mcp-output`, `set-provider`) on a temporary project directory.
