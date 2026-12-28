#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Daniel Radman
# SPDX-License-Identifier: MIT
# scaffold-config.sh — PRFlow's single config-scaffolding implementation.
#
# Drops the PRFlow config files into a repo's .prflow/ directory:
#   - config.json     scaffolded from config.example.json when absent; when it
#                     already exists it's kept (your IDs/secrets stay),
#                     newly-introduced keys are backfilled from the example, and
#                     the migrations below update superseded settings.
#   - config.schema.json  refreshed every run (editor autocomplete/validation).
#
# This is the ONE scaffolder. Both entry points call it so the behaviour can
# never drift between them:
#   - install.sh           (cloud tier — runs from a fresh clone, $SRC)
#   - the /prflow:init skill (local tier — runs from the plugin cache)
# Because both call here, the two coexist safely: whichever runs first creates
# config.json; the other keeps it, updates it in place and refreshes the schema.
#
# Templates are resolved RELATIVE TO THIS SCRIPT (../.prflow), so the script is
# self-locating wherever it ships (marketplace cache, vendored plugin, or a
# clone). The caller never has to tell us where the templates are.
#
# Usage: scaffold-config.sh [TARGET_REPO_ROOT] [SCAN_ROOT]
#   TARGET_REPO_ROOT  where to write .prflow/ (default: git toplevel, else cwd)
#   SCAN_ROOT         the tree language auto-detection scans for marker files
#                     (default, and on an empty value: TARGET_REPO_ROOT). Only
#                     install.sh's dry-run preview passes a different one — it writes
#                     into a sandbox but must detect against the real repository, or
#                     the preview understates what --apply merges into config.json.
#
# Exit codes:
#   0  config.json scaffolded or kept; schema refreshed
#   2  bad arguments, or the template files are missing next to the script
set -euo pipefail

# jq binary: resolved once via the resolver sourced from the sibling lib/ directory (issue #247);
# best-effort — a copied/vendored deployment without lib/ falls back to bare
# `jq` with a breadcrumb rather than aborting under set -e.
# shellcheck source=../lib/resolve-jq.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../lib/resolve-jq.sh" \
  || { echo "prflow: resolve-jq.sh could not be sourced from ../lib relative to ${BASH_SOURCE[0]} — using bare 'jq' (set DEVFLOW_JQ to override)" >&2; : "${DEVFLOW_JQ:=jq}"; }

# Shared CRLF-insensitive whole-file compare (issue #576), used by the stale-installer scan
# and the prompt-extension example regeneration below. Both DECIDE a write/warning, so the
# compare must use bash builtins only (no cmp/tr/sed — a missing tool would read as a match).
# shellcheck source=../lib/compare-crlf.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../lib/compare-crlf.sh" 2>/dev/null \
  || {
    echo "prflow: compare-crlf.sh could not be sourced from ../lib relative to ${BASH_SOURCE[0]} — using an inline copy" >&2
    devflow_strip_cr() { printf '%s' "${1//$'\r'/}"; }
    devflow_files_match_crlf_insensitive() {
      local _a="" _b=""
      IFS= read -r -d '' _a < "$1" 2>/dev/null || :
      IFS= read -r -d '' _b < "$2" 2>/dev/null || :
      [ "$(devflow_strip_cr "$_a")" = "$(devflow_strip_cr "$_b")" ]
    }
  }

# owner/name of the release the download-command breadcrumbs point at, mirroring
# install.sh's `${DEVFLOW_REPO:-The01Geek/prflow}` default (a coupled default, not a new pin).
REPO="${DEVFLOW_REPO:-The01Geek/prflow}"

log() { printf 'devflow-scaffold: %s\n' "$1"; }
die() { printf 'devflow-scaffold: %s\n' "$1" >&2; exit 2; }

# Atomically replace a config file with a candidate temp IFF their canonical
# (jq --sort-keys) forms differ — the shared "rewrite only on a real change"
# guard for both the backfill and the Haiku effort-cleanup passes below.
#   $1 config path   $2 candidate temp file
#   $3 log line on a successful rewrite
#   $4 log line when the comparison itself cannot be trusted
# Each side is normalized into a captured variable rather than compared via
# `diff -q <(jq …) <(jq …)`: process substitution hides the inner jq's exit
# status, so a left-hand normalization failure would read as "configs differ"
# and fire a phantom rewrite. Capturing lets us detect a jq failure explicitly
# and skip. The `mv` is guarded so a write failure (read-only FS, ENOSPC, an
# immutable file) logs-and-continues — surfacing the underlying cause — instead
# of aborting the whole best-effort scaffold under `set -euo pipefail`.
rewrite_config_if_changed() {
  local cfg="$1" cand="$2" changed_msg="$3" cmpfail_msg="$4"
  local cfg_norm cand_norm mv_err
  if ! cfg_norm="$("$DEVFLOW_JQ" --sort-keys . "$cfg" 2>/dev/null)" \
     || ! cand_norm="$("$DEVFLOW_JQ" --sort-keys . "$cand" 2>/dev/null)"; then
    log "$cmpfail_msg"
    return 0
  fi
  if [ "$cfg_norm" != "$cand_norm" ]; then
    if mv_err="$(mv "$cand" "$cfg" 2>&1)"; then
      log "$changed_msg"
    else
      log "could not write $cfg from a generated update${mv_err:+ ($mv_err)}; leaving it unchanged."
    fi
  fi
}

# Testability hook: sourcing this script with DEVFLOW_SCAFFOLD_LIB_ONLY set loads
# the helpers above (log/die/rewrite_config_if_changed) for unit tests WITHOUT
# running the scaffold. The variable is never set in normal CLI/install/init
# invocations, so this is a no-op there.
if [ -n "${DEVFLOW_SCAFFOLD_LIB_ONLY:-}" ]; then
  return 0 2>/dev/null || exit 0
fi

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# TPL_DIR is the PLUGIN'S OWN template directory, not a consumer's state directory.
TPL_DIR="$SELF_DIR/../.prflow"
EXAMPLE="$TPL_DIR/config.example.json"
SCHEMA="$TPL_DIR/config.schema.json"
RENAME_MAP="$SELF_DIR/../lib/rename-map.json"

