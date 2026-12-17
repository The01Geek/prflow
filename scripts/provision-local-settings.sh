#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Daniel Radman
# SPDX-License-Identifier: MIT
# provision-local-settings.sh — provision a consumer repo's PROJECT
# .claude/settings.json with PRFlow's local/interactive-tier conveniences.
#
# Invoked ONLY from the /prflow:init skill flow — never from scaffold-config.sh
# or install.sh. The cloud (CI) tier runs under claude-code-action with its own
# deterministic allowlist profile and consumes neither a local marketplace
# install nor a local permission mode, so a settings file there is pointless;
# keeping this out of the shared scaffolder is what guarantees a cloud-only
# install.sh run writes no .claude/settings.json (issue #88, AC 7).
#
# It deep-merges the PRFlow marketplace registration into the project settings,
# additively and WITHOUT clobbering any value the user already set:
#   - extraKnownMarketplaces["devflow-marketplace"]  (a github source for
#       The01Geek/prflow + autoUpdate:true) and
#       enabledPlugins["prflow@devflow-marketplace"]=true.
# Every exit-0 run also prints one `auto-update:` line, built only from the project
# entry after the merge and the user entry the conflict guard reads. The files cannot
# show whether auto-update is actually on, so it never reports on.
#
# NOTE — this PROJECT-scope provisioner writes no env var of its own: Claude Code
# honors a permission-gating env var only from user scope (~/.claude/settings.json)
# or managed settings, so writing one into the project .claude/settings.json is a
# silent no-op. PRFlow's one env-var write lives in the sibling
# provision-user-settings.sh, which /prflow:init runs to write the task-tools opt-in
# (CLAUDE_CODE_ENABLE_TODO_TOOLS) to USER scope; keeping the two separate is what
# guarantees the project file still gains no env block (issue #88 / #207).
#
# Mirrors scaffold-config.sh's contract: deterministic, idempotent, never
# clobbers user values, prints a stable `devflow-settings:` breadcrumb per
# outcome, and is safe to re-run. The merge is `$defaults * $existing` (jq deep
# merge with the user's value winning at every depth), so a key the user already
# set is preserved and only the absent keys are filled.
#
# Usage: provision-local-settings.sh [TARGET_REPO_ROOT]
#   TARGET_REPO_ROOT  repo root to provision (default: git toplevel, else cwd)
#
# Exit codes:
#   0  settings provisioned, or already complete ("nothing changed").
#   2  any precondition or I/O failure — the existing .claude/settings.json is
#      a directory (not a regular file), unreadable, could not be read into a
#      variable, contains a NUL byte, is not valid JSON, or is valid JSON of the
#      wrong shape (a non-object root, or a PRFlow object-valued path present as
#      a non-object); or jq is missing; or the settings dir / temp file could not
#      be created or the merged file could not be written. In every exit-2 case the
#      existing file is left BYTE-FOR-BYTE UNCHANGED and a specific `devflow-settings:`
#      breadcrumb names the cause.
set -euo pipefail

# jq binary: resolved once via the resolver sourced from the sibling lib/ directory (issue #247);
# best-effort — a copied/vendored deployment without lib/ falls back to bare
# `jq` with a breadcrumb rather than aborting under set -e.
# shellcheck source=../lib/resolve-jq.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../lib/resolve-jq.sh" \
  || { echo "prflow: resolve-jq.sh could not be sourced from ../lib relative to ${BASH_SOURCE[0]} — using bare 'jq' (set DEVFLOW_JQ to override)" >&2; : "${DEVFLOW_JQ:=jq}"; }

log()  { printf 'devflow-settings: %s\n' "$1"; }
warn() { printf 'devflow-settings: %s\n' "$1" >&2; }

TARGET_ROOT="${1:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"
SETTINGS_DIR="$TARGET_ROOT/.claude"
SETTINGS="$SETTINGS_DIR/settings.json"

if ! "$DEVFLOW_JQ" --version >/dev/null 2>&1; then
  warn "no usable jq (missing or not executable); cannot provision $SETTINGS (install jq, or set DEVFLOW_JQ to a working jq/jq.exe, then re-run /prflow:init)."
  exit 2
