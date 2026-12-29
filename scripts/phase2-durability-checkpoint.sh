#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Daniel Radman
# SPDX-License-Identifier: MIT
#
# Phase 2 mid-run durability checkpoint (issue #1139).
#
# Historically an implement run held every change it made in an uncommitted
# working tree until Phase 2 §2.5 — Phase 2's only commit and push — so a run that
# terminated before §2.5 lost all of it. This helper is the executable durability
# step the Phase 2 prose now invokes at each sub-step boundary (and §2.5 itself) so
# work already produced survives on the run's own remote branch — the branch the
# §1.4 resume path already reads.
#
# Contract (leading-token invocation; the message is $1, the rest are explicit
# pathspecs):
#
#   phase2-durability-checkpoint.sh <commit-message> <path> [<path> ...]
#
# Behavior:
#   - Staging is EXPLICITLY SCOPED. The helper stages ONLY the named paths via
#     `git add -- <paths>`. It NEVER stages with `git add -A`, `git add .`, or
#     intent-to-add, and it REFUSES the whole CLASS of arguments that stage more
#     than the caller named (AC6 — see `_is_whole_tree_arg` for the class and its
#     deliberate exclusions): an unscoped stage would defeat §2.2's sweep guidance
#     and the fix loop's explicit-path scoping, and would carry unrelated
#     untracked files into pushed history.
#   - A failed add is tolerated only for a staged deletion (#250). A rename's
#     source is paired with a named destination unless the workflow guard excludes
#     it. A replacement at either a named deletion or a paired source stops the
#     checkpoint before commit.
#   - Deletions LEFT BEHIND are reported (issue #250). After the commit — and on both
#     exit-0 no-commit arms — each tracked deletion the checkpoint did not commit,
#     staged in the index or unstaged in the working tree, is named once on stderr as
#     `deletion left uncommitted: <path>`. The exit code is unchanged; the explicit-
#     scoping rule is unchanged (an unnamed deletion that pairs with no named rename
#     stays out of the commit and is reported, never swept in).
#   - The index is CORRECTED after a commit (issue #4328). A path-scoped commit leaves the
#     pre-hook entry in the index when a commit hook rewrites a file and stages it again.
#     Before the push, the helper resets the entries that are both in the commit and still
#     staged, so staged work outside the commit stays staged. A failed correction leaves
#     the exit code unchanged and prints one stderr line.
#   - Cloud-tier workflow-edit guard (AC4). On a run whose credential cannot push
#     `.github/workflows/` — cloud tier (GITHUB_ACTIONS=true) with DEVFLOW_APP_ID
#     empty/unset, i.e. the GITHUB_TOKEN fallback — the helper DETECTS any named
#     path under the repo's own `.github/workflows/` and does NOT stage it (nor
#     commit it), emitting a breadcrumb per excluded path. It matches the repo's
#     own workflows dir only, never a vendored `.prflow/vendor/.../.github/...`
#     path. Only the detect-and-do-not-stage half lives here; the guard's
#     coupled-file enumeration and 2.2.5 scope-adjustment routing stay Phase 2
#     prose. DISCLOSED LIMIT: the match is on the RELATIVE `.github/workflows/`
#     spelling after every leading `./` is stripped, so an absolute path, a
#     `../`-reaching form, and the bare directory `.github/workflows` (no trailing
#     slash) are not matched — the same spelling-only limit `_is_whole_tree_arg`
#     discloses for AC6. This half is defense-in-depth behind the Phase 2 prose's
#     revert, which remains the primary control. A workflow commit that slips this
#     spelling guard is not self-limiting: because the helper never amends or rebases,
#     the rejected commit stays in local history and this checkpoint plus every later
#     checkpoint push fails loudly until an operator repairs that branch history.
#   - No empty commit (AC3/AC8). When nothing is staged after filtering — a
#     boundary reached with no new work, or every named path excluded by the
#     guard — the helper makes NO commit and pushes nothing. It exits 0 ONLY after
#     `_tip_is_on_remote`, which states that check's limits, confirms the branch tip; a
#     tip it cannot confirm reports not-durable (exit 3) instead.
#   - Push destination (issue #3563). A named branch with no `branch.<name>.merge` in
#     git's config is pushed to origin's branch of the same name with `-u`, so a push
#     that lands also records the upstream when git can write its config. Its landing ref is
#     `refs/remotes/origin/<name>`, and a no-op boundary asks instead whether any
#     remote-tracking branch of origin contains HEAD. Every other state takes a bare
#     `git push`, with `@{u}` as the landing ref of both checks.
#   - Landing verification (AC7). After pushing, the helper treats the push as
#     landed ONLY when HEAD equals the landing ref. A rejected
#     non-fast-forward leaves the two unequal and is reported as a failure to land
#     (exit 3). Push output such as `Everything up-to-date` is not itself decisive.
#   - History is never rewritten: no amend, no rebase, no force-push (AC5). Proof
#     content stays out of history by ORDERING — the Phase 2 prose invokes this
#     helper only after §2.1.5 proof edits are reverted, and explicit scoping
#     means an unnamed proof file is never staged regardless.
#   - In-place mutation-check guard (issue #1219). The fix loop's and Phase 2's
#     in-place mutation check first saves the file it breaks to
#     `.prflow/tmp/in-place/<repo-relative path>` under the work-tree root and deletes
#     that copy once the file's object ID matches again, so a copy that remains marks
#     an unsettled check. An unsettled check blocks every checkpoint, whatever paths it
#     names: before staging anything, the helper walks that directory (through a
#     symlinked `.prflow/tmp`, whether the copy is ignored or staged), names each
#     file or symlink on stderr, and refuses (exit 2) while any remains; the remedy
#     is to settle the leftover checks.
#     A failed or empty repository-root lookup, a `.prflow` or `.prflow/tmp` parent it
#     cannot search or resolve, a copy directory it cannot read or search, or a copy
#     path that is not a directory fails closed (exit 4).
#
# Exit codes:
#   0  committed+pushed+landed, OR a clean no-op whose branch tip passes the check above
#   2  usage error (missing message, no pathspec, or a forbidden non-path token —
#      the refused class is `_is_whole_tree_arg`'s, which is broader than the
#      stage-all spellings alone: option-shaped tokens and git magic pathspecs too),
#      or any file or symlink remains under `.prflow/tmp/in-place/`, whatever the
#      checkpoint names
#   3  the work up to this boundary is not confirmed on the remote — a push that did
#      not land, or a no-op boundary whose branch tip fails the check above
#   4  a named staged submodule update conflicts with its checkout, a named deletion
#      or paired source has a replacement, a git operation failed (including
#      the staged-name and rename reads, which require HEAD), or the in-place guard could not
#      resolve the repository root, search or resolve a `.prflow`/`.prflow/tmp` parent,
#      or read the copy directory, or found a copy path that is not a directory