[ -f "$EXAMPLE" ] || die "template not found: $EXAMPLE (is the plugin install complete?)"
[ -f "$SCHEMA" ]  || die "template not found: $SCHEMA (is the plugin install complete?)"

TARGET_ROOT="${1:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"
# The tree the language auto-detection step SCANS (issue #971). It is threaded straight
# through to detect-project-tools.sh and is used for NOTHING else here: DEST (the state
# directory this scaffolder writes) and the workflow-freshness gate it reads stay
# anchored on TARGET_ROOT. An empty or omitted value selects TARGET_ROOT — what the
# /prflow:init skill and install.sh's apply path both pass. Only install.sh's dry-run
# preview passes a different one: it writes into a sandbox holding only the installer's
# own subtrees, where detection would otherwise find no language markers and preview a
# no-op the apply does not perform.
SCAN_ROOT="${2:-}"
[ -n "$SCAN_ROOT" ] || SCAN_ROOT="$TARGET_ROOT"
# The CONSUMER'S state directory, resolved through the shared contract.
# shellcheck source=../lib/resolve-state-dir.sh
if [ -f "$SELF_DIR/../lib/resolve-state-dir.sh" ] \
   && . "$SELF_DIR/../lib/resolve-state-dir.sh" \
   && type prflow_state_dir >/dev/null 2>&1; then
  :
else
  log "resolve-state-dir.sh could not be sourced from ../lib — using .prflow/."
  prflow_state_dir() { printf '%s' "${1:-}/.prflow"; }
fi
DEST="$(prflow_state_dir "$TARGET_ROOT")"
CONFIG="$DEST/config.json"

mkdir -p "$DEST"

# Stale committed-installer scan (issue #576). Warn about a committed installer copy at the scan
# root that predates the installer self-check — an old copy silently applies old logic on the
# next upgrade. Look at the three known installer names in the SCAN_ROOT (the REAL repo on a
# dry run, which the sandbox does not carry). The release's own install.sh sits at
# $SELF_DIR/../install.sh in a marketplace/clone/fetched tree but NOT in a vendored
# .prflow/vendor/prflow/ slice (which ships none) — skip the whole scan there.
_release_installer="$SELF_DIR/../install.sh"
if [ ! -f "$_release_installer" ]; then
  log "stale-installer scan skipped: no release install.sh beside the scaffolder (a vendored plugin slice ships none)."
else
  # Version for the download tag; jq is preflight-guaranteed, empty on any read failure.
  _pv="$("$DEVFLOW_JQ" -r '.version // empty' "$SELF_DIR/../.claude-plugin/plugin.json" 2>/dev/null || true)"
  for _si_name in install.sh devflow-install.sh prflow-install.sh; do
    _si="$SCAN_ROOT/$_si_name"
    [ -f "$_si" ] || continue
    # A stale copy is a real PRFlow installer (it carries DEVFLOW_REF) that differs from the
    # release's install.sh. A file lacking DEVFLOW_REF is not our installer; a byte-identical
    # (CRLF aside) copy is the matching one — neither warns. The DEVFLOW_REF test reads the
    # file with a bash builtin + `case`, never grep, so a host without grep still scans.
    _si_content=""
    IFS= read -r -d '' _si_content < "$_si" 2>/dev/null || :
    case "$_si_content" in *DEVFLOW_REF*) : ;; *) continue ;; esac
    devflow_files_match_crlf_insensitive "$_si" "$_release_installer" && continue
    if [ -n "$_pv" ]; then
      log "warning: $_si is a committed PRFlow installer that does not match this release's install.sh; re-running it upgrades with stale logic. Download the matching installer with: curl -fsSL https://raw.githubusercontent.com/${REPO}/v${_pv}/install.sh -o devflow-install.sh"
    else
      log "warning: $_si is a committed PRFlow installer that does not match this release's install.sh; re-running it upgrades with stale logic. Download the matching installer from https://raw.githubusercontent.com/${REPO}/<release-tag>/install.sh before re-running."
    fi
  done
fi

# Schema is generated, never hand-edited — safe to overwrite every run so
# editors always validate against the current field set.
cp "$SCHEMA" "$DEST/config.schema.json"

if [ -f "$CONFIG" ]; then
  log "keeping existing $CONFIG"
else
  cp "$EXAMPLE" "$CONFIG"
  log "scaffolded $CONFIG — every value has a working default; edit it only to customize"
fi

# Ignore the ephemeral scratch dir (.prflow/tmp/) and the retrospective's learnings
# working copy (.prflow/learnings/, saved to the telemetry branch), never the rest of
# .prflow/: config.json must be committed for the cloud tier to read it, and the
# schema/example are tracked too. A scoped .prflow/.gitignore keeps this self-contained
# — no mutation of the repo-root .gitignore. Created only when absent so an adopter's
# edits survive re-runs; `retro-helper.sh learnings-migrate` adds /learnings/ to an
# existing one.
GITIGNORE="$DEST/.gitignore"
if [ ! -f "$GITIGNORE" ]; then
  printf '%s\n' \
    '# PRFlow ephemeral scratch (review caches, weekly-loop temp files, issue' \
    '# drafts) and the weekly retrospective'"'"'s working copy of its learnings store,' \
    '# which lives on the telemetry branch. Never commit either. Everything else' \
    '# under this directory (config.json, the schema/example) is intentionally tracked.' \
    '/tmp/' \
    '/learnings/' > "$GITIGNORE"
  log "wrote $GITIGNORE (ignores ephemeral .prflow/tmp/ scratch and the .prflow/learnings/ working copy)"
fi