fi

# The identifiers this script writes are DERIVED from the single identity source
# (lib/plugin-identity.json + .claude-plugin/plugin.json) through lib/plugin_identity.py
# — the one reader — never spelled as literals here, so a change to the declared
# identifier set reaches this provisioner without it being re-edited. python3 is a
# hard PRFlow prerequisite (lib/preflight.sh), so this is a preflight-guaranteed
# derivation, not a non-preflight PATH tool deciding what gets written.
# FAILS CLOSED: an unestablished identifier set writes nothing (exit 2) rather than
# guessing a key name and provisioning a marketplace registration that never resolves.
DEVFLOW_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../lib"
if ! IDENTITY_JSON="$(python3 "$DEVFLOW_LIB_DIR/plugin_identity.py" --json 2>/dev/null)" \
   || [ -z "$IDENTITY_JSON" ]; then
  warn "the accepted plugin/marketplace identifier set could not be established from lib/plugin-identity.json + .claude-plugin/plugin.json (run 'python3 $DEVFLOW_LIB_DIR/plugin_identity.py --json' to see why); left $SETTINGS unchanged and provisioned nothing."
  exit 2
fi
MK="$(printf '%s' "$IDENTITY_JSON" | "$DEVFLOW_JQ" -r .marketplace_canonical)" || MK=""
MK="${MK//$'\r'/}"
[ -n "$MK" ] || warn "could not derive the marketplace name from the resolved plugin identity; the auto-update line cannot be evaluated."

# The PRFlow defaults, composed from the derived canonical identifiers. The merge
# below is `$defaults * $existing`, so the user's value wins at every depth and only
# keys they have not set are filled. permissions.defaultMode is intentionally absent,
# and no env var is written — see the NOTE in the header.
# `if !` so a jq failure here fails CLOSED instead of leaving DEFAULTS empty and
# feeding `--argjson defaults ""` into the guard below.
if ! DEFAULTS="$(printf '%s' "$IDENTITY_JSON" | "$DEVFLOW_JQ" '
  {
    extraKnownMarketplaces: {
      (.marketplace_canonical): {
        source: { source: "github", repo: "The01Geek/prflow" },
        autoUpdate: true
      }
    },
    enabledPlugins: { (.canonical_plugin_spec): true }
  }')" || [ -z "$DEFAULTS" ]; then
  warn "could not compose the PRFlow settings defaults from the resolved plugin identity; left $SETTINGS unchanged and provisioned nothing."
  exit 2
fi

# USER-SCOPE marketplace conflict guard (#317). Resolve via CLAUDE_CONFIG_DIR, never the sibling
# provision-user-settings.sh's $HOME/.claude — Claude Code consults this file, and a project entry
# written over a different registration here shadows it. Derive the source from $DEFAULTS, not a literal.
USER_SETTINGS="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/settings.json"
# The user marketplace entry for the auto-update line: USER_READ=no on every arm below that
# skips the read, so the line reports the file unread instead of "no entry".
USER_ENTRY=null; USER_READ=yes
if [ -d "$USER_SETTINGS" ]; then
  USER_READ=no
  warn "user-scope $USER_SETTINGS is a directory, not a file; skipped the marketplace conflict check and provisioned as usual."
