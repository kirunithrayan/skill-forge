#!/usr/bin/env bash
# PostToolUse: when the AST security gate changes, rerun its tests so a weakened
# allowlist/blocklist is caught immediately. Exit 2 feeds failures back to Claude.
path=$(jq -r '.tool_input.file_path // empty')
case "$path" in
  */security_gate/*.py|*/tests/test_ast_validator.py) ;;
  *) exit 0 ;;
esac
cd "$CLAUDE_PROJECT_DIR" || exit 0
if ! out=$(.venv/bin/pytest -q tests/test_ast_validator.py 2>&1); then
  echo "AST gate tests FAILED after editing $path:" >&2
  echo "$out" | tail -25 >&2
  exit 2
fi
exit 0