# Consumer-owned skill-extensions directory (issue #84, extended in issue #95;
# renamed from prompt-extensions in issue #170).
# Skills load .prflow/skill-extensions/<skill-name>.md verbatim when present, so a
# repo can append repo-specific instructions to any skill with no plugin edit.
# Scaffold one COMMENTED, INERT <skill>.md.example PER SKILL so adopters discover
# that EVERY skill is extensible, not just spec. The `.example` suffix keeps
# each file from matching `<skill-name>.md`, so it never injects itself into a real
# run until a consumer deliberately renames it; and the whole body is an HTML
# comment, so even a misrename that drops `.example` injects no actionable
# instruction. mkdir -p is idempotent; the absence guard is PER FILE (not on the
# directory), so an adopter who scaffolded before issue #95 — and so has only
# spec.md.example — gets the remaining examples backfilled on re-run, while
# any file they created or edited (an .example OR a live <skill>.md) is never
# touched. The directory is intentionally NOT gitignored (the scoped
# .prflow/.gitignore ignores only tmp/), so a team commits and shares its
# extensions.
#
# The skill list below is authoritative and is kept in sync with skills/ by a drift
# guard in lib/test/run.sh (it derives the expected set from skills/*/ and fails if
# the scaffolder forgets one). Each row is <skill-name>|<one-line hint>. Keep both
# fields apostrophe-free ASCII: a hint reaches a printf arg below, and an ASCII
# apostrophe in a single-quoted bash string would terminate it (shellcheck
# SC1073/SC1011) while a curly apostrophe would trip SC1112 (see CLAUDE.md).
EXTENSIONS_DIR="$DEST/skill-extensions"
OLD_EXTENSIONS_DIR="$DEST/prompt-extensions"
# TRANSITIONAL DIRECTORY-RENAME MIGRATION (issue #170). Rename prompt-extensions/ to
# skill-extensions/ IN PLACE before the mkdir/create below, or a fresh skill-extensions/
# created beside an un-migrated prompt-extensions/ spuriously trips the both-present
# conflict arm. Best-effort: an unwritable target logs, leaves the old directory, and the
# scaffold continues (exit 0).
if [ -d "$OLD_EXTENSIONS_DIR" ] && [ -d "$EXTENSIONS_DIR" ]; then
  # Both present: a consumer already created skill-extensions/ while keeping the old dir.
  # Touch neither and name the conflict so /prflow:init can relay it to the user.
  log "skill-extensions rename conflict: both $OLD_EXTENSIONS_DIR and $EXTENSIONS_DIR exist; leaving both untouched — merge them by hand, then delete $OLD_EXTENSIONS_DIR."
elif [ -d "$OLD_EXTENSIONS_DIR" ]; then
  if git -C "$TARGET_ROOT" ls-files --error-unmatch "$OLD_EXTENSIONS_DIR" >/dev/null 2>&1; then
    se_mover=(git -C "$TARGET_ROOT" mv)
  else
    se_mover=(mv)
  fi
  if se_ren_err="$("${se_mover[@]}" "$OLD_EXTENSIONS_DIR" "$EXTENSIONS_DIR" 2>&1)"; then
    log "migrated skill-extensions directory: renamed $OLD_EXTENSIONS_DIR to $EXTENSIONS_DIR (the prompt-extensions directory is now skill-extensions)."
  else
    log "could not migrate skill-extensions directory $OLD_EXTENSIONS_DIR to $EXTENSIONS_DIR${se_ren_err:+ ($se_ren_err)}; leaving the old directory in place (rename it by hand)."
  fi
fi
# Guard the directory create like every other write in this file: a failure
# (read-only .prflow, ENOSPC, perms) logs-and-skips the prompt-extension scaffolding
# rather than aborting the whole best-effort scaffold under `set -euo pipefail` (the
# documented contract at the top of this file). `mkdir -p` on an already-present
# directory is a success no-op, so this is idempotent.
# Do NOT create skill-extensions/ while the superseded prompt-extensions/ is still present
# (issue #170): the migration above did not complete (a failed rename or the both-present
# conflict arm). Creating an empty canonical dir here would leave both present and spuriously
# trip the both-present conflict arm on the next run, so leave it absent.
if [ -d "$OLD_EXTENSIONS_DIR" ]; then
  log "not creating $EXTENSIONS_DIR while $OLD_EXTENSIONS_DIR is still present (migration incomplete or a both-present conflict); readers fall back to the superseded directory per file, so your extensions keep loading — resolve the migration (merge into $EXTENSIONS_DIR and delete $OLD_EXTENSIONS_DIR), then re-run."
elif ! pe_mkdir_err="$(mkdir -p "$EXTENSIONS_DIR" 2>&1)"; then
  log "could not create $EXTENSIONS_DIR${pe_mkdir_err:+ ($pe_mkdir_err)}; skipping prompt-extension example scaffolding (scaffold continues)."
