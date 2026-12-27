#!/usr/bin/env bash
# PreToolUse: keep Claude away from .env (it holds the real GOOGLE_API_KEY), whether a
# file tool, a search or a shell command asks for it. .env.example is allowed.
asked=$(jq -r '.tool_input | [.file_path, .path, .glob, .command] | map(strings) | join("\n")')
if grep -qE '(^|[^A-Za-z0-9_-])\.env(\.local|\.[a-z]+\.local)?($|[^A-Za-z0-9_.-])' <<<"$asked"; then
  echo "Blocked: .env holds secrets (GOOGLE_API_KEY). Edit .env.example instead, or ask the user to change .env themselves." >&2
  exit 2
fi
exit 0
