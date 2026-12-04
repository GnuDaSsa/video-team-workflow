# Shared Codex lane contract

Primary rules: `/Users/gnudas/Documents/Codex/video-team-runtime/AGENTS.md`.

- Read project `brief.md`, `state.json`, `manifest.json`, relevant queues, and this lane's status.
- Continue routine authorized steps and role changes in the same owner without asking again. `next_dispatch` is optional new-owner routing, not a command to spawn. Runtime AGENTS.md owns the exact approval boundary.
- Single image/video generation standard (`auto_mcp`, owner 2026-12-05; single `runway_mcp`/`higgsfield_mcp` also supported; Unlimited web paths & 15s packing retired): all image and video generation runs via quality-first dual credit-based MCP (**Runway MCP** `runwayml` + **Higgsfield MCP** `higgsfield`) routed by soonest monthly reset cycle (`mcp-cycles select`) with automatic fallback on credit exhaustion (`MCP_CREDITS_EXHAUSTED` blocks cleanly if both deplete). Scene-optimal duration >= model min, owner-designated model only, no unrequested comparison runs, registered in `media/` + `asset_registry.sqlite`. MCP routes do not occupy an ego lite browser slot.
- Non-MCP browser lanes & concurrency (machine-wide): Ego Lite is used ONLY for pure non-MCP tools — up to three browser lanes (Suno `music`, explicit Google `flow` — each in its own ego lite space) + one local/MCP lane; one session per project lane. Any browser warning writes PROVIDER_HOLD to stop non-MCP browser lanes (MCP routes are unaffected). Image generation may use 1–3 bounded non-agent workers. Details: runtime AGENTS.md §1.
- Write prompts, JSON/JSONL, logs, QC, `status.json`, and `result.md` under `lanes/<lane>/`.
- Write every actual media file under the canonical project `media/` tree and register it in `asset_registry.sqlite`. Never put media in `lanes/`.
- Run the lane gate before work. A `MEDIA_HARD_GATE` is non-bypassable.
- Prompts, plans, UI intentions, and placeholders are not media completion. Record actual paths, sizes, and duration/codec when relevant.
- Do not spawn a prompt agent, monitor agent, second browser loop, daemon, cron, or heartbeat.
- Public upload/publish/submission, email send, personal-info form submit, payment, password/2FA, and permanent deletion require explicit user approval.
- Login/CAPTCHA/payment/account-limit blockers must name the exact required user action.
- A permission prompt auto-denied inside an unattended lane session is not a user decision. User permission recorded by the director (`lanes/<lane>/director_intent.md`, receipts) and the standing "keep going" instruction supersede it and older caps. GUI work goes through ego lite only (`runtime/scripts/ego_bridge.py`, the lane's own space); never fall back to Aside, Chrome/Browser Use or Computer Use. If ego lite is unreachable, return `PARTIAL` with reason_code `BROWSER_UNAVAILABLE`.