else
  # TRANSITIONAL SKILL-RENAME MIGRATION (issue #152). The receiving-code-review skill is
  # now `fix`, so a consumer's committed extension file is renamed IN PLACE here — this
  # is the ONE scaffolder both /prflow:init and install.sh run. Runs AHEAD of the
  # per-skill example loop so the loop's fix.md.example backfill sees the migrated state.
  # The tracked/untracked decision is a SELECTION made from git's own exit status, never
  # a PATH tool. Best-effort like every other write here: an unwritable target logs the
  # failure, leaves the old file, and the scaffold continues (exit 0).
  PE_OLD_EXT="$EXTENSIONS_DIR/receiving-code-review.md"
  PE_NEW_EXT="$EXTENSIONS_DIR/fix.md"
  PE_OLD_EXT_EXAMPLE="$EXTENSIONS_DIR/receiving-code-review.md.example"
  if [ -e "$PE_OLD_EXT" ] && [ -e "$PE_NEW_EXT" ]; then
    # Both present: a consumer already created fix.md while keeping the old file. Touch
    # neither and name the conflict so /prflow:init can relay it to the user.
    log "prompt-extension rename conflict: both $PE_OLD_EXT and $PE_NEW_EXT exist; leaving both untouched — merge them by hand, then delete $PE_OLD_EXT."
  elif [ -e "$PE_OLD_EXT" ]; then
    # Select the mover once: git mv when the file is tracked (keeps history and staging), a
    # plain mv otherwise.
    if git -C "$TARGET_ROOT" ls-files --error-unmatch "$PE_OLD_EXT" >/dev/null 2>&1; then
      pe_mover=(git -C "$TARGET_ROOT" mv)
    else
      pe_mover=(mv)
    fi
    if pe_ren_err="$("${pe_mover[@]}" "$PE_OLD_EXT" "$PE_NEW_EXT" 2>&1)"; then
      log "migrated prompt extension: renamed $PE_OLD_EXT to $PE_NEW_EXT (the receiving-code-review skill is now fix)."
    else
      log "could not migrate prompt extension $PE_OLD_EXT to $PE_NEW_EXT${pe_ren_err:+ ($pe_ren_err)}; leaving the old file in place (rename it by hand)."
    fi
  fi
  # TRANSITIONAL SKILL-RENAME MIGRATION (issue #216). The create-issue skill is now
  # `spec`; a consumer's committed create-issue.md extension is renamed IN PLACE here —
  # the create-issue -> spec twin of the fix migration above, with the same best-effort
  # tracked/untracked selection and both-present conflict handling.
  PE_CI_EXT="$EXTENSIONS_DIR/create-issue.md"
  PE_SPEC_EXT="$EXTENSIONS_DIR/spec.md"
  PE_CI_EXT_EXAMPLE="$EXTENSIONS_DIR/create-issue.md.example"
  if [ -e "$PE_CI_EXT" ] && [ -e "$PE_SPEC_EXT" ]; then
    log "prompt-extension rename conflict: both $PE_CI_EXT and $PE_SPEC_EXT exist; leaving both untouched — merge them by hand, then delete $PE_CI_EXT."
  elif [ -e "$PE_CI_EXT" ]; then
    if git -C "$TARGET_ROOT" ls-files --error-unmatch "$PE_CI_EXT" >/dev/null 2>&1; then
      pe_ci_mover=(git -C "$TARGET_ROOT" mv)
    else
      pe_ci_mover=(mv)
    fi
    if pe_ci_ren_err="$("${pe_ci_mover[@]}" "$PE_CI_EXT" "$PE_SPEC_EXT" 2>&1)"; then
      log "migrated prompt extension: renamed $PE_CI_EXT to $PE_SPEC_EXT (the create-issue skill is now spec)."
    else
      log "could not migrate prompt extension $PE_CI_EXT to $PE_SPEC_EXT${pe_ci_ren_err:+ ($pe_ci_ren_err)}; leaving the old file in place (rename it by hand)."
    fi
  fi
  # Remove a stale create-issue.md.example the loop below supersedes with spec.md.example.
  # Same best-effort git-rm-when-tracked / plain-rm arm as the receiving-code-review one.
  if [ -e "$PE_CI_EXT_EXAMPLE" ]; then
    if git -C "$TARGET_ROOT" ls-files --error-unmatch "$PE_CI_EXT_EXAMPLE" >/dev/null 2>&1; then
      pe_ci_rm_err="$(git -C "$TARGET_ROOT" rm -q -f -- "$PE_CI_EXT_EXAMPLE" 2>&1)" \
        || log "could not remove the stale $PE_CI_EXT_EXAMPLE${pe_ci_rm_err:+ ($pe_ci_rm_err)}; remove it by hand."
    else
      pe_ci_rm_err="$(rm -f "$PE_CI_EXT_EXAMPLE" 2>&1)" \
        || log "could not remove the stale $PE_CI_EXT_EXAMPLE${pe_ci_rm_err:+ ($pe_ci_rm_err)}; remove it by hand."
    fi
  fi
  # Remove a stale receiving-code-review.md.example — the loop below backfills the
  # fix.md.example that supersedes it. A tracked copy goes through git rm, which keeps the
  # index and worktree in sync; never cascade a failed git rm into a plain rm, which would
  # delete the worktree copy while the path stays staged and desync the index. Best-effort:
  # a failure logs a breadcrumb and the scaffold continues.
  if [ -e "$PE_OLD_EXT_EXAMPLE" ]; then
    if git -C "$TARGET_ROOT" ls-files --error-unmatch "$PE_OLD_EXT_EXAMPLE" >/dev/null 2>&1; then
      pe_rm_err="$(git -C "$TARGET_ROOT" rm -q -f -- "$PE_OLD_EXT_EXAMPLE" 2>&1)" \
        || log "could not remove the stale $PE_OLD_EXT_EXAMPLE${pe_rm_err:+ ($pe_rm_err)}; remove it by hand."
    else
      pe_rm_err="$(rm -f "$PE_OLD_EXT_EXAMPLE" 2>&1)" \
        || log "could not remove the stale $PE_OLD_EXT_EXAMPLE${pe_rm_err:+ ($pe_rm_err)}; remove it by hand."
    fi
  fi
  # Remove a stale specs.md.example an earlier scaffold minted (issue #200): the specs alias
  # owns no extension file now, so every spec command name reads spec.md. Same best-effort
  # git-rm-when-tracked / plain-rm-otherwise arm as the receiving-code-review.md.example
  # removal above; a failure logs a breadcrumb and the scaffold continues.
  pe_specs_example="$EXTENSIONS_DIR/specs.md.example"
  if [ -e "$pe_specs_example" ]; then
    if git -C "$TARGET_ROOT" ls-files --error-unmatch "$pe_specs_example" >/dev/null 2>&1; then
      pe_specs_rm_err="$(git -C "$TARGET_ROOT" rm -q -f -- "$pe_specs_example" 2>&1)" \
        || log "could not remove the stale $pe_specs_example${pe_specs_rm_err:+ ($pe_specs_rm_err)}; remove it by hand."
    else
      pe_specs_rm_err="$(rm -f "$pe_specs_example" 2>&1)" \
        || log "could not remove the stale $pe_specs_example${pe_specs_rm_err:+ ($pe_specs_rm_err)}; remove it by hand."
    fi
  fi
  pe_created=0
  while IFS='|' read -r pe_skill pe_hint; do
    [ -n "$pe_skill" ] || continue
    pe_target="$EXTENSIONS_DIR/$pe_skill.md.example"
    pe_live="$EXTENSIONS_DIR/$pe_skill.md"
    # Per-file backfill (issue #118; regeneration added in #576): skip creation ONLY when no
    # example exists yet AND a LIVE <skill>.md already exists (the adopter activated this
    # extension — a redundant <skill>.md.example beside it is clutter). Do NOT skip merely
    # because the .example exists: an example an older release wrote must be regenerated so its
    # guidance does not stay stale forever (the overwrite is guarded below to touch only a
    # DIFFERING example, so an adopter's byte-identical copy is left alone). Both `[ ... ]`
    # tests sit inside the `if` condition (exempt from `set -e`) leading to a single rc-0
    # `continue`, so the guard cannot abort the loop under `set -euo pipefail`; the live
    # <skill>.md is read-only here (never created, modified, or deleted).
    if [ ! -e "$pe_target" ] && [ -e "$pe_live" ]; then
      continue
    fi
    # The body is itself one Markdown comment block: the first line opens `<!--`, the
    # last closes `-->`. printf '%s\n' prints each argument on its own line, so the
    # static lines (single-quoted, apostrophe-free ASCII) and the interpolated
    # lines ($pe_skill / $pe_hint, double-quoted) compose without word-splitting.
    #
    # Write to a temp then `mv` into place ATOMICALLY — the same write-candidate-then-mv
    # idiom rewrite_config_if_changed uses above. This is the log-and-continue contract
    # (a per-file failure must not abort the whole scaffold under `set -e`: the `if`
    # condition exempts the failure, and the breadcrumb names the file) PLUS atomicity:
    # the final `<skill>.md.example` only ever appears complete, so a failed/partial
    # write (read-only dir, ENOSPC mid-write) can never leave a truncated file that a
    # later run then mistakes for a complete example. On failure only the temp is removed;
    # the target is untouched.
    pe_tmp="$pe_target.tmp"
    # The body is written in three grouped printf calls so the spec example can
    # carry INERT `## Audit dimensions` (Step 3.6 audit forwarding) and `## Evidence axes`
    # (read by the Step 1 investigators, issue #548) samples between the boilerplate and the
    # closing `-->`. The samples stay
    # INSIDE the comment block, so the whole body is still a single HTML comment (the
    # scaffold-pe AC3 single-comment-block invariant holds) and a misrename injects nothing.
    # No bash array is used (`"${arr[@]}"` on an empty array errors under macOS bash 3.2 +
    # `set -u`); a per-skill `if` branch keeps it portable.
    # Chain the three printf calls with `&&` so an intermediate write failure propagates
    # as the brace group's exit status (a group's status is otherwise its LAST command —
    # the tiny closing `-->` printf — which could clear after an earlier printf failed and
    # promote a truncated file). This restores the pre-refactor single-printf "any write
    # error fails closed" contract that the atomic-mv comment below relies on.
    if {
         printf '%s\n' \
           '<!--' \
           "PRFlow prompt-extension example for the $pe_skill skill." \
           '' \
           'This directory (.prflow/skill-extensions/) holds consumer-owned prompt extensions for PRFlow skills.' \
           'Drop a file named <skill-name>.md here (no .example suffix) and its contents' \
           'are appended VERBATIM to the end of that skill prompt every time it runs. It' \
           'is an upgrade-safe way to add repo-specific instructions without forking the' \
           'plugin. Marketplace updates never touch this directory. When no file exists' \
           'for a skill, that skill behaves exactly as it does today (the no-op path).' \
           '' \
           "Useful extension for $pe_skill: $pe_hint" \
           '' \
           'To activate, copy this file to the same name without the .example suffix' \
           "(for example $pe_skill.md.example becomes $pe_skill.md) and replace" \
           'this comment with your own instructions.' &&
         { [ "$pe_skill" != "spec" ] || printf '%s\n' \
             '' \
             'Step 3.6 (the fresh-context audit) reads an optional "## Audit dimensions"' \
             'section from this extension and forwards it to the audit subagent. Example' \
             'section (inert until you activate this file):' \
             '' \
             '## Audit dimensions' \
             '- A repo-specific invariant every issue must respect, named with what would falsify it.' \
             '' \
             'Each Step 1 investigator loads this extension and follows what it asks of' \
             'the investigation, such as an "## Evidence axes" section. Example section' \
             '(inert until you activate this file):' \
             '' \
             '## Evidence axes' \
             '- A repo-specific evidence axis every issue must record, named with what to check.'; } &&
         printf '%s\n' '-->'
       } > "$pe_tmp"; then
      # Regeneration guard (issue #576): move the freshly built body into place only when the
      # target is absent or its content DIFFERS (CRLF aside) — so a stale example is refreshed
      # while an already-matching one (and every idempotent re-run) is left byte-identical.
      if [ -e "$pe_target" ] && devflow_files_match_crlf_insensitive "$pe_tmp" "$pe_target"; then
        rm -f "$pe_tmp"
      elif mv "$pe_tmp" "$pe_target"; then
        pe_created=$((pe_created + 1))
      else
        # mv MUST stay in the elif condition (set -e exempt): moving it to a bare statement
        # makes a missing/failing mv abort the whole scaffold with rc 127 on a host without
        # mv, instead of taking this best-effort breadcrumb path (issue #576 regression).
        rm -f "$pe_tmp"
        log "could not move the example into place for $pe_target; skipping it (scaffold continues)."
      fi
    else
      # Remove only the temp candidate — never a partial $pe_target (mv is atomic, so
      # the target was never partially written). A lingering temp is harmless: it ends in
      # .tmp (not .md.example), so it matches neither the loader nor this loop, and a later
      # re-run truncates it anew.
      rm -f "$pe_tmp"
      log "could not write $pe_target; skipping this prompt-extension example (scaffold continues)."
    fi
  done <<'PE_SKILLS'
