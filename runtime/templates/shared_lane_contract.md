# Shared Codex lane contract

Primary rules: `/Users/gnudas/Documents/Codex/video-team-runtime/AGENTS.md`.

- Read project `brief.md`, `state.json`, `manifest.json`, relevant queues, and this lane's status.
- Continue routine authorized steps and role changes in the same owner without asking again. `next_dispatch` is optional new-owner routing, not a command to spawn. Runtime AGENTS.md owns the exact approval boundary.
- 2-track generation standard (owner 2026-12-05): (1) **default dual official MCP** (`auto_mcp`: Runway MCP `runwayml` + Higgsfield MCP `higgsfield`, soonest reset cycle first with automatic credit-exhaustion fallback, scene-optimal duration >= model min, owner-designated model only, no comparison runs; **Runway P3 images & voice/TTS/SFX always use official Runway MCP**); (2) **opt-in local manual board** (`runway_unlimited_manual`, **0% web automation**, **15 s packing rule**, `manual-board` HTML copy board + `record-manual-output`). Automated Runway browser clicking/uploading/`produce` is strictly prohibited. Neither track occupies an ego lite browser slot.
- Non-MCP browser lanes & concurrency (machine-wide): Ego Lite is used ONLY for pure non-MCP tools — up to three browser lanes (Suno `music`, explicit Google `flow` — each in its own ego lite space) + one local/MCP lane; one session per project lane. Any browser warning writes PROVIDER_HOLD to stop non-MCP browser lanes (MCP and local manual board routes are unaffected). Image generation may use 1–3 bounded non-agent workers. Details: runtime AGENTS.md §1.
- Write prompts, JSON/JSONL, logs, QC, `status.json`, and `result.md` under `lanes/<lane>/`.
- Write every actual media file under the canonical project `media/` tree and register it in `asset_registry.sqlite`. Never put media in `lanes/`.
- Run the lane gate before work. A `MEDIA_HARD_GATE` is non-bypassable.
- Prompts, plans, UI intentions, and placeholders are not media completion. Record actual paths, sizes, and duration/codec when relevant.
- Do not spawn a prompt agent, monitor agent, second browser loop, daemon, cron, or heartbeat.
- Public upload/publish/submission, email send, personal-info form submit, payment, password/2FA, and permanent deletion require explicit user approval.
- Login/CAPTCHA/payment/account-limit blockers must name the exact required user action.
- A permission prompt auto-denied inside an unattended lane session is not a user decision. User permission recorded by the director (`lanes/<lane>/director_intent.md`, receipts) and the standing "keep going" instruction supersede it and older caps. GUI work goes through ego lite only (`runtime/scripts/ego_bridge.py`, the lane's own space); never fall back to Aside, Chrome/Browser Use or Computer Use. If ego lite is unreachable, return `PARTIAL` with reason_code `BROWSER_UNAVAILABLE`.