set -u

_bc() { printf 'phase2-durability-checkpoint: %s\n' "$1" >&2; }

if [ "$#" -lt 1 ] || [ -z "${1:-}" ]; then
  _bc "usage: phase2-durability-checkpoint.sh <commit-message> <path> [<path> ...]"
  exit 2
fi
MESSAGE="$1"
shift

# A checkpoint with a message but ZERO pathspecs is a usage error, never a clean
# no-op: the documented contract makes at least one path mandatory, and the caller
# prose acts only on a NON-ZERO exit. An argument list that expands empty — an
# unmatched glob, an empty variable expansion — would otherwise report success with
# nothing committed, which is exactly the silent mid-run work loss #1139 exists to
# prevent. The exit-0 no-op stays reserved for the genuine named-but-unchanged case
# (and for a named path the workflow-edit guard excluded).
if [ "$#" -eq 0 ]; then
  _bc "no pathspec given — at least one explicit path is required: phase2-durability-checkpoint.sh <commit-message> <path> [<path> ...]"
  exit 2
fi

# Does this argument stage MORE than the caller named (AC6)? Returns 0 to refuse it,
# 1 when it is a concrete path. A class test, deliberately not a denylist of tokens,
# because a denylist leaves the same defect one spelling away. Three shapes qualify:
#   - option-shaped — `git add`'s `-A`/`-u`/`-N`/`--all`/`--update`/`--intent-to-add`
#     all begin with `-`;
#   - a git magic pathspec — `:/` (repo root), `:(glob)…`, `:(top)…` all begin with `:`;
#   - a whole-tree spelling — an argument built ONLY out of the path-navigation
#     characters `.` and `/` and/or the match-everything wildcard `*`. `git add` is
#     recursive over a directory, so `.`, `./`, `.//`, `./.` and `././` each stage a
#     whole tree (as does `..` from a subdirectory); and a plain — non-`:(glob)` —
#     pathspec wildcard matches across `/`, so `*`, `**`, `./*` and `**/*` do too. The
#     empty string lands in this arm as well: it names nothing, and git rejects it as
#     a pathspec.
# Deliberately NOT in the class, each because it names what the caller asked for or
# because a spelling test cannot decide it:
#   - a caller-named directory (`scripts/`, trailing slash included) — recursive by
#     design, and explicitly scoped to what the caller named;
#   - a partial glob (`scripts/*`, `[a-z]*`) — it matches a subset, not the tree;
#   - a path reaching the repo root the long way round (an absolute `/abs/repo`, or
#     `../<repo>`), which needs resolution against `git rev-parse --show-toplevel`
#     rather than inspection of the spelling.
# Accepted false refusal: a pathological real filename made only of those characters
# (a file literally named `...` or `*`) is refused. No such path is nameable by the
# Phase 2 prose that invokes this helper.
_is_whole_tree_arg() {  # <arg>
  case "$1" in
    -* | :*) return 0 ;;
  esac
  case "$1" in
    *[!./*]*) return 1 ;;   # holds at least one ordinary path character
    *) return 0 ;;          # empty, or nothing but `.`, `/` and `*`
  esac
}

KEEP=()
GUARD_ACTIVE=no
if [ "${GITHUB_ACTIONS:-}" = "true" ] && [ -z "${DEVFLOW_APP_ID:-}" ]; then
  GUARD_ACTIVE=yes
fi

# Returns 0 when the guard is active AND the path normalizes to a repo-own `.github/workflows/`
# path (every leading `./` stripped — a single `${arg#./}` would leave `././…` prefixed and slip
# the guard). A pure predicate reused by the named-arg filter and the rename-source pairing (#250).
_guard_excludes() {  # <path>
  [ "$GUARD_ACTIVE" = yes ] || return 1
  local norm="$1"
  while [ "$norm" != "${norm#./}" ]; do norm="${norm#./}"; done
  case "$norm" in
    .github/workflows/*) return 0 ;;
    *) return 1 ;;
  esac
}

# The workflow-edit guard's NOT-staging breadcrumb, emitted verbatim at both guard
# sites (the named-argument filter and the rename-source pairing) — the module greps
# this literal, so keep the two sites byte-identical by sourcing them from here.
_guard_skip_msg() {  # <path>
  _bc "workflow-edit guard: NOT staging '$1' (cloud tier, DEVFLOW_APP_ID empty — the GITHUB_TOKEN fallback cannot push .github/workflows/). Defer it via the Phase 2.2.5 scope-adjustment."
}

# Report each tracked deletion this checkpoint did not commit — staged or unstaged — one stderr
# line per path (issue #250); exit code is the caller's, this only prints. `--no-renames` forces
# every deletion to list as D so one that git would otherwise pair into a rename R is still reported.
_report_residue() {
  local p
  while IFS= read -r p; do
    [ -n "$p" ] && _bc "deletion left uncommitted: $p"
  done < <(git diff-index --cached --no-renames --name-only --diff-filter=D HEAD --)
  while IFS= read -r p; do
    [ -n "$p" ] && _bc "deletion left uncommitted: $p"
  done < <(git diff-files --no-renames --name-only --diff-filter=D)
}

# Print git's NUL-separated path list (any warning to stderr) or, when git fails, a NUL and then one
# `/git <command>[: <first line of its error>]` record: no path git lists starts with `/`, so a
# failed list is not read as an empty one, and the NUL ends any partial name git wrote. Readers
# skip the empty record that NUL leaves after complete output. Never re-run git for the error: a
# second run can succeed or fail differently.
_git_list() {  # <command> <option>...
  local err
  { err="$(git "$@" 2>&1 >&3 3>&-)"; } 3>&1 && { [ -z "$err" ] || printf '%s\n' "$err" >&2; return 0; }
  err="${err%%$'\n'*}"
  printf '\0/git %s%s\0' "$1" "${err:+: $err}"
}

# Make the index match HEAD for the new commit's own paths (issue #4328; contract in the header).
# Reset only the paths still staged, never the commit's whole list: a pathspec matches recursively,
# so a committed deletion of `d` would also unstage an uncommitted `d/x`.
_correct_index() {
  local p s err="" names="" label="paths left staged"
  local staged=() committed=() stale=()
  while IFS= read -r -d '' p; do
    case "$p" in '') ;; /*) err="${p#/}" ;; *) staged+=("$p") ;; esac
  done < <(_git_list diff-index --cached -z --name-only --no-renames HEAD)
  [ -n "$err" ] || [ "${#staged[@]}" -gt 0 ] || return 0
  while IFS= read -r -d '' p; do
    case "$p" in '') ;; /*) err="${p#/}" ;; *) committed+=("$p") ;; esac
  done < <(_git_list diff-tree -r -z --name-only --no-renames --no-commit-id --root HEAD)
  if [ -n "$err" ]; then
    label="paths that may be left staged"
    stale=(${staged[@]+"${staged[@]}"} ${committed[@]+"${committed[@]}"})
  else
    for p in ${committed[@]+"${committed[@]}"}; do
      for s in "${staged[@]}"; do
        if [ "$p" = "$s" ]; then stale+=("$p"); break; fi
      done
    done
    [ "${#stale[@]}" -gt 0 ] || return 0
    err="$(printf ':(top,literal)%s\0' "${stale[@]}" | git --no-literal-pathspecs reset -q --pathspec-from-file=- --pathspec-file-nul 2>&1)" && return 0
  fi
  for p in ${stale[@]+"${stale[@]}"}; do
    names="${names:+$names, }${p//$'\n'/?}"
  done
  _bc "index correction failed (${err%%$'\n'*}); $label: ${names:-unknown}"
}

for arg in "$@"; do
  # Explicit paths only (AC6): every argument must name a concrete path, or it would
  # stage more than the caller named and defeat §2.2's sweep-scoping and the fix
  # loop's explicit-path scoping. This is a CLASS test, not a denylist of tokens —
  # `_is_whole_tree_arg` states the class and what it deliberately leaves out.
  if _is_whole_tree_arg "$arg"; then
    _bc "refusing non-path staging argument '$arg' — staging must be explicitly scoped to concrete file paths (AC6)."
    exit 2
  fi
  # Cloud-tier workflow-edit guard: on a run whose GITHUB_TOKEN fallback cannot push
  # .github/workflows/, do not stage a repo-own workflow path. A vendored
  # .prflow/vendor/… path is not the repo's own and is not guarded.
  if _guard_excludes "$arg"; then
    _guard_skip_msg "$arg"
    continue
  fi
  KEEP+=("$arg")
done

if ! git rev-parse --git-dir >/dev/null 2>&1; then
  _bc "not inside a git repository — cannot checkpoint"
  exit 4
fi

# In-place mutation-check guard (issue #1219; contract in the header). A bash-builtin walk,
# not a git listing: a git listing misses a copy under a symlinked `.prflow/tmp`. It resets
# failglob and noglob (which would skip it), dotglob (double counts) and GLOBIGNORE (hides
# entries), and never follows a symlink inside the copy directory, so it cannot loop. `-x`
# is tested on named paths, never on "$1": the executable-helper-mode lint refuses an `-x`
# operand it cannot resolve.
_ip_fail() {  # <reason>
  _bc "in-place mutation-check guard: $1; no commit made"
  exit 4
}
ip_top="$(git rev-parse --show-toplevel)" && [ -n "$ip_top" ] || _ip_fail "could not resolve the repository root"
ip_dir="$ip_top/.prflow/tmp/in-place"
ip_copies=0
unset GLOBIGNORE
shopt -u failglob dotglob
set +f
for ip_parent in "$ip_top/.prflow" "$ip_top/.prflow/tmp"; do
  if [ -L "$ip_parent" ] && ! [ -e "$ip_parent" ]; then
    _ip_fail "cannot resolve ${ip_parent#"$ip_top"/}"
  elif [ -d "$ip_parent" ] && ! [ -x "$ip_parent" ]; then
    _ip_fail "cannot search ${ip_parent#"$ip_top"/}"
  fi
done
_ip_walk() {  # <readable directory>
  local e
  for e in "$1"/* "$1"/.[!.]* "$1"/..?*; do
    if [ -L "$e" ] || { [ -e "$e" ] && ! [ -d "$e" ]; }; then
      _bc "in-place mutation-check guard: copy ${e#"$ip_top"/} remains — compare the file's ID with its recorded original ID; delete only the copy on a match, otherwise stop without changing either file and report both IDs (or the unavailable ID)"
      ip_copies=$((ip_copies + 1))
    elif [ -d "$e" ]; then
      [ -r "$e" ] && [ -x "$e" ] || _ip_fail "cannot read ${e#"$ip_top"/}"
      _ip_walk "$e"
    fi
  done
}
if [ -d "$ip_dir" ]; then
  [ -r "$ip_dir" ] && [ -x "$ip_dir" ] || _ip_fail "cannot read .prflow/tmp/in-place"
  _ip_walk "$ip_dir"
elif [ -e "$ip_dir" ] || [ -L "$ip_dir" ]; then
  _ip_fail ".prflow/tmp/in-place is not a directory"
fi
if [ "$ip_copies" -ne 0 ]; then
  _bc "in-place mutation-check guard: refusing this checkpoint while $ip_copies mutation-check copy(ies) remain; nothing staged, no commit made"
  exit 2
fi

# Decide from config, never from whether `@{u}` resolves: a recorded upstream whose tracking
# ref was pruned does not resolve, yet the bare push handles it. Never read the name with
# `git symbolic-ref --short`: it prints `heads/<name>` when a tag shares the name, and the
# push would create that branch. Only exit 1 means no upstream is recorded: any other failure
# is an unread config, which keeps the bare push.
BRANCH="$(git branch --show-current)"
git config --get "branch.$BRANCH.merge" >/dev/null
if [ "$?" -eq 1 ] && [ -n "$BRANCH" ]; then
  PUSH=(git push -u origin "HEAD:refs/heads/$BRANCH")
  LANDED_REF="refs/remotes/origin/$BRANCH"
else
  PUSH=(git push)
  LANDED_REF='@{u}'
fi

# A no-op boundary still owes the caller the durability claim its exit 0 makes. The
# caller acts only on a NON-ZERO exit, so an exit 0 has to mean "the work up to this
# boundary is on the remote" — not merely "I made no commit just now". Without this the
# guarantee holds only by INDUCTION over correct prior calls: a branch tip that never
# landed (a prior checkpoint's push silently failed, or the run never pushed) would be
# reported durable by every subsequent no-op boundary. Returns 0 when the tip is on the
# remote, 3 when it is not — the same not-landed code the post-push verification uses,
# so the caller's "act on a non-zero exit" rule needs no new arm.
#
# TWO DISCLOSED LIMITS on the strength of that exit-0 claim. It is a claim about LOCAL
# refs (a recorded upstream can itself be a local branch), not a live remote read:
#   1. Those refs are stale by construction — nothing here fetches. If the remote branch is
#      deleted or rewound after a successful push, this reports the tip durable when it
#      is not. Closing that would cost a `git fetch`/`git ls-remote` at every boundary.
#   2. A path excluded by the workflow-edit guard above is deliberately NOT committed,
#      so exit 0 means "everything STAGEABLE up to this boundary is on the remote" — a
#      guard-excluded path's own content is withheld by design and is not covered.
# So read exit 0 as a claim over the stageable set against those local refs, not
# as an unconditional durability proof over every named path.
_tip_is_on_remote() {  # <no-op description, for the breadcrumb>
  local local_head upstream
  if [ "$LANDED_REF" != '@{u}' ]; then
    [ -n "$(git for-each-ref --count=1 --contains HEAD refs/remotes/origin)" ] && return 0
    _bc "$1, but no remote-tracking branch of origin was found to contain HEAD — earlier work is not confirmed on the remote; treating as NOT durable."
    return 3
  fi
  local_head="$(git rev-parse HEAD 2>/dev/null)"
  upstream="$(git rev-parse --verify --quiet '@{u}' 2>/dev/null)"
  if [ -z "$upstream" ]; then
    _bc "$1, but @{u} does not resolve — cannot confirm the work so far is on the remote; treating as NOT durable."
    return 3
  fi
  if [ "$local_head" != "$upstream" ]; then
    _bc "$1, but the branch tip is NOT on the remote: HEAD ($local_head) != @{u} ($upstream) — earlier work is not durable."
    return 3
  fi
  return 0
}

if [ "${#KEEP[@]}" -eq 0 ]; then
  _report_residue
  _tip_is_on_remote "nothing to checkpoint (no stageable paths after the workflow-edit guard); no commit made" || exit 3
  _bc "nothing to checkpoint (no stageable paths after the workflow-edit guard); no commit made"
  exit 0
fi

# Check all paths once if any directory or pattern can select a submodule.
# Do this before add can overwrite a staged pointer.
# Porcelain v2 marks a changed checkout with SC. Ignore file-only dirt.
for p in "${KEEP[@]}"; do
  [[ -d "$p" || "$p" == *[\\\*\?\[]* ]] || continue
  while IFS= read -r -d '' row; do
    case "$row" in
      /*) _bc "submodule check failed (${row#/}); no commit made"; exit 4 ;;
      '1 '[!.]?' SC'*)
        _bc "staged submodule differs from checkout; align the two before committing: ${row#* * * * * * * * }"
        exit 4 ;;
    esac
  done < <(_git_list status --porcelain=v2 -z -uno --no-renames --ignore-submodules=dirty -- "${KEEP[@]}")
  break
done

# Explicitly-scoped staging (never `git add -A`/`.`). When the batch fails, retry per path add-first,
# then accept an already-staged DELETION only (deletion-specific via --diff-filter=D, so stale
# non-deletion staged content can't ride in while the checkpoint reports success); else exit 4 (#250).
if ! git add -- "${KEEP[@]}" 2>/dev/null; then
  for p in "${KEEP[@]}"; do
    add_err="$(git add -- "$p" 2>&1)" && continue
    if ! deleted="$(git diff-index --cached --no-renames --name-only --diff-filter=D HEAD -- "$p")"; then
      _bc "staged-deletion read failed for path: $p; no commit made"
      exit 4
    fi
    [ -n "$deleted" ] && continue
    _bc "git add failed for path: $p: $add_err"
    _bc "git add failed for the named paths; no commit made"
    exit 4
  done
fi

# Pair rename sources (issue #250): git stages a rename as source-deletion + dest-addition, so a
# commit naming only the destination drops the source deletion. Pair each source as a root-relative
# literal: a bare source fails from a subdirectory, and its `[`, `*` or `?` would match other staged
# files. Use plumbing for root-relative names and `-z` to prevent quoting (#4328).
# Override per-submodule ignore settings for the staged-name read.
# NAMED_DESTS uses a bash-3.2 read loop, not `mapfile`.
PAIRED=()
DELETED=()
NAMED_DESTS=()
while IFS= read -r -d '' _nd; do
  case "$_nd" in
    '') ;;
    /*) _bc "staged-name read failed (${_nd#/}); no commit made"; exit 4 ;;
    *) NAMED_DESTS+=("$_nd") ;;
  esac
done < <(_git_list diff-index --cached --name-only -z --ignore-submodules=none HEAD -- "${KEEP[@]}")

# No empty commit (AC3/AC8): NAMED_DESTS holds the staged names under KEEP, so its emptiness is
# the no-op signal. A deletion left behind is still reported (issue #250).
if [ "${#NAMED_DESTS[@]}" -eq 0 ]; then
  _report_residue
  _tip_is_on_remote "no staged changes at this boundary; no commit made (no empty commit)" || exit 3
  _bc "no staged changes at this boundary; no commit made (no empty commit)"
  exit 0
fi

while IFS= read -r -d '' rstatus; do
  [ -n "$rstatus" ] || continue
  IFS= read -r -d '' rsrc; rdst=""
  case "$rstatus" in R*) IFS= read -r -d '' rdst ;; esac
  for _r in "$rstatus" "$rsrc" "$rdst"; do
    case "$_r" in /*) _bc "rename read failed (${_r#/}); no commit made"; exit 4 ;; esac
  done
  case "$rstatus" in R*|D) ;; *) continue ;; esac
  paired=no
  for d in ${NAMED_DESTS[@]+"${NAMED_DESTS[@]}"}; do
    # Use actual deletions whether add failed or skipped an ignored file.
    if [ "$d" = "$rsrc" ]; then DELETED+=(":(top,literal)$rsrc"); fi
    if [ "$d" = "$rdst" ]; then paired=yes; break; fi
  done
  [ "$paired" = yes ] || continue
  if _guard_excludes "$rsrc"; then
    _guard_skip_msg "$rsrc"
    continue
  fi
  PAIRED+=(":(top,literal)$rsrc")
done < <(_git_list diff-index --cached -M --name-status -z HEAD --)

# A path-scoped commit re-reads even ignored replacements. Enable pathspec
# magic for our root-relative literals only, leaving caller arguments alone.
if [ "${#DELETED[@]}" -gt 0 ] || [ "${#PAIRED[@]}" -gt 0 ]; then
  while IFS= read -r -d '' p; do
    case "$p" in
      '') continue ;;
      /*) _bc "deletion check failed (${p#/}); no commit made" ;;
      *) _bc "replacement at staged deletion $p. Move the local file aside before retrying. No commit made." ;;
    esac
    exit 4
  done < <(GIT_LITERAL_PATHSPECS=0 _git_list ls-files --others -z -- ${DELETED[@]+"${DELETED[@]}"} ${PAIRED[@]+"${PAIRED[@]}"})
fi

# Commit only the named paths and any paired rename source (path-scoped), so unrelated pre-staged
# content stays out instead of riding in on a whole-index commit (AC6). PAIRED is expanded through
# the `${arr[@]+…}` guard so an empty array does not abort under `set -u` on bash < 4.4.
if ! git commit -q -m "$MESSAGE" -- "${KEEP[@]}" ${PAIRED[@]+"${PAIRED[@]}"}; then
  _bc "git commit failed"
  exit 4
fi

_correct_index

# Report any deletion this commit left behind (issue #250) — a `git rm`/plain-`rm`
# deletion the caller did not name, or a guard-excluded rename source.
_report_residue

# Push, then verify the push actually landed: comparing HEAD with LANDED_REF is the
# authoritative landing decision. Print the push output only when either fails: it carries
# whatever a repository's pre-push hook prints.
PUSH_OUT="$("${PUSH[@]}" 2>&1)"
PUSH_RC=$?

LOCAL_HEAD="$(git rev-parse HEAD 2>/dev/null)"
LANDED="$(git rev-parse --verify --quiet "$LANDED_REF" 2>/dev/null)"
if [ "$PUSH_RC" -ne 0 ] || [ "$LOCAL_HEAD" != "$LANDED" ]; then
  _bc "git push exited $PUSH_RC: ${PUSH_OUT}"
fi
if [ -z "$LANDED" ]; then
  _bc "$LANDED_REF does not resolve; cannot confirm the checkpoint landed — treating as NOT landed."
  exit 3
fi
if [ "$LOCAL_HEAD" != "$LANDED" ]; then
  _bc "checkpoint did NOT land: HEAD ($LOCAL_HEAD) != $LANDED_REF ($LANDED)."
  exit 3
fi

_bc "checkpoint landed: $LOCAL_HEAD pushed to $LANDED_REF"
exit 0