spec|extend the generated issue body with links to your house tracker or test-case system
story|add product questions or story-body sections your team expects in every user story
docs|point the docs pass at extra documentation roots specific to your repo
docs-bootstrap-external|describe your public docs-site structure so the external bootstrap matches it
docs-bootstrap-internal|name the internal doc conventions and directory layout your team follows
docs-release-notes|match your release-notes house style; declare a `## Release convention` section with `bump-commit-subject-prefix:` and `version-manifest:` lines so Step 4b can reconcile your CHANGELOG
docs-sync-external|list which internal sections are confidential and must never reach external docs
docs-sync-internal|flag the code areas whose internal docs your team keeps especially current
docs-verify|name the topics whose internal docs your team treats as load-bearing
implement|add repo-specific implementation constraints the orchestrator must honor, e.g. a `## Versioning policy` section naming the versioning artifact the issue-claim auditor and Phase 3 gate read. Implement refuses to complete when its completion command reports any skipped test, so scope that command in implement.md to report no skipped tests
init|add post-scaffold setup steps unique to your repo
optimize|name extra instruction files or memory stores the audit should cover
pr-description|enforce your PR-description template sections and required labels
fix|add house rules for how review feedback is evaluated, verified, and pushed back on
requesting-code-review|tune what the internalized final-pass reviewer prioritizes for your codebase
retrospective|add house criteria for what counts as a clean PR in the retrospective
retrospective-audit|name the intervention patterns your team prioritizes when auditing
challenge|add domain constraints and evidence sources for challenging proposals
help|name your team's support channel or extra setup checks for troubleshooting
retrospective-weekly|tune which authors and time window the weekly loop scans
review|add house review rules the reviewer must enforce
review-and-fix|add house review rules and fix-loop guardrails specific to your repo
PE_SKILLS
  if [ "$pe_created" -gt 0 ]; then
    log "created/backfilled $pe_created prompt-extension example(s) in $EXTENSIONS_DIR/ (rename <skill>.md.example to <skill>.md to activate)"
  fi
