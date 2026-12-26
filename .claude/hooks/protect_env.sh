#!/usr/bin/env bash
# PreToolUse: block Claude from reading or editing .env (holds the real GOOGLE_API_KEY).
# .env.example is allowed.
path=$(jq -r '.tool_input.file_path // empty')
case "$(basename "$path")" in
  .env|.env.local|.env.*.local)
    echo "Blocked: $path holds secrets (GOOGLE_API_KEY). Edit .env.example instead, or ask the user to change .env themselves." >&2
    exit 2
    ;;
esac
exit 0
