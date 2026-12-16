#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Daniel Radman
# SPDX-License-Identifier: MIT
# Trigger-time projection, invoked by this action after JSON validation.
# Preserve jq defaults and output ordering for existing installs.
set -euo pipefail
case "${CONFIG_COMMAND:-}" in
  command) REQUIRED_FAMILIES="prflow prflow_version"; TOOLS_FAMILY=prflow ;;
  implement) REQUIRED_FAMILIES="prflow prflow_implement prflow_version"; TOOLS_FAMILY=prflow_implement ;;
  *) echo "::error::read-project-config command must be command or implement"; exit 1 ;;
esac
ENABLED=$(echo "$CONFIG_JSON" | jq -r '.workflows.prflow // false')
ALLOWED_BOTS=$(echo "$CONFIG_JSON" | jq -r '.prflow.allowed_bots // empty')
if [ "$ENABLED" = "true" ] && [ -z "$ALLOWED_BOTS" ]; then
  echo "::error::prflow.allowed_bots is missing from .prflow/config.json (a pre-2.2.5 config may still use the old 'claude.allowed_bots' key — see CHANGELOG 2.2.5 migration)"
  exit 1
fi
if [ "$ENABLED" = "true" ]; then
  MISSING_FAMILIES=$(echo "$CONFIG_JSON" | jq -r --arg fams "$REQUIRED_FAMILIES" '
    if type != "object" then $fams | split(" ") | join(" ")
    else ($fams | split(" ")) - [keys[]] | join(" ") end')
  if [ -n "$MISSING_FAMILIES" ]; then
    echo "::error::.prflow/config.json is missing the config key famil(ies): $MISSING_FAMILIES; run /prflow:init to add each missing key with its default."
    exit 1
  fi
fi
# allowed_tools keeps only non-empty strings with no LF/CR; anything else is skipped with this warning.
ALLOWED_TOOLS_WARNING=$(echo "$CONFIG_JSON" | jq -r --arg fam "$TOOLS_FAMILY" '.[$fam] as $f | ($f | type) as $ft | if $f == null then empty elif $ft != "object" then "\($fam) in .prflow/config.json has JSON type \($ft), not object; no extra tool is granted from \($fam).allowed_tools" else $f.allowed_tools as $v | ($v | type) as $vt | if $v == null then empty elif $vt != "array" then "\($fam).allowed_tools in .prflow/config.json has JSON type \($vt), not array; no extra tool is granted from it" else [range($v | length) as $i | $v[$i] | select(type != "string" or . == "" or test("[\n\r]")) | "\($i) (\(type))"] | if length > 0 then "\($fam).allowed_tools in .prflow/config.json: skipped index \(join(", ")) (each entry must be a non-empty single-line string); the other entries are still granted" else empty end end end')
if [ -n "$ALLOWED_TOOLS_WARNING" ]; then
  echo "::warning::$ALLOWED_TOOLS_WARNING"
fi
{
  echo "enabled=$ENABLED"
  echo "base_branch=$(echo "$CONFIG_JSON" | jq -r '.base_branch')"
  echo "claude_model=$(echo "$CONFIG_JSON" | jq -r '.claude_model')"
  echo "allowed_bots=$ALLOWED_BOTS"
  echo "allowed_users=$(echo "$CONFIG_JSON" | jq -r '.prflow.allowed_users // "*"')"
  if [ "$CONFIG_COMMAND" = "implement" ]; then
    echo "effort=$(echo "$CONFIG_JSON" | jq -r '.prflow_implement.effort // "high"')"
  else
    echo "effort=$(echo "$CONFIG_JSON" | jq -r '.prflow.effort // "high"')"
  fi
  if [ "$CONFIG_COMMAND" = "implement" ]; then
    echo "allowed_tools_extra=$(echo "$CONFIG_JSON" | jq -r --arg ws "$GITHUB_WORKSPACE" '[.prflow_implement | objects | .allowed_tools | arrays[] | strings | select(. != "" and (test("[\n\r]") | not))] | (if $ws == "" then . else map(sub("^Bash\\(/home/runner/work/[^/]+/[^/]+/"; "Bash(" + $ws + "/")) end) | if length > 0 then "," + join(",") else "" end')"
  else
    echo "allowed_tools_extra=$(echo "$CONFIG_JSON" | jq -r '[.prflow | objects | .allowed_tools | arrays[] | strings | select(. != "" and (test("[\n\r]") | not))] | if length > 0 then "," + join(",") else "" end')"
  fi
  echo "prflow_version=$(echo "$CONFIG_JSON" | jq -r '.prflow_version // empty')"
  echo "prflow_repo=$(echo "$CONFIG_JSON" | jq -r 'try (.prflow_repo | strings | select(. != "")) catch empty')"
  if [ "$CONFIG_COMMAND" = "implement" ]; then
    echo "workpad_marker=$(echo "$CONFIG_JSON" | jq -r '.prflow.workpad_marker // "<!-- prflow:workpad -->"')"
  fi
} >> "$GITHUB_OUTPUT"
PRFLOW_REPO_TYPE=$(echo "$CONFIG_JSON" | jq -r 'if (.prflow_repo != null) and ((.prflow_repo | type) != "string") then (.prflow_repo | type) else empty end')
if [ -n "$PRFLOW_REPO_TYPE" ]; then
  echo "::warning::prflow_repo has non-string JSON type '$PRFLOW_REPO_TYPE' in .prflow/config.json; treating it as empty (the public repository)"
fi
CLAUDE_CODE_EXECUTABLE_RAW=$(echo "$CONFIG_JSON" | jq -r 'try (.setup.claude_code_executable | select(. != null) | tostring | select(. != "") | "set") catch "set"')
CLAUDE_CODE_EXECUTABLE=$(echo "$CONFIG_JSON" | jq -r 'try (.setup.claude_code_executable // empty | strings | select(test("[\n\r]") | not) | select(test("^[[:space:]]*$") | not)) catch empty')
if [ -n "$CLAUDE_CODE_EXECUTABLE_RAW" ] && [ -z "$CLAUDE_CODE_EXECUTABLE" ]; then
  echo "::warning::setup.claude_code_executable is set but was rejected (non-string leaf, embedded newline/CR, or whitespace-only); falling back to the action's automatic Claude Code install."
fi
echo "claude_code_executable=$CLAUDE_CODE_EXECUTABLE" >> "$GITHUB_OUTPUT"