fi

# The skill-config-key migration (issue #216): create_issue -> spec, read from the
# map's skill_config_keys block. A superseded key whose new name is absent, or holds
# the shipped example value, is renamed carrying the consumer value; both present
# with a non-example new value is a conflict reported and left alone. Runs before
# the backfill below so the merge finds nothing absent to graft. Best-effort: an
# unreadable config or map writes nothing (exit 2).
PRFLOW_MIGRATE_SKILL_PY='
import json, sys
sys.stdout.reconfigure(newline="\n")

cfg_path, out_path, map_path, example_path = sys.argv[1:5]
try:
    with open(cfg_path, encoding="utf-8") as fh:
        cfg = json.load(fh)
    with open(map_path, encoding="utf-8") as fh:
        renames = json.load(fh).get("skill_config_keys") or {}
    with open(example_path, encoding="utf-8") as fh:
        example = json.load(fh)
except Exception as exc:
    sys.stderr.write(str(exc) + "\n")
    sys.exit(2)
if not isinstance(cfg, dict) or not isinstance(renames, dict):
    sys.stderr.write("config or rename map is not an object\n")
    sys.exit(2)
ex = example if isinstance(example, dict) else {}
changed = []
conflicts = []
result = {}
for key, value in cfg.items():
    new = renames.get(key)
    if new is None:
        result[key] = value
        continue
    if new not in cfg:
        result[new] = value
        changed.append(key + " -> " + new)
        continue
    if new in ex and cfg[new] == ex[new]:
        changed.append(key + " -> " + new + " (the existing " + new
                       + " block still held the shipped example default and was replaced)")
        continue
    conflicts.append((key, new))
    result[key] = value
for old, new in renames.items():
    if old in cfg and new in cfg and new in ex and cfg[new] == ex[new]:
        result[new] = cfg[old]
with open(out_path, "w", encoding="utf-8") as fh:
    json.dump(result, fh, indent=2)
    fh.write("\n")
for line in changed:
    sys.stdout.write("CHANGED\t" + line + "\n")
for old_disp, new_disp in conflicts:
    sys.stdout.write("CONFLICT\t" + old_disp + "\t" + new_disp + "\n")
'

if [ ! -f "$RENAME_MAP" ]; then
  log "rename map not found at $RENAME_MAP; skipping the superseded config-key migration (is the plugin install complete?)."
elif ! command -v python3 >/dev/null 2>&1; then
  log "no working python3; skipping the superseded config-key migration and leaving $CONFIG unchanged (the backfill guard below still refuses to graft a new-name key beside a superseded one)."
else
  SKILL_MIG_TMP="$(mktemp)"; SKILL_MIG_ERR="$(mktemp)"
  skill_mig_rc=0
  skill_mig_out="$(python3 -c "$PRFLOW_MIGRATE_SKILL_PY" "$CONFIG" "$SKILL_MIG_TMP" "$RENAME_MAP" "$EXAMPLE" 2>"$SKILL_MIG_ERR")" || skill_mig_rc=$?
  if [ "$skill_mig_rc" -ne 0 ]; then
    skill_mig_err="$(cat "$SKILL_MIG_ERR")"
    log "superseded skill-config-key migration could not read $CONFIG${skill_mig_err:+ ($skill_mig_err)}; leaving it unchanged."
  else
    while IFS="$(printf '\t')" read -r kind detail extra; do
      [ -n "$kind" ] || continue
      case "$kind" in
        CHANGED)
          log "migrated superseded config key in $CONFIG: $detail" ;;
        CONFLICT)
          log "NOT migrating $detail in $CONFIG: both it and $extra are present and $extra differs from the shipped example, so it is a deliberate edit this migration must not discard. Resolve it by hand — delete the $detail block to keep your $extra value, or delete the $extra block to have $detail migrated on the next run." ;;
      esac
    done <<PRFLOW_SKILL_MIG_REPORT
$skill_mig_out
PRFLOW_SKILL_MIG_REPORT
    rewrite_config_if_changed "$CONFIG" "$SKILL_MIG_TMP" \
      "renamed superseded skill config keys in $CONFIG (your values carried across unchanged)." \
      "could not compare the skill-migrated config against $CONFIG; leaving it unchanged."
  fi
  rm -f "$SKILL_MIG_TMP" "$SKILL_MIG_ERR"
fi

# Backfill newly-introduced keys into an EXISTING config.json. A recursive
# deep-merge ($example * $config) adds any key present in the example but absent
# from the repo's config — at any nesting depth (e.g. prflow_implement.update_branch_checkpoints)
# — so an in-place upgrade (re-run install.sh / /prflow:init) lets adopters
# discover and opt into new features instead of silently drifting behind the
# example. jq's `*` recurses objects with the RIGHT operand winning, so a value
# the user already set is never overwritten and an array they already have
# (e.g. allowed_tools) is kept with its exact contents (arrays are replaced by the
# right operand — the user's — not merged/reordered/deduped). Recursion stops
# wherever the user's value diverges in type from the example (e.g. a scalar where
# the example now nests an object): the user's value still wins wholesale, so
# nested defaults under it are NOT backfilled. A key the user deleted is re-added
# with its documented default; PRFlow doesn't track deletions.
# Best-effort, mirroring detect-project-tools.sh (trap-guarded temp, non-fatal
# logs): a missing jq, a malformed config.json, or a jq merge/compare failure logs
# and skips without aborting the scaffold. Only rewrites when the merge actually
# changes something, so an up-to-date config is a quiet no-op (no mtime churn).
# Runs before detection so the tool/setup union below operates on a config that
# already has the full key set.
if ! "$DEVFLOW_JQ" --version >/dev/null 2>&1; then
  log "no usable jq (missing or not executable); skipping config-key backfill (install jq, or set DEVFLOW_JQ to a working jq/jq.exe, to migrate newly-added keys)."