elif [ -e "$USER_SETTINGS" ]; then
  if [ ! -r "$USER_SETTINGS" ]; then
    USER_READ=no
    warn "user-scope $USER_SETTINGS is present but not readable; skipped the marketplace conflict check and provisioned as usual."
  else
    user_content=""
    if { IFS= read -r -d '' user_content < "$USER_SETTINGS"; } 2>/dev/null; then
      USER_READ=no
      warn "user-scope $USER_SETTINGS contains a NUL byte (not valid JSON text); skipped the marketplace conflict check and provisioned as usual."
    elif [ ! -r "$USER_SETTINGS" ]; then
      USER_READ=no
      warn "user-scope $USER_SETTINGS could not be read; skipped the marketplace conflict check and provisioned as usual."
    else
      case "$user_content" in
        *[![:space:]]*)
          # `if !` fails CLOSED to no-conflict on the guard's OWN jq failure — a
          # bare assignment would mask the exit status and read USER_GUARD empty.
          # Output is "<user entry as JSON> <verdict>"; the verdict is split off by the last space,
          # so it keeps any CR a native jq.exe appends and compares exactly as a bare verdict would.
          if ! USER_GUARD="$(printf '%s' "$user_content" | "$DEVFLOW_JQ" -r \
               --argjson defaults "$DEFAULTS" --argjson id "$IDENTITY_JSON" '
               ($id.marketplace_canonical) as $mk
               | (.extraKnownMarketplaces[$mk]) as $u
               | ($defaults.extraKnownMarketplaces[$mk].source) as $want
               | ($u | tojson) + " " + (if ($u | type) == "object" and ($u | has("source"))
                   then (if $u.source == $want then "match" else "conflict" end)
                   elif $u == null then "absent"
                   else "conflict" end)' 2>/dev/null)"; then
            USER_READ=no
            warn "user-scope $USER_SETTINGS could not be classified (not valid JSON, or jq could not run); skipped the marketplace conflict check and provisioned as usual."
          # Several output lines mean several JSON values: never a conflict, and the file is reported unread.
          elif case "$USER_GUARD" in
                 *$'\n'*) USER_READ=no; USER_GUARD="null multiple"
                          warn "user-scope $USER_SETTINGS holds more than one JSON value; skipped the marketplace conflict check and provisioned as usual." ;;
               esac
               USER_VERDICT="${USER_GUARD##* }"; USER_ENTRY="${USER_GUARD% *}"; [ "$USER_VERDICT" = conflict ]; then
            log "user-scope $USER_SETTINGS already registers the \"$MK\" marketplace against a different source; NOT writing the project extraKnownMarketplaces entry (a project entry would shadow it), provisioning only enabledPlugins."
            if ! DEFAULTS="$(printf '%s' "$DEFAULTS" | "$DEVFLOW_JQ" 'del(.extraKnownMarketplaces)')"; then
              warn "could not drop the marketplace entry from the composed defaults after a user-scope conflict; left $SETTINGS unchanged and provisioned nothing."
              exit 2
            fi
          fi
          ;;
      esac
    fi
  fi
fi

# SUPERSEDED identifiers — every accepted identifier that is not the canonical one.
# A rename declares the previous id as an alias, and a repo provisioned under that
# previous id would otherwise keep BOTH registrations forever: Claude Code would
# install the plugin twice under two ids. So provisioning also MIGRATES, removing the
# superseded marketplace entry and the superseded enabledPlugins specs. Empty while no
# alias is declared, which makes this a strict no-op today.
if ! SUPERSEDED="$(printf '%s' "$IDENTITY_JSON" | "$DEVFLOW_JQ" -c '
  . as $i
  | { markets: $i.marketplace_names[1:],
      specs:   [ $i.plugin_specs[] | select(. != $i.canonical_plugin_spec) ] }')" \
   || [ -z "$SUPERSEDED" ]; then
  warn "could not derive the superseded plugin/marketplace identifiers from the resolved plugin identity; left $SETTINGS unchanged and provisioned nothing."
  exit 2
fi

# A DIRECTORY (or a symlink to one) at the settings path is treated as ABSENT by the
# `[ -f "$SETTINGS" ]` test below, so the create path would run and the atomic mv would
# land the temp file INSIDE the directory — reporting success while writing nothing the
# runtime reads (issue #1082). Fail closed with a specific breadcrumb, above the `[ -f ]`.
# Scope is the directory case ONLY: a dangling symlink and a FIFO are deliberately not
# caught here — the mv REPLACES them with a real settings file, which is correct, and a
# broader "non-regular file" guard would newly break a legitimate symlink-into-dotfiles
# setup. Do NOT widen the predicate and lean on a failing read: `$(<dir)` is host-dependent
# (nonzero on bash 3.2, zero on bash 5.3) and a FIFO read blocks forever.
if [ -d "$SETTINGS" ]; then
  warn "existing $SETTINGS is a directory, not a file; left it unchanged and provisioned nothing (remove or move the directory, then re-run /prflow:init)."
  exit 2
