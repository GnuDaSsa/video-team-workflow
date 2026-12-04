# Contract: Dual MCP Reset-Cycle Priority Routing (Runway MCP + Higgsfield MCP)

- Date: 2026-12-05
- Owner directives:
  - `"이제 로직을 좀 변경하고 싶은데, 런웨이 계정을 살릴 수 있게 됐어, 이거 이제 언리미티드 아니니까 mcp로 해서 활용하려고 함. 런웨이와 힉스필드 각각의 리셋 주기를 활용하고 더 빨리 돌아오는 것을 우선으로 쓰고 이후 크레딧이 마르면 그 다음꺼를 쓰도록 워크플로우 조정해줘"`
  - `"이제 언리미티드는 없으니까 워크플로우에서 언리미티드 로직은 없애, 이제 품질에 집중한다"`
- Canonical repo: `/Users/gnudas/Documents/Codex/video-team-workflow` (`video-team-v5-unblock-lanes`)
- Live deployment targets: `/Users/gnudas/Documents/Codex/video-team-runtime`, `~/.codex/skills/{videodirector,seedance-prompt-en,seedance25-prompt-en}`, `~/.codex/AGENTS.md`, `~/.orca/bots/{vt-director,vt-browser,vt-seedance-prompt,vt-audio}/SOUL.md`, `/Users/gnudas/claude-work/orca-video-bots/README.md`

## Scope

1. **Unlimited logic completely retired · 100% quality focus**:
   - Removed the Unlimited 15-second packing floor (`SHORTER_DURATION_EXPLICIT_USER_OR_BRIEF_REQUIRED`, `multi_shot_source_requires_15s`, Unlimited `default_duration_sec=15` lock initialization). Every block uses the exact optimal duration the scene needs (`>= model min`: 4–30 s for Seedance 2.5 / MAGI-2 / `runway:*` / `higgsfield:*`, 5–15 s for Seedance 2.0).
   - Removed `higgsfield_web` and `runway_ego` from active `GENERATION_PROVIDERS` and CLI (`init`, `set-provider`) and retired the Runway Unlimited `produce` loop (`PRODUCE_UNLIMITED_RETIRED`). Historical manifests with retired provider values still read safely without crashing (normalizing to `auto_mcp`).
   - Ego Lite browser routes are strictly restricted to pure non-MCP tools: **Suno (`music`, generate-only)** and **Google Flow (`flow`, explicit opt-in)**.

2. **Dual MCP single image/video standard (`auto_mcp`) + pinned single MCP (`runway_mcp`, `higgsfield_mcp`)**:
   - New projects (`video-codex-runtime init`) default to `--provider auto_mcp`.
   - Supported credit-based MCP servers:
     - `runway_mcp`: `runwayml` (`https://mcp.runwayml.com/mcp`)
     - `higgsfield_mcp`: `higgsfield` (`https://mcp.higgsfield.ai/mcp`) — existing `higgsfield_mcp` projects keep full backward compatibility.
   - Global reset-cycle config at `/Users/gnudas/Documents/Codex/video-team-runtime/mcp_credit_cycles.json` with optional per-project override `<project>/mcp_credit_cycles.json`, storing per-provider `enabled`, `reset_day` (1..31 with short-month clamping), `next_reset_at`, `remaining_credits`, `min_reserve_credits`, `status` (`ok|exhausted|hold|disconnected`), and `updated_at`.
   - CLI management: `video-codex-runtime mcp-cycles show|set|select`.

2. **Priority & automatic fallback algorithm (`mcp_credit_cycles.select_mcp_provider`)**:
   - Computes `time_until_next_reset` from current KST/UTC time for each enabled MCP provider (handling month-end 29/30/31 clamping and year rollover).
   - Ranks the provider whose next reset arrives **sooner** as rank 1 (deterministic tie-breaker when identical: confirmed positive credits > higher usable credits > `runway_mcp` then `higgsfield_mcp`).
   - Selects rank 1 if `enabled`, `status == ok`, and usable credits meet `required_credits` (default `> min_reserve_credits`).
   - Automatically falls back to rank 2 when rank 1 is exhausted/insufficient/hold/disabled, reporting exact fallback reason and next reset timestamps.
   - Fails closed with `MCP_CREDITS_EXHAUSTED` when both are unavailable — never switches to unapproved models or unauthorized paid checkout.
   - Reports `CYCLE_CONFIG_REQUIRED` when neither reset cycle is configured on `auto_mcp`, or `CYCLE_CONFIG_PARTIAL` warning when only one is configured.

3. **Runtime integration & safety invariants**:
   - Credit-based duration policy (`AGENTS.md §1.4`) applies to all three MCP routes (`auto_mcp`, `runway_mcp`, `higgsfield_mcp`): no 15s Unlimited floor; scene-needed duration >= model min (4s for Seedance 2.5 / MAGI-2 / `runway:*` / `higgsfield:*`, 5s for Seedance 2.0); targeted repairs regenerate only the defective shot.
   - Owner-designated model is mandatory; unrequested comparison runs across providers or models are prohibited.
   - `next` includes `mcp_routing` (`selected_provider`, `fallback_provider`, `priority_order`, `fallback_used`, `summary`) and outputs `MCP_IMAGE_PRODUCTION` / `MCP_VIDEO_PRODUCTION` for `auto_mcp` (preserving `HIGGSFIELD_MCP_*` for pinned `higgsfield_mcp` and adding `RUNWAY_MCP_*` for pinned `runway_mcp`), or `MCP_CYCLE_CONFIG_REQUIRED` / `MCP_CREDITS_EXHAUSTED` when blocked.
   - `record-mcp-output` supports `--provider runway_mcp|higgsfield_mcp` (with safe inference/mismatch checks) and optional `--credits-used` / `--remaining-credits` sync into `mcp_credit_cycles.json`.
   - Auxiliary Ego Lite browser routes (`higgsfield_web`, Suno `music`, `flow`, legacy `runway_ego`) remain preserved and isolated; MCP routes do not occupy Ego Lite browser slots and are not blocked by Runway browser `PROVIDER_HOLD`.

4. **Bot SOUL.md & README consistency**:
   - Remove `"Runway MCP 도구 사용 금지"` from `vt-director/SOUL.md` and align `vt-director`, `vt-browser`, `vt-seedance-prompt`, `vt-audio`, and `orca-video-bots/README.md` with the dual MCP reset-cycle priority workflow while preserving all existing owner rules and safety prohibitions.

## Verification

- `python3 -m py_compile runtime/scripts/*.py`
- `python3 -m unittest discover -s runtime/tests -v` (including comprehensive dual MCP unit tests)
- `git diff --check`
- Hash-verified live sync to `/Users/gnudas/Documents/Codex/video-team-runtime`, `~/.codex/skills/`, `~/.codex/AGENTS.md`
- Live CLI smoke test (`mcp-cycles set|show|select`, `init`, `next`, `record-mcp-output`) in an isolated temp root.
