#!/bin/zsh
# Background upload of one RW_ bundle file into the Runway Asset selector of the lane's bound
# ego lite space page (2026-11-23: Aside → ego lite). No window focus, native chooser or keys.
# Usage: bg_upload.sh <lanes/<lane>/browser_binding.json> <RW_file> [block]
# All guards (ledger refusal for bytes Runway holds, RW_<sha12> name, bundle folder,
# exactly-once attempt ledger, PROVIDER_HOLD/warning stop) live in ego_bridge.py upload.
set -u
if [[ $# -lt 2 || "${1:e}" != "json" ]]; then
  echo '{"ok": false, "error": "BG_UPLOAD_USAGE: bg_upload.sh <browser_binding.json> <RW_file> [block] (Aside targetId form retired)"}'
  exit 2
fi
exec python3 /Users/gnudas/Documents/Codex/video-team-runtime/runtime/scripts/ego_bridge.py upload \
  --binding "$1" --file "$2" --block "${3:-}"