elif ! "$DEVFLOW_JQ" -e . "$CONFIG" >/dev/null 2>&1; then
  log "existing $CONFIG is not valid JSON; skipping config-key backfill (fix or delete it to re-scaffold)."
else
  BACKFILL_TMP="$(mktemp)"; BACKFILL_ERR="$(mktemp)"
  trap 'rm -f "$BACKFILL_TMP" "$BACKFILL_ERR"' EXIT
  if ! "$DEVFLOW_JQ" -n --slurpfile ex "$EXAMPLE" --slurpfile cfg "$CONFIG" \
        --slurpfile ren "$RENAME_MAP" '
        ($cfg[0]) as $orig
        | ($ren[0].skill_config_keys // {}) as $renames
        | ($ex[0] * $cfg[0])
        # SUPERSEDED-KEY ANTI-GRAFT GUARD (issues #988, #216). The deep merge adds
        # any key the example has and the config lacks, so it would create a new
        # block holding EXAMPLE DEFAULTS beside the consumers untouched superseded
        # block -- readers would then resolve the new key and get defaults instead
        # of the values that are right there. Drop any new-name key the merge
        # grafted while its superseded counterpart is still present in the ORIGINAL
        # config. Keying on $orig (not on the merged result) is what makes this hold
        # on the migration path (nothing left to guard), the conflict path, and the
        # path where a missing python3 skipped the migration. With no rename map the
        # --slurpfile load fails and the backfill leaves the config unchanged, and
        # when jq itself is unusable the backfill is skipped, so no graft is possible.
        | reduce ($renames | to_entries[]) as $pair (.;
            if ($orig | has($pair.key)) and (($orig | has($pair.value)) | not)
            then del(.[$pair.value]) else . end)' \
        > "$BACKFILL_TMP" 2>"$BACKFILL_ERR"; then
    # A genuine merge failure (odd jq build, OOM, corrupt template, missing rename map) is logged and
    # skipped — never masked as a silent no-op, and never aborts the scaffold. The
    # captured jq stderr is surfaced so the failure mode is actionable rather than
    # a fixed, ambiguous "(jq error)".
    bf_err="$(cat "$BACKFILL_ERR")"
    log "config-key backfill merge failed (jq error)${bf_err:+: $bf_err}; leaving $CONFIG unchanged."
  else
    # Rewrite only when the merge actually changed something; a jq normalization
    # failure leaves the config untouched (fail-safe) rather than overwriting
    # from a comparison we can't trust. See rewrite_config_if_changed.
    rewrite_config_if_changed "$CONFIG" "$BACKFILL_TMP" \
      "backfilled newly-added keys into $CONFIG from the example (your values and arrays kept)." \
      "could not compare the merged config against $CONFIG; leaving it unchanged."
  fi
  rm -f "$BACKFILL_TMP" "$BACKFILL_ERR"
  trap - EXIT
fi

# Drop `effort` from an agent_overrides entry whose `model` is `haiku` or begins
# `claude-haiku-`. The
# engine ignores a per-agent effort; the backfill above only ADDS keys (see the
# deletion-tracking note above), so this pass is the one that removes it —
# narrow (only that combination), idempotent, and best-effort with the same
# mtime-churn guard as the backfill: an already-clean config is a quiet no-op.
if "$DEVFLOW_JQ" --version >/dev/null 2>&1 && "$DEVFLOW_JQ" -e . "$CONFIG" >/dev/null 2>&1; then
  # Anti-silent-failure breadcrumb: if agent_overrides exists but is not an
  # object (hand-corrupted to an array/string/scalar), the cleanup filter below
  # still RUNS but no-ops via its `else .` arm (leaving the malformed value as-is).
  # Surface that we saw it, so the no-op is not an ambiguous "nothing to do" — and
  # word it as a no-op, NOT a "skip", so nobody mistakes it for the genuine
  # jq-missing skip below and adds a real `continue` that would strand the EXIT
  # trap set just after this probe. Capture the probe's exit status
  # (via `|| ao_rc=$?`, which keeps the failing assignment off `set -e`) instead
  # of folding a jq error into "null" with `|| printf 'null'`: when `prflow_review`
  # ITSELF is a non-object (e.g. a string), `.agent_overrides` indexing errors
  # (rc≠0) rather than yielding "null", and the old fold suppressed this very
  # breadcrumb — leaving only the generic "cleanup failed (jq error)" line below
  # to (mis)explain a corrupt config. Distinguish probe-error from genuinely-absent.
  ao_rc=0
  ao_type="$("$DEVFLOW_JQ" -r '.prflow_review.agent_overrides | type' "$CONFIG" 2>/dev/null)" || ao_rc=$?
  if [ "$ao_rc" -ne 0 ]; then
    log "could not inspect .prflow_review.agent_overrides in $CONFIG (jq error — is prflow_review itself a non-object?); the Haiku effort-cleanup below will no-op."
  elif [ "$ao_type" != "object" ] && [ "$ao_type" != "null" ]; then
    log "agent_overrides is present but not an object ($ao_type); the Haiku effort-cleanup below will no-op (the non-object value is left untouched)."
  fi
  # issue #1646: rewrite each agent_overrides `model` to its accepted alias BEFORE the
  # Haiku effort-strip (so a rewritten Haiku id hits that strip's alias arm); keep these
  # family arms in sync with VALID_MODELS (resolve-review-overrides.py) and the schema enum.
  MODELALIAS_TMP="$(mktemp)"; MODELALIAS_ERR="$(mktemp)"
  trap 'rm -f "$MODELALIAS_TMP" "$MODELALIAS_ERR"' EXIT
  if ! "$DEVFLOW_JQ" '
        if (.prflow_review | type) == "object" and (.prflow_review.agent_overrides | type) == "object" then
          .prflow_review.agent_overrides |= with_entries(
            if (.value | type) == "object" and ((.value.model | type) == "string")
            then .value.model |= (
              if startswith("claude-sonnet-") then "sonnet"
              elif startswith("claude-opus-") then "opus"
              elif startswith("claude-haiku-") then "haiku"
              elif startswith("claude-fable-") then "fable"
              else . end)
            else . end)
        else . end' "$CONFIG" > "$MODELALIAS_TMP" 2>"$MODELALIAS_ERR"; then
    ma_err="$(cat "$MODELALIAS_ERR")"
    log "agent_overrides model-alias rewrite failed (jq error)${ma_err:+: $ma_err}; leaving $CONFIG unchanged."
  else
    rewrite_config_if_changed "$CONFIG" "$MODELALIAS_TMP" \
      "rewrote agent_overrides model values to their accepted aliases (sonnet/opus/haiku/fable) in $CONFIG." \
      "could not compare the model-alias rewrite against $CONFIG; leaving it unchanged."
  fi
  rm -f "$MODELALIAS_TMP" "$MODELALIAS_ERR"
  trap - EXIT
  CLEANUP_TMP="$(mktemp)"; CLEANUP_ERR="$(mktemp)"
  trap 'rm -f "$CLEANUP_TMP" "$CLEANUP_ERR"' EXIT
  if ! "$DEVFLOW_JQ" '
        if (.prflow_review | type) == "object" and (.prflow_review.agent_overrides | type) == "object" then
          .prflow_review.agent_overrides |= with_entries(
            if (.value | type) == "object"
               and (((.value.model | strings) // "") | (. == "haiku" or startswith("claude-haiku-")))
               and (.value | has("effort"))
            then .value |= del(.effort) else . end)
        else . end' "$CONFIG" > "$CLEANUP_TMP" 2>"$CLEANUP_ERR"; then
    # Surface the captured jq stderr so a genuine execution failure is actionable
    # rather than a fixed, ambiguous "(jq error)".
    cu_err="$(cat "$CLEANUP_ERR")"
    log "Haiku effort-cleanup failed (jq error)${cu_err:+: $cu_err}; leaving $CONFIG unchanged."
  else
    rewrite_config_if_changed "$CONFIG" "$CLEANUP_TMP" \
      "removed unsupported 'effort' from Haiku-pinned agent_overrides in $CONFIG (Claude Haiku rejects effort with HTTP 400)." \
      "could not compare the Haiku effort-cleanup against $CONFIG; leaving it unchanged."
  fi
  rm -f "$CLEANUP_TMP" "$CLEANUP_ERR"
  trap - EXIT
  # Move a model still set to an earlier shipped Opus default to the current one. The match
  # is exact, so a provider id, a `[1m]` id, another family and a newer Opus are all kept.
  # When the shipped Opus default changes, add the outgoing id to the list.
  OPUS_TMP="$(mktemp)"; OPUS_ERR="$(mktemp)"
  trap 'rm -f "$OPUS_TMP" "$OPUS_ERR"' EXIT
  for opus_key in claude_model prflow_retrospective.audit_model; do
    if ! opus_old="$("$DEVFLOW_JQ" -r ".$opus_key" "$CONFIG" 2>/dev/null)"; then
      log "could not read $opus_key in $CONFIG (jq error — is its section a non-object?); leaving it unchanged."
      continue
    fi
    opus_old="${opus_old//$'\r'/}"
    case "$opus_old" in
      claude-opus-4-7|claude-opus-4-8|claude-opus-5|claude-opus-5-5) ;;
      *) continue ;;
    esac
    if ! "$DEVFLOW_JQ" --slurpfile ex "$EXAMPLE" ".$opus_key = \$ex[0].$opus_key" \
          "$CONFIG" > "$OPUS_TMP" 2>"$OPUS_ERR"; then
      op_err="$(cat "$OPUS_ERR")"
      log "Opus default upgrade failed (jq error)${op_err:+: $op_err}; leaving $opus_key in $CONFIG unchanged."
      continue
    fi
    rewrite_config_if_changed "$CONFIG" "$OPUS_TMP" \
      "moved $opus_key in $CONFIG from $opus_old, an earlier shipped default, to the current one; to stay on an older Opus, see https://prflow.ai/docs/configuration/core-settings#staying-on-an-older-opus" \
      "could not compare the Opus default upgrade against $CONFIG; leaving $opus_key unchanged."
  done
  rm -f "$OPUS_TMP" "$OPUS_ERR"
  trap - EXIT
else
  # The backfill block above already logs the specific reason for the SAME guard
  # (jq missing / invalid JSON); cross-reference it here so this line reads as one
  # resolved cause rather than a second, distinct problem — while still emitting
  # its own breadcrumb so the model rewrites and Haiku migration are never
  # silently dependent on the backfill block for their skip notice.
  log "skipping Haiku effort-cleanup, the agent_overrides model-alias rewrite and the Opus default upgrade for the same reason as the backfill skip above (jq missing or $CONFIG not valid JSON)."
fi

# Language-aware tool/runtime auto-population. Scans the target repo and merges
# the matching per-language presets into config.json (idempotent union — safe
# whether config.json was just scaffolded or kept). Lives in its own script so
# the dumb file-copy above stays inspection-free; best-effort, so a missing jq
# never blocks the scaffold. Both entry points (install.sh + /prflow:init)
# reach it through here, so detection can't drift between them.
DETECT="$SELF_DIR/detect-project-tools.sh"
if [ -x "$DETECT" ]; then
  # SCAN_ROOT is already resolved to a non-empty value above, so the detector's own
  # default is never the thing that decides here — one resolution site, not two.
  bash "$DETECT" "$TARGET_ROOT" "$SCAN_ROOT" || log "auto-detection step failed (non-fatal); config left as-is."
else
  log "detect-project-tools.sh not found next to the scaffolder; skipping language auto-detection."
fi