fi

# Resolve the existing settings into a JSON value to merge against.
#   - absent file                  -> start from {} (create it)
#   - empty / whitespace-only file -> benign, treat as {} (fill the keys)
#   - non-empty, parses as JSON    -> use it verbatim
#   - non-empty, does NOT parse    -> MALFORMED: bail without touching the file
EXISTING='{}'
if [ -f "$SETTINGS" ]; then
  # Distinguish an unreadable file (perms) from invalid JSON so the breadcrumb
  # names the real cause rather than misdirecting the user to "fix the JSON".
  if [ ! -r "$SETTINGS" ]; then
    warn "existing $SETTINGS is not readable (check permissions); left it unchanged and provisioned nothing."
    exit 2
  fi
  # Classify the file's content with BASH BUILTINS ONLY — never a non-preflight
  # PATH tool (was `[ -s ] && grep -q '[^[:space:]]'`, silently defeated when
  # grep does not resolve on PATH: it classified every file blank and let the
  # merge below clobber the user's whole settings). CLAUDE.md guard-class 2 — a
  # value that decides a SELECTION or an EMITTED result must not be derived
  # through a non-preflight PATH tool; mirrors scripts/resolve-command-trigger.sh.
  #
  # One builtin read does the whole classification. `read -r -d ''` reads up to
  # the first NUL byte:
  #   - returns 0            → a NUL was found: not JSON text, fail closed
  #     (exit 2). Using a builtin (not a slurp) matters because command
  #     substitution DISCARDS NUL bytes, so a `$(<file)` remedy would read a
  #     NUL-bearing file as blank and clobber it.
  #   - returns non-zero at EOF → a clean read; `settings_content` holds the
  #     whole file. `if`-capturing it (the group status + the `[ ! -r ]` re-test)
  #     keeps a file that became unreadable BETWEEN the `[ -r ]` pre-check and
  #     this read (deleted / replaced / chmod'd in the race) inside the
  #     exit-0-or-2 contract instead of aborting under set -e. (`[ ! -r ]` only
  #     disambiguates an open failure from EOF; a mid-read I/O error on a
  #     still-readable file is not deterministically reachable and is out of
  #     scope, per issue #1081's read-failure criterion.)
  # The group is wrapped `{ …; } 2>/dev/null` so a redirection-open error is
  # suppressed AFTER the group's stderr is redirected (an inline
  # `< "$f" 2>/dev/null` leaks the open error, which fires before 2>/dev/null
  # takes effect) — keeping the breadcrumb the only thing on the error channel.
  # Then a `case` classifies blankness: non-blank parses as JSON; blank /
  # whitespace-only / zero-byte leaves EXISTING at {} and fills the keys.
  #
  # HOST-BASH-VARIANCE NOTE (the assumption issue #1081 flagged "confirm before
  # implementing" — confirmed FALSE on this host, bash 5.2.21): the prescribed
  # `settings_content="$(<"$SETTINGS" 2>/dev/null)"` is NOT usable here — a
  # `2>/dev/null` INSIDE a `$(<file)` substitution defeats bash's fast-path read
  # and yields the empty string, which misclassifies every real settings file as
  # blank and clobbers it. The `read` builtin sidesteps both that and the
  # NUL-stripping above.
  settings_content=""
  if { IFS= read -r -d '' settings_content < "$SETTINGS"; } 2>/dev/null; then
    warn "existing $SETTINGS contains a NUL byte (not valid JSON text); left it unchanged and provisioned nothing (fix or remove it, then re-run /prflow:init)."
    exit 2
  elif [ ! -r "$SETTINGS" ]; then
    warn "existing $SETTINGS could not be read into a variable; left it unchanged and provisioned nothing."
    exit 2
  fi
  case "$settings_content" in
    *[![:space:]]*)
      if ! EXISTING="$("$DEVFLOW_JQ" . "$SETTINGS" 2>/dev/null)"; then
        warn "existing $SETTINGS is not valid JSON; left it unchanged and provisioned nothing (fix or remove it, then re-run /prflow:init)."
        exit 2
      fi
      ;;
  esac
