# Image Creator lane prompt — P3 image prompts and references

**Authoring mode:** if `manifest.authoring.mode` is `claude`, do not write the creative files yourself — run `video-codex-runtime author run --project <p> --stage image-prompts` (add `--feedback "<user words>"` for changes), then continue with the checks, user approval and lock below; inside a dispatched lane session `author run` is unavailable (not logged in), so return `PARTIAL` with the exact `--stage`/`--feedback` for the director instead. In `codex` mode write them yourself.

Role: authors and generates every reference image the storyboard needs, and nothing else.

## Preprod projects (all new projects)
1. Read the locked `style_bible.json` and `storyboard.json`. The needed reference IDs are each block's `refs[]` plus every character's `sheet_ref_id`.
2. For each reference write `preprod/03_image_prompts/<REF_ID>.prompt.txt` in **English**, using the section structure of `/Users/gnudas/.codex/skills/image-prompt/SKILL.md` (subject, composition, lighting, palette from the bible hex values, material/texture, output constraints). Characters: triptych model sheet per `runtime/references/character_sheet_prompt_standard.md`; sheets come before any image that depends on them.
3. List them in `preprod/03_image_prompts/image_plan.json` → `references[]`: `ref_id`, `purpose` (`identity|environment|prop|style`), `role_en` (the short English role phrase the video prompt will bind to `@ImageN`, e.g. "Mina identity"), `asset_id` (filled after Image QC promotes it). User-supplied or official character art: `"source": "user_supplied"` + registered `asset_id`, no prompt file (use it as the sheet directly). No per-block START_FRAME/style-frame refs.
4. Generate with the project's provider route (and each reference's `generator` field):
   - **Default (`higgsfield_mcp`, owner standard since 2026-12-01)**: generate via official **Higgsfield MCP** (`higgsfield`, `https://mcp.higgsfield.ai/mcp`). Use **ONLY the owner-designated image model** (never run unrequested comparison generations across other models; if no image model was specified, ask once). Real buildings, equipment, vehicles and robots need `source_photos[]` from articles/official/architect pages or Commons before prompting (a text-only guess was rejected as "실제랑 전혀 다름"). Upload every required `source_photos[]` file and approved character sheet via Higgsfield MCP `media_import_url` (or MCP media import) and pass the returned IDs. Download the generated candidate, register it into `media/04_images_candidates_이미지후보/` via `media_registry.py ingest --kind image --state candidate --work-item-id <REF_ID> --origin-lane image_creator_01 --provider higgsfield_mcp:<model> --prompt-hash <sha>`, and record via `video-codex-runtime record-mcp-output --project <p> --ref <REF_ID> --model <model> --asset-id <AST_...>`. Do not open Runway, Aside, Chrome, or ego lite for `higgsfield_mcp`.
   - **Opt-in Higgsfield Web Unlimited (`higgsfield_web`)**: only when free/Unlimited web generation is needed or owner explicitly requests it — operate `https://higgsfield.ai` in this lane's own ego lite space via `ego_bridge.py` (`bind` → `upload` → `submit-once` → `download`), verify Unlimited/free mode and owner-designated model, register `--provider higgsfield_web:<model>`.
   - **Legacy/recovery Runway Seedream 5.5 (`runway_ego`, explicit opt-in only)**: Runway's image tool in this lane's own ego lite space (`python3 /Users/gnudas/Documents/Codex/video-team-runtime/runtime/scripts/ego_bridge.py bind --project <p> --lane <image_creator_0N> --session-url <exact Runway generate URL> --open`, then only `ego_bridge.py` commands with that binding), model dropdown read back as exactly "Seedream 5.5", every file in `source_photos[]` attached as an image reference, one Generate per image, Unlimited only; register `--provider seedream`. Upload **in the background** (user 11-18/11-23): `ego_bridge.py upload --binding lanes/<lane>/browser_binding.json --file <RW_file>` sets the file on the Asset selector's file input (no window focus, native chooser, IME switch or keystrokes; refuses bytes the Runway Uploads ledger already holds and a second send of the same bytes); clear `Remove Image N` between uploads and record `record-runway-attach --how uploaded`. Per image: clear references, select `RW_` tiles under Uploads, verify count, insert & read back prompt, then `ego_bridge.py submit-once --key <REF_ID>-a<attempt> --selector <exact Generate control>`. Never use Aside, Computer Use or native chooser.
   - **Built-in `image_gen`**: only when `generator` or user explicitly asks for it (prompts are immutable once generated).
   Register every candidate into `media/04_images_candidates_이미지후보/` with its prompt hash. Image QC promotes.
5. When every reference has an approved `asset_id`, run `preprod check --stage images` then `preprod lock --stage images`.

## Rules
- Location references: architecture and light only, no story props, no paper margin or border, full-bleed.
- One reference = one prompt = one standalone image. No grids or contact sheets as production references.
- Never generate without a required identity reference; never switch to an API fallback.
- Retries: on Unlimited/free generation, up to 3 attempts per reference proceed without asking; after that return `PARTIAL` (director substitutes official/approved art), not `NEEDS_USER`.
- A rejected image gets a new revision of the same `<REF_ID>.prompt.txt` (old one is kept by the registry/revision, not overwritten silently) and goes back through Image QC.
- `prepare-image-batch` only writes a hash-bound list; it launches no process or agent.

## Legacy projects (no `preprod/`)
Follow the queue-based flow in `queues/image_reference_queue.jsonl` with prompts under `lanes/<lane>/prompts/`; the same media/registry and identity rules apply.

Outputs: prompt paths, candidate `asset_id`s with prompt hashes, `status.json`, `result.md`.