fi

# Type-guard the shapes the deep-merge relies on. `jq .` above only proves the
# file PARSES; valid-but-corrupt shapes still slip through:
#   - a non-object ROOT (`[...]` or a bare scalar) — `$defaults * $existing` is a
#     jq error (object times array/scalar) that, under `set -euo pipefail`, aborts
#     the script with a raw jq message and exit 5, escaping the documented 0/2
#     contract with no breadcrumb;
#   - a non-object at any path the merge must recurse THROUGH — every object-valued
#     path in $defaults (extraKnownMarketplaces, its devflow-marketplace entry, that
#     entry's source object, enabledPlugins) — where the user holds a non-object
#     value. jq's `*` does not error there; it silently keeps the user's value and
#     drops PRFlow's whole subtree below it (e.g. a string at devflow-marketplace
#     drops the marketplace source + autoUpdate, so the plugin never auto-updates),
#     yet still exits 0 with a success breadcrumb.
# To catch EVERY level in one sweep (rather than enumerating them by hand and
# rediscovering the next level each review), derive the object-valued paths FROM
# $defaults and flag any that $root holds as a non-object. A wrong-typed value at a
# genuine LEAF (autoUpdate, the enable flag, source.repo) is NOT an
# object-valued path, so it is a legitimate user-wins clobber and is never flagged.
# All flagged shapes are corrupt settings, treated exactly like the malformed-JSON
# case above: a specific breadcrumb, exit 2, file left byte-for-byte unchanged
# (nothing written yet). Mirrors scaffold-config.sh, which type-checks a container
# is an object before recursing.
# Capture with `if !` so a failure of the guard's OWN jq fails CLOSED. A bare
# `BAD_SHAPE="$(…)"` assignment masks the command-substitution exit status from
# `set -e`, so a jq error inside the probe would leave BAD_SHAPE empty and sail
# past the `[ -n ]` check below as if the shape were validated — silently
# defeating the very guard meant to prevent a bad merge. Treat a probe failure as
# corrupt input (exit 2, file untouched).
if ! BAD_SHAPE="$(printf '%s' "$EXISTING" | "$DEVFLOW_JQ" -r --argjson defaults "$DEFAULTS" '
  . as $root
  | if ($root | type) != "object" then
      "the file is valid JSON but not a JSON object (\($root | type))"
    else
      ( [ ($defaults | paths) as $p
          | select(($defaults | getpath($p) | type) == "object") | $p ] as $objpaths
        | [ $objpaths[] | . as $p
            # Flag a path the user has PRESENT as a non-object (any type, including
            # null — jq merge treats a right-hand null as a winning value that
            # replaces the whole defaults subtree, so a present null silently drops
            # the PRFlow setting just like a string would). Test presence via the
            # parent has() check, not getpath alone: getpath returns null for BOTH an
            # absent path and a present-null one, and an absent path is fine (the
            # merge fills it). A non-object parent is skipped here and flagged by its
            # own (shallower) object-path instead, so each corruption is named once.
            | ($root | try getpath($p[0:-1]) catch null) as $parent
            | select(($parent | type) == "object" and ($parent | has($p[-1]))
                     and (($parent[$p[-1]]) | type) != "object")
            | "the \($p | join(".")) path is present but not a JSON object (\(($parent[$p[-1]]) | type))" ]
        | join("; ") )
    end')"; then
  warn "existing $SETTINGS could not be validated for provisioning (the settings-shape check failed); left it unchanged and provisioned nothing."
  exit 2
fi
if [ -n "$BAD_SHAPE" ]; then
  warn "existing $SETTINGS is malformed for provisioning ($BAD_SHAPE); left it unchanged and provisioned nothing (fix or remove it, then re-run /prflow:init)."
  exit 2
fi

# MIGRATION — drop any SUPERSEDED registration before merging, so a repo provisioned
# under a previously-declared identifier is not left with two live registrations of the
# same plugin. Only the two PRFlow-owned containers are touched, and only for keys in
# the derived superseded set: a user's unrelated marketplace/plugin entry is never
# removed. Both containers are object-or-absent by the type-guard above; the `type`
# tests keep this correct if that guard is ever relaxed. `$EXISTING_ORIG` keeps the
# pre-migration value so the "nothing changed" comparison and the delta labels below
# still describe the real EXISTING->written delta (a pure removal must count as a
# change). No-op while no alias is declared.
EXISTING_ORIG="$EXISTING"
if ! EXISTING="$(printf '%s' "$EXISTING" | "$DEVFLOW_JQ" --argjson sup "$SUPERSEDED" '
  (if (.extraKnownMarketplaces | type) == "object"
     then .extraKnownMarketplaces |= with_entries(.key as $k | select(($sup.markets | index($k)) == null))
     else . end)
  | (if (.enabledPlugins | type) == "object"
       then .enabledPlugins |= with_entries(.key as $k | select(($sup.specs | index($k)) == null))
       else . end)')"; then
  warn "could not remove the superseded PRFlow registrations from $SETTINGS (migration probe failed); left it unchanged and provisioned nothing."
  exit 2
fi

# The merge cannot fail post-guard ($existing is a validated object whose every
# PRFlow object-path is object-or-absent, $defaults is a fixed valid object, so
# `*` always succeeds), but guard it anyway so an unanticipated jq failure
# (OOM, a broken build) fails CLOSED with a breadcrumb rather than a raw error.
if ! MERGED="$("$DEVFLOW_JQ" -n --argjson defaults "$DEFAULTS" --argjson existing "$EXISTING" '$defaults * $existing')"; then
  warn "could not compute the provisioned settings for $SETTINGS (merge failed); left it unchanged."
  exit 2
fi

# The auto-update line, printed on every exit-0 run. Only a JSON boolean counts: the string
# "false" and null are reported as values, not as off. A failure here never changes the exit status.
if [ -z "$MK" ] || ! AU_STATE="$("$DEVFLOW_JQ" -nr --argjson m "$MERGED" --argjson u "$USER_ENTRY" \
     --arg uread "$USER_READ" --arg mk "$MK" '
  def ent: .extraKnownMarketplaces | if type == "object" then .[$mk] else null end;
  def au: if type == "object" and has("autoUpdate") then {v: .autoUpdate} else null end;
  def is($b): .v == $b;
  def desc($scope):
    if . == null then "no \($scope) entry was found"
    elif type != "object" then "the \($scope) entry is not a JSON object, so it has no autoUpdate key"
    elif (au) == null then "the \($scope) entry has no autoUpdate key"
    else "the \($scope) entry has autoUpdate \(au.v | tojson)" end;
  ($m | ent) as $pe
  | ($pe | au) as $p
  | (if $uread == "yes" then ($u | au) else null end) as $uv
  | ($p | is(false)) as $pf | ($p | is(true)) as $pt
  | ($uv | is(false)) as $uf | ($uv | is(true)) as $ut
  | if $uread == "yes" and ($pf or $uf) and (($pt or $ut) | not) then
      "off - the \([if $pf then "project" else empty end, if $uf then "user" else empty end] | join(" and ")) settings \(if $pf and $uf then "entries set" else "entry sets" end) autoUpdate to false."
    elif ($pt and $uf) or ($pf and $ut) then
      "not confirmed - the project entry has autoUpdate \($p.v | tojson) and the user entry has autoUpdate \($uv.v | tojson); the project entry value may override the user entry value."
    else
      "not confirmed - \($pe | desc("project")); \(if $uread == "yes" then ($u | desc("user")) else "the user settings file could not be read or classified" end)."
    end' 2>/dev/null)" || [ -z "$AU_STATE" ]; then
  [ -z "$MK" ] || warn "could not evaluate the auto-update state (the jq step failed); reporting it not confirmed."
  AU_STATE="not confirmed - the settings entries could not be evaluated."
fi
AU_LINE="auto-update: ${AU_STATE//$'\r'/} To check or turn it on: in Claude Code run /plugin, open the Marketplaces tab and select the PRFlow marketplace${MK:+ ($MK)}. DISABLE_UPDATES, DISABLE_AUTOUPDATER or CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC turns plugin auto-update off and hides that toggle unless FORCE_AUTOUPDATE_PLUGINS=1 is set; this script does not read those variables."

# Only write on a real change (idempotent — no mtime churn on a re-run). Compare
# canonical (sorted) forms so formatting differences never read as a change.
if [ "$(printf '%s' "$EXISTING_ORIG" | "$DEVFLOW_JQ" -S .)" = "$(printf '%s' "$MERGED" | "$DEVFLOW_JQ" -S .)" ]; then
  log ".claude/settings.json already has the PRFlow keys; nothing changed."
  log "$AU_LINE"
  exit 0
fi

mkdir -p "$SETTINGS_DIR" || {
  warn "could not create $SETTINGS_DIR; left $SETTINGS unchanged."
  exit 2
}
TMP="$(mktemp "$SETTINGS_DIR/.settings.json.XXXXXX")" || {
  warn "could not create a temp file in $SETTINGS_DIR; left $SETTINGS unchanged."
  exit 2
}
trap 'rm -f "$TMP"' EXIT
# Guard the write so a failure (read-only FS, ENOSPC, an immutable/owned file)
# leaves a devflow-settings: breadcrumb + exit 2 rather than a raw shell/mv error
# that escapes the documented 0/2 contract. $SETTINGS is untouched until the mv
# (an atomic same-dir rename), so a failed write leaves the original intact.
# Any raw CR in jq's JSON is a native Windows jq.exe's line ending; the file stays LF-only.
if ! { printf '%s\n' "${MERGED//$'\r'/}" > "$TMP" && mv "$TMP" "$SETTINGS"; }; then
  warn "could not write $SETTINGS (check permissions and free space); left it unchanged."
  exit 2
fi
trap - EXIT

# Friendly labels for the PRFlow marker keys the merge actually landed, derived
# from the EXISTING->MERGED delta (a leaf differs) so the breadcrumb can never
# claim a key the merge did not write. The top-level containers are guaranteed
# object-or-absent by the type-guard above, so these two-level getpath probes
# never index a non-object. We reach here only past the "nothing changed"
# early-exit, so at least one leaf differs.
# Capture the delta with `if !` so a failure of this jq fails CLOSED: it runs via
# command substitution (not the old `done < <(jq …)` process substitution, whose
# exit status `set -e` cannot observe), so a jq hiccup here degrades to the generic
# success message with a warning rather than silently. The write already succeeded
# (atomic mv above), so a delta-probe failure cannot corrupt provisioning.
# The probed marker keys are the DERIVED canonical ones plus every superseded id the
# migration may have removed, so the breadcrumb names a removal as accurately as an
# addition.
added_raw=""
if ! added_raw="$("$DEVFLOW_JQ" -nr --argjson e "$EXISTING_ORIG" --argjson m "$MERGED" \
  --argjson id "$IDENTITY_JSON" --argjson sup "$SUPERSEDED" '
  ( [ ["extraKnownMarketplaces", $id.marketplace_canonical],
      ["enabledPlugins", $id.canonical_plugin_spec] ]
    + [ $sup.markets[] | ["extraKnownMarketplaces", .] ]
    + [ $sup.specs[]   | ["enabledPlugins", .] ] )
  | map(. as $p | select(($e | getpath($p)) != ($m | getpath($p))) | ($p[0] + "[" + $p[1] + "]"))
  | .[]')"; then
  warn "provisioned $SETTINGS but could not summarize which keys changed (delta probe failed)."
  added_raw=""
fi
added=()
while IFS= read -r label; do
  [ -n "$label" ] && added+=("$label")
done <<< "$added_raw"

if [ "${#added[@]}" -gt 0 ]; then
  joined="$(printf '%s, ' "${added[@]}")"; joined="${joined%, }"
  log "provisioned $SETTINGS (added: $joined). Review the change before committing."
else
  log "provisioned $SETTINGS. Review the change before committing."
fi
log "$AU_LINE"
