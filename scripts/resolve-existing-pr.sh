#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Daniel Radman
# SPDX-License-Identifier: MIT
# resolve-existing-pr.sh — resolve whether `/devflow:implement` Phase 3.1 should ADOPT an
# already-open PR for the current head branch, CREATE a new one, or refuse to decide
# (issue #782, hardening the #755 guard).
#
# Why a helper rather than inline shell in the skill body: this is branch-selecting shell,
# the class CLAUDE.md requires real coverage for — "inline shell that selects a branch is
# extracted into a scripts/*.sh helper so the suite can drive each branch and its arm-order,
# because a grep-pin on a message literal is not coverage of the selection that chooses it."
# scripts/describe-denial-count.sh is the reference extraction. The #755 fix loop found two
# defects in the inline form across two iterations (an inlined branch read that degraded to
# an unfiltered repo-wide query, and a nondeterministic `.[0]` on a multi-PR head); both are
# exactly what a driven arm matrix catches mechanically.
#
# Usage: resolve-existing-pr.sh --issue <number> [--branch <name>] [--base <ref>]
#   --issue   the issue this run implements; used for the closes-issue validation.
#   --branch  the head branch. Omitted → read here via `git branch --show-current`. An
#             explicitly-passed EMPTY value is honored verbatim and routes to REFUSED —
#             it is not treated as omitted (the same "an explicit empty value is not a
#             request for the default" discipline config-get.sh's own arg gate carries).
#   --base    the run's base branch. Omitted → re-derived via config-get.sh (.base_branch,
#             falling back to `main`), the same read Phase 3.1's create arm performs. The
#             helper derives it internally because a `$BASE` resolved in one skill fence does
#             not survive into a later separate command on the cloud runner.
#
# CONTRACT — exactly one token line on stdout, with a matching exit code:
#
#   ADOPT <n> OK                  exit 0   an open PR was resolved AND both checks passed
#   ADOPT <n> WARN:<checks>       exit 0   resolved, but <checks> (a comma-separated subset
#                                          of `closes-issue`,`base-ref`, in that order)
#                                          did not hold — adoption still proceeds, this is a
#                                          visibility obligation, not a stop
#   CREATE                        exit 2   the query ran cleanly and found no open PR
#   REFUSED                       exit 3   the answer could not be established
#
# The 0 / 2 / 3 split mirrors the repo's established shape: `workpad.py id` uses 0 = found,
# 2 = scanned cleanly but absent, and `preflight.py` uses 3 = the measurement could not be
# established. Collapsing REFUSED onto CREATE is the fail-open this helper exists to prevent
# — creating on an unresolved query risks a second PR duplicating a prior attempt's, and
# adopting is impossible — so an unresolvable outcome is never reported as a clean "none".
#
# Open mode (Phase 3.1's PR-opening boundary):
#   resolve-existing-pr.sh --open [--force-create] --issue <n> [--branch <name>] [--base <ref>]
#                          --title-file <file> --body-file <file>
#   --open          resolve as above, then adopt the open PR or create a draft one.
#   --force-create  skip the resolution and create (a fresh run's one retry after `refused`);
#                   without --open it prints the bare REFUSED line at exit 3.
#   --title-file / --body-file  the PR title and the caller's body. The create arm appends the
#                   run link and the provenance line, each omitted when its renderer fails.
# Before building a record, --open prints the bare REFUSED line at exit 3 on the same refusals
# as the bare mode: a bad or missing operand, a non-numeric --issue, an empty branch, an
# unresolved gh. Otherwise it prints exactly one record line, values in `printf %q` form:
#   pr-open outcome=created|adopted number=<n> url=<url> workpad_link=<out> workpad_link_rc=<rc>
#           apply_labels=<out> apply_labels_rc=<rc> workpad_bind=<out> workpad_bind_rc=<rc>
#           assignment=<out> assignment_rc=<rc> checks=<OK|WARN:...>        exit 0
#     assignment and assignment_rc are n/a when adopted; checks is n/a when created.
#   pr-open outcome=refused cause=<cause>                                    exit 3
#     title-or-body-file-unreadable, unresolved-adopt-or-create-rc-<rc>,
#     adopted-pr-url-unresolved-rc-<rc>
#   pr-open outcome=push-failed cause=<git push output, else git-push-failed>        exit 1
#   pr-open outcome=create-failed cause=<gh pr create output, else gh-pr-create-failed,
#     or gh-pr-create-returned-no-parseable-url:<output>>                   exit 1
# The create arm pushes to origin's refs/heads/<branch> without setting an upstream. With a
# branch.<branch>.merge recorded it passes no head, as gh infers one. Without one, when
# origin's tracking ref is at HEAD it names origin as the gh call's push remote through git's
# environment config (GIT_CONFIG_COUNT, git 2.31+), so gh qualifies a fork's head itself;
# otherwise, or with a non-numeric GIT_CONFIG_COUNT, it passes the branch as an owner-less
# --head, which names it in gh's base repository.
#
# THE HELPER HAS NO SILENT PATH (mirroring apply-labels.sh): every bare token line, and every
# cause within the shared REFUSED outcome, leaves its own stderr breadcrumb, and every pr-open
# record names its outcome and any cause. That is what lets the caller read "no output at all"
# as a harness refusal rather than as an answer.
set -uo pipefail

_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# gh binary: resolved once via the single-source execution-verified resolver; an explicit
# DEVFLOW_GH still wins with no probe, so the test suite's stubbing contract is preserved.
# shellcheck source=../lib/resolve-gh.sh
. "$_DIR/../lib/resolve-gh.sh" \
  || echo "prflow: resolve-existing-pr.sh could not source ../lib/resolve-gh.sh (a partial deployment carrying scripts/ without lib/?)" >&2
# Outcome check, not just sourceability — the same treatment the jq source below gets, and for
# the same reason: a missing sibling leaves `devflow_resolve_gh` undefined, `DEVFLOW_GH` empty,
# and the query then fails with a breadcrumb blaming GitHub for a broken install. Name the real
# cause here instead of misdirecting the reader downstream.
# The resolver is the ONLY producer of this value when the caller supplied none: the #245
# peer-completeness pin forbids any helper retaining a bare `DEVFLOW_GH:=gh` default, because
# a hardcoded fallback is exactly the un-probed bare `gh` the execution-verified resolver
# exists to replace (a present-but-unrunnable Windows/WSL shim). So the degraded arm does NOT
# substitute one — it breadcrumbs the broken install and REFUSES, which is also the honest
# answer: with no resolver there is no established gh, and an unestablished tool is not a
# reason to guess ("unknown is not zero"). An explicit DEVFLOW_GH still wins ahead of this.
if [ -z "${DEVFLOW_GH:-}" ]; then
    if type devflow_resolve_gh >/dev/null 2>&1; then
        DEVFLOW_GH="$(devflow_resolve_gh)"
    else
        echo "prflow: resolve-existing-pr.sh: devflow_resolve_gh is not defined after sourcing ../lib/resolve-gh.sh (a partial deployment carrying scripts/ without lib/); gh could not be resolved, so whether an open PR exists cannot be established" >&2
        printf '%s\n' REFUSED
        exit 3
    fi
fi
if [ -z "${DEVFLOW_GH:-}" ]; then
    echo "prflow: resolve-existing-pr.sh: gh resolution produced an empty value; whether an open PR exists cannot be established (set DEVFLOW_GH to override)" >&2
    printf '%s\n' REFUSED
    exit 3
fi
# jq likewise, through the .sh-helper-tier resolver — NOT scripts/run-jq.sh, whose whole
# reason for existing is agent-composed jq inside SKILL.md bodies, where no resolved
# DEVFLOW_JQ survives between an agent's separate Bash calls. Inside one .sh process the
# sourced resolver is the established idiom (parse-engine-error.sh, fetch-pr-context.sh, …)
# and costs no extra bash spawn.
# shellcheck source=../lib/resolve-jq.sh
. "$_DIR/../lib/resolve-jq.sh" \
  || { echo "prflow: resolve-existing-pr.sh could not source ../lib/resolve-jq.sh — using bare 'jq' (set DEVFLOW_JQ to override)" >&2; : "${DEVFLOW_JQ:=jq}"; }
# Outcome check, not just sourceability: a sibling that sources clean yet never assigns must
# still leave a usable jq, never a bare `set -u` abort that breaks the one-token contract.
if [ -z "${DEVFLOW_JQ:-}" ]; then
  echo "prflow: resolve-existing-pr.sh: resolve-jq.sh sourced but did not assign DEVFLOW_JQ — using bare 'jq' (set DEVFLOW_JQ to override)" >&2
  DEVFLOW_JQ=jq
fi

ISSUE=""; BRANCH=""; BASE=""; BRANCH_SET=""
OPEN=""; FORCE_CREATE=""; TITLE_FILE=""; BODY_FILE=""
# EVERY value-taking flag checks that its operand is PRESENT before `shift 2`. This is not
# defensive tidiness: with one positional left, bash's `shift 2` FAILS and shifts NOTHING, and
# because this helper deliberately runs without `set -e` the loop then re-matches the same flag
# forever — an unbounded hang that prints no token, leaves no breadcrumb, and never exits. That
# is strictly worse than any wrong answer: the caller's contract routes "no output at all" to
# REFUSED only for a process that TERMINATES, so a hang burns the whole job budget instead.
# The shape is reachable from the §3.1 fence, and the guard covers BOTH spellings of an empty
# issue number, which fail differently: an UNQUOTED `--issue $ISSUE_NUMBER` drops the word
# entirely when the value is empty, leaving a bare trailing `--issue` — the hang; a QUOTED
# `--issue "$ISSUE_NUMBER"` instead passes an empty-but-present operand, which the numeric
# guard below refuses. Fail closed to REFUSED either way, like every other unusable-operand
# path here.
while [ "$#" -gt 0 ]; do
    case "$1" in
        --issue|--branch|--base|--title-file|--body-file)
            if [ "$#" -lt 2 ]; then
                echo "prflow: resolve-existing-pr.sh: '$1' requires a value but none was given; refusing rather than looping on an unconsumable argument" >&2
                printf '%s\n' REFUSED
                exit 3
            fi
            case "$1" in
                --issue)  ISSUE="$2" ;;
                --branch) BRANCH="$2"; BRANCH_SET=1 ;;
                --base)   BASE="$2" ;;
                --title-file) TITLE_FILE="$2" ;;
                --body-file) BODY_FILE="$2" ;;
            esac
            shift 2 ;;
        --open) OPEN=1; shift ;;
        --force-create) FORCE_CREATE=1; shift ;;
        *)
            echo "prflow: resolve-existing-pr.sh: unrecognized argument '$1'; refusing to guess" >&2
            printf '%s\n' REFUSED
            exit 3 ;;
    esac
done

# The issue number gates the closes-issue validation, so an absent or non-numeric one leaves
# that check unestablished. CLAUDE.md's "unknown is not zero": report REFUSED rather than
# adopting with a validation silently downgraded to "passed".
case "$ISSUE" in
    ''|*[!0-9]*)
        echo "prflow: resolve-existing-pr.sh: --issue must be a number (got '$ISSUE'); the closes-issue validation cannot be established" >&2
        printf '%s\n' REFUSED
        exit 3 ;;
esac
# Strip leading zeros. The closes-issue check compares this against the API's `.number`
# rendered with `tostring`, so `007` would compare as "007" against "7" and report a
# spurious closes-issue failure on a PR whose validation in fact held — the same
# misreported-check class the absent-base sentinel below exists to eliminate. `10#` forces
# base-10 (a bare `$((007))` would read it as octal).
ISSUE=$((10#$ISSUE))

# Read the branch in its OWN statement when the caller did not supply one. An inner
# `$(git branch --show-current)` inside the query's `--head` would hide its own failure from
# the outer `||` (only gh's status reaches it), and git prints EMPTY on a detached HEAD, a
# broken worktree, or git < 2.22.
if [ -z "$BRANCH_SET" ]; then
    BRANCH="$(git branch --show-current 2>/dev/null)" || BRANCH=""
fi

# FAIL-CLOSED, and the reason this guard is not merely tidiness: `gh pr list --head ""` is not
# a narrower query, it is an UNFILTERED repo-wide open-PR listing that exits 0 — so a helper
# that let an empty branch through would adopt an arbitrary unrelated PR on some other branch.
# The query must never be reached with an empty branch name.
if [ -z "$BRANCH" ]; then
    echo "prflow: resolve-existing-pr.sh: the branch name is empty (detached HEAD, a broken worktree, or git < 2.22); NOT querying — an empty --head degrades to an unfiltered repo-wide listing" >&2
    printf '%s\n' REFUSED
    exit 3
fi

_pr_open_record() {
    _outcome="$1"; shift
    printf 'pr-open outcome=%q' "$_outcome"
    while [ "$#" -ge 2 ]; do
        printf ' %s=%q' "$1" "$2"
        shift 2
    done
    printf '\n'
}

_open_mode() {
    if [ -z "$TITLE_FILE" ] || [ -z "$BODY_FILE" ] || [ ! -r "$TITLE_FILE" ] || [ ! -r "$BODY_FILE" ]; then
        echo "prflow: resolve-existing-pr.sh --open: the PR title/body files are unset or unreadable (TITLE_FILE=${TITLE_FILE:-<unset>}, BODY_FILE=${BODY_FILE:-<unset>}); refusing to open a PR" >&2
        _pr_open_record refused cause title-or-body-file-unreadable
        exit 3
    fi

    _resolution=CREATE
    _resolve_rc=2
    if [ -z "$FORCE_CREATE" ]; then
        _resolve_cmd=("$0" --issue "$ISSUE" --branch "$BRANCH")
        [ -z "$BASE" ] || _resolve_cmd+=(--base "$BASE")
        _resolution="$("${_resolve_cmd[@]}")"
        _resolve_rc=$?
    fi

    _mode=""
    _number=""
    _url=""
    _checks=""
    case "$_resolution|$_resolve_rc" in
        ADOPT\ *\ OK\|0)
            _mode=adopted
            read -r _unused _number _checks <<<"$_resolution" ;;
        ADOPT\ *\ WARN:*\|0)
            _mode=adopted
            read -r _unused _number _checks <<<"$_resolution" ;;
        CREATE\|2)
            _mode=created ;;
        *)
            echo "prflow: resolve-existing-pr.sh --open: the adopt-or-create resolver returned an unclassifiable result (resolution='${_resolution}', rc=${_resolve_rc}); refusing to open a PR" >&2
            _pr_open_record refused cause "unresolved-adopt-or-create-rc-${_resolve_rc}"
            exit 3 ;;
    esac

    if [ "$_mode" = created ]; then
        if [ -z "$BASE" ]; then
            BASE="$("$_DIR/config-get.sh" .base_branch main)" || BASE=""
            if [ -z "$BASE" ]; then
                echo "prflow: resolve-existing-pr.sh: base_branch read failed (a malformed config, a missing python3, or config-get.sh itself absent/non-executable beside this helper); falling back to 'main' as the created PR's base" >&2
                BASE=main
            fi
        fi
        if ! _push_out="$(git push origin "HEAD:refs/heads/$BRANCH" 2>&1)"; then
            _pr_open_record push-failed cause "${_push_out:-git-push-failed}"
            exit 1
        fi
        _title="$(<"$TITLE_FILE")"
        _body="$(<"$BODY_FILE")"
        _provenance="$("$_DIR/render-pr-provenance-line.py" --command /prflow:implement 2>/dev/null)" || _provenance=""
        _run_link="$("$_DIR/compose-run-url.sh" 2>/dev/null)" || _run_link=""
        _composed="$_body"
        [ -z "$_run_link" ] || _composed="$_composed"$'\n\n'"$_run_link"
        [ -z "$_provenance" ] || _composed="$_composed"$'\n\n'"$_provenance"
        # Issue #4034: a sandbox can refuse a temp file, so the body goes on a pipe (older bash
        # backs a here-string with one), and can refuse the upstream record, so the head is
        # chosen as the header describes. The environment config is appended after any the
        # caller set (a CI safe.directory, say) and reaches only this gh call.
        _head=""
        _cfg_n=""
        if ! git config --get "branch.$BRANCH.merge" >/dev/null 2>&1; then
            _tip="$(git rev-parse --verify --quiet HEAD 2>/dev/null)" || _tip=""
            _tracked="$(git rev-parse --verify --quiet "refs/remotes/origin/$BRANCH" 2>/dev/null)" || _tracked=""
            _cfg_n="${GIT_CONFIG_COUNT:-0}"
            case "$_cfg_n" in *[!0-9]*) _cfg_n="" ;; *) _cfg_n=$((10#$_cfg_n)) ;; esac
            if [ -z "$_tip" ] || [ "$_tip" != "$_tracked" ] || [ -z "$_cfg_n" ]; then
                _cfg_n=""
                _head="$BRANCH"
                echo "prflow: resolve-existing-pr.sh --open: no upstream recorded and origin's tracking ref is not usable at HEAD (or GIT_CONFIG_COUNT is non-numeric); passing the owner-less --head $BRANCH, which names it in gh's base repository" >&2
            fi
        fi
        _create_out="$(printf '%s\n' "$_composed" | {
            if [ -n "$_cfg_n" ]; then
                export "GIT_CONFIG_KEY_$_cfg_n=branch.$BRANCH.pushRemote" "GIT_CONFIG_VALUE_$_cfg_n=origin" \
                  "GIT_CONFIG_COUNT=$((_cfg_n + 1))"
            fi
            "$DEVFLOW_GH" pr create --base "$BASE" --draft ${_head:+--head "$_head"} --title "$_title" --body-file -
        } 2>&1)"
        _create_rc=$?
        if [ "$_create_rc" -ne 0 ]; then
            _pr_open_record create-failed cause "${_create_out:-gh-pr-create-failed}"
            exit 1
        fi
        _url="$(printf '%s\n' "$_create_out" | while IFS= read -r _line; do case "$_line" in (http*/*/pull/*) printf '%s\n' "$_line"; break ;; esac; done)"
        _number="${_url##*/}"
        case "$_number" in ''|*[!0-9]*)
            _pr_open_record create-failed cause "gh-pr-create-returned-no-parseable-url:$_create_out"
            exit 1 ;;
        esac
    else
        # Capture gh's stderr (never discard it): a failed adopted-PR URL read is one of the
        # REFUSED causes the file's NO-SILENT-PATH invariant requires a breadcrumb for.
        _view_out="$("$DEVFLOW_GH" pr view "$_number" --json url --jq .url 2>&1)"; _view_rc=$?
        _url=""
        if [ "$_view_rc" -eq 0 ]; then
            # Match line by line: gh 2.105+ adds hint lines, and a whole-text glob's * spans them.
            _url="$(printf '%s\n' "$_view_out" | while IFS= read -r _line; do _line="${_line//$'\r'/}"; case "$_line" in (http*/pull/"$_number") printf '%s\n' "$_line"; break ;; esac; done)"
        fi
        if [ -z "$_url" ]; then
            echo "prflow: resolve-existing-pr.sh --open: could not resolve the adopted PR #${_number} URL (gh pr view rc=${_view_rc}): ${_view_out:-<no output>}" >&2
            _pr_open_record refused cause "adopted-pr-url-unresolved-rc-${_view_rc}"
            exit 3
        fi
    fi

    _workpad_link="$("$_DIR/workpad.py" update "$ISSUE" --pr-link "[#$_number]($_url)" 2>&1)"; _link_rc=$?
    _label="$("$_DIR/apply-labels.sh" "$_number" PRFlow 2>&1)"; _label_rc=$?
    _workpad_bind="$("$_DIR/workpad.py" update "$ISSUE" --bind-scope-decisions "$_number" 2>&1)"; _bind_rc=$?
    _assignment="n/a"
    _assignment_rc="n/a"
    if [ "$_mode" = created ]; then
        _assignment="$("$_DIR/apply-pr-triggerer.sh" "$_number" 2>&1)"; _assignment_rc=$?
    fi
    _pr_open_record "$_mode" number "$_number" url "$_url" \
        workpad_link "$_workpad_link" workpad_link_rc "$_link_rc" \
        apply_labels "$_label" apply_labels_rc "$_label_rc" \
        workpad_bind "$_workpad_bind" workpad_bind_rc "$_bind_rc" \
        assignment "$_assignment" assignment_rc "$_assignment_rc" \
        checks "${_checks:-n/a}"
    exit 0
}

if [ -n "$FORCE_CREATE" ] && [ -z "$OPEN" ]; then
    echo "prflow: resolve-existing-pr.sh: --force-create requires --open" >&2
    printf '%s\n' REFUSED
    exit 3
fi
if [ -n "$OPEN" ]; then
    _open_mode
fi

# OPEN-SCOPED and branch-explicit, deliberately NOT `gh pr view`: that command takes no
# --state filter and resolves "the pull request that belongs to the current branch" across
# OPEN/CLOSED/MERGED, so a branch whose only PR was CLOSED would yield a non-empty capture,
# the create would be skipped, and every downstream consumer (the workpad PR link, the
# PRFlow label, the description, the publish step) would run against a closed PR while the
# run has no live PR at all.
#
# gh's own stderr is CAPTURED rather than discarded, and the two REFUSED causes below are
# reported separately: "gh exited non-zero (here is why)" and "gh exited 0 but printed
# nothing" are different diagnoses, and a shared generic breadcrumb would point a reader at
# the wrong one (the misdirected-breadcrumb class). The `2>` redirect targets a file rather
# than a `2>&1` merge so the JSON capture stays uncontaminated by the diagnostic bytes.
# The mktemp-or-/dev/null sentinel and its guarded cleanup are the established sibling idiom
# (scripts/summarize-ci-checks.sh, scripts/derive-review-preconditions.sh): an unguarded
# `rm -f` on the sentinel would target /dev/null. The captured bytes are read with the `$(<f)`
# BUILTIN rather than `cat`, which lib/preflight.sh does not guarantee.
GH_ERR="$(mktemp 2>/dev/null)" || GH_ERR=/dev/null
if ! PR_JSON="$("$DEVFLOW_GH" pr list --head "$BRANCH" --state open --json number,createdAt,baseRefName,closingIssuesReferences 2>"$GH_ERR")"; then
    # THREE states, never two: gh printed a cause / gh printed nothing / the capture CHANNEL
    # was unavailable (mktemp failed, so the redirect went to /dev/null). Collapsing the third
    # onto the second would assert that gh was silent when in fact its message was discarded —
    # "unknown is not zero" applied to the diagnostics channel, on the one path whose whole job
    # is naming the cause.
    if [ "$GH_ERR" = /dev/null ]; then
        _gh_why="gh's stderr could not be captured (mktemp unavailable); see gh's own output above"
    elif [ -s "$GH_ERR" ]; then
        _gh_why="$(<"$GH_ERR")"
    else
        _gh_why="gh printed no error output"
    fi
    echo "prflow: resolve-existing-pr.sh: 'gh pr list' exited non-zero for branch '$BRANCH'; could not establish whether an open PR exists: $_gh_why" >&2
    [ "$GH_ERR" = /dev/null ] || rm -f "$GH_ERR"
    printf '%s\n' REFUSED
    exit 3
fi
[ "$GH_ERR" = /dev/null ] || rm -f "$GH_ERR"
if [ -z "$PR_JSON" ]; then
    echo "prflow: resolve-existing-pr.sh: 'gh pr list' exited 0 but printed nothing for branch '$BRANCH' (an empty listing is spelled '[]', never empty output); could not establish whether an open PR exists" >&2
    printf '%s\n' REFUSED
    exit 3
fi

# Selection is deterministic: `gh pr list` documents no stable array order, so a head carrying
# two open PRs (a reopened prior attempt, a stacked PR) would make a bare `.[0]` return
# whichever the API happened to list first. Sort by createdAt and take the newest, exactly as
# phase-1-setup.md §1.4's resume pre-check does.
#
# The filter emits ONE line — either the sentinel `NONE` or `<number> <yes|no> <baseRefName>`.
# A sentinel rather than empty output is load-bearing: an empty line would be ambiguous
# between "no open PR" (a clean CREATE) and "the filter failed" (a REFUSED), and collapsing
# those two is the same fail-open the REFUSED/CREATE split exists to prevent.
#
# FIELD ORDER AND THE ABSENT-BASE SENTINEL ARE BOTH LOAD-BEARING. `read` splits on IFS and
# COLLAPSES a run of whitespace, so an empty field does not hold its position — it vanishes and
# every field after it shifts left. With the base emitted in the middle and defaulted to the
# empty string, a PR whose `baseRefName` is null produced `11  yes`, `read` bound PR_BASE=yes
# and PR_CLOSES="", and the helper then reported BOTH checks failed and named the PR's base as
# literally 'yes' — a warning about a check that in fact held, written durably to the workpad.
# Two changes make the split shift-proof: the fixed-vocabulary `yes|no` field moves ahead of the
# free-form base (so nothing variable precedes it), and an absent base becomes the non-empty
# sentinel `-` rather than "". The sentinel never equals a real base name, so the base-ref check
# still fails — fail-safe — but the breadcrumb below can say the base was UNESTABLISHED rather
# than misreporting it as an ordinary mismatch ("unknown is not zero").
#
# jq goes through the resolved $DEVFLOW_JQ, never a bare `jq` (the #247 rule); the JSON is fed
# by here-string rather than a `printf |` pipeline, so no subshell and no extra process. jq's
# own stderr is captured for the same reason gh's is: "jq failed" and "jq produced no line" are
# different diagnoses, and a breadcrumb that cannot tell them apart misdirects the reader.
JQ_ERR="$(mktemp 2>/dev/null)" || JQ_ERR=/dev/null
PR_LINE="$("$DEVFLOW_JQ" -r --arg iss "$ISSUE" '
    sort_by(.createdAt) | last
    | if . == null then "NONE"
      else "\(.number) \(
             ((.closingIssuesReferences // []) | map(.number | tostring) | index($iss))
             | if . == null then "no" else "yes" end) \(.baseRefName // "-")"
      end' <<<"$PR_JSON" 2>"$JQ_ERR")" || PR_LINE=""

if [ -z "$PR_LINE" ]; then
    if [ "$JQ_ERR" = /dev/null ]; then
        _jq_why="jq's stderr could not be captured (mktemp unavailable); see jq's own output above"
    elif [ -s "$JQ_ERR" ]; then
        _jq_why="$(<"$JQ_ERR")"
    else
        _jq_why="jq exited 0 but produced no line"
    fi
    echo "prflow: resolve-existing-pr.sh: the open-PR listing for branch '$BRANCH' could not be parsed; could not establish whether an open PR exists: $_jq_why" >&2
    [ "$JQ_ERR" = /dev/null ] || rm -f "$JQ_ERR"
    printf '%s\n' REFUSED
    exit 3
fi
[ "$JQ_ERR" = /dev/null ] || rm -f "$JQ_ERR"
if [ "$PR_LINE" = NONE ]; then
    echo "prflow: resolve-existing-pr.sh: no open PR on branch '$BRANCH' (queried cleanly); the caller should create one" >&2
    printf '%s\n' CREATE
    exit 2
fi

# Field split via the `read` builtin — never `cut`/`awk`/`tr`. This value decides BOTH which
# PR is adopted (a selection) AND which validation warning is emitted (an emitted result),
# and CLAUDE.md's guard-class 2 forbids deriving either through a tool lib/preflight.sh does
# not guarantee: a host missing that tool would yield an empty field, and the run would adopt
# PR "" or report a clean validation it never performed.
read -r PR_NUMBER PR_CLOSES PR_BASE <<<"$PR_LINE"
case "$PR_NUMBER" in
    ''|*[!0-9]*)
        echo "prflow: resolve-existing-pr.sh: the selected PR's number is not numeric ('$PR_NUMBER' from '$PR_LINE'); refusing to adopt an unidentified PR" >&2
        printf '%s\n' REFUSED
        exit 3 ;;
esac

# Adoption validation (issue #782). The #755 guard adopted on head-branch match ALONE, so an unrelated open PR
# sharing the branch — a human's manual PR, a branch-name collision — was adopted silently,
# with no `Resolves #N` line and no comparison against the run's base. Each check that did not
# hold is named individually (the conjunctive both-failed case is the union of the two), so
# the caller's durable warning can say WHICH check failed. Adoption still proceeds: this is a
# visibility obligation, not a new stop.
#
# The base is re-derived HERE rather than at argument-parsing time, because it is read by
# nothing but this validation: on the CREATE and REFUSED paths the run would otherwise pay a
# config-get.sh (bash + python3) startup for a value it discards — and the CREATE path is the
# common fresh-run case, where --open's create arm performs the identical read itself.
# config-get.sh prints its supplied default on the SOFT paths (absent file /
# absent-or-empty key) and nothing on the HARD ones (malformed config, missing python3), so
# the empty-read fallback below covers only the latter — behaviorally identical to the
# fallback Phase 1.4 and Phase 3.1's create arm perform.
if [ -z "$BASE" ]; then
    BASE="$("$_DIR/config-get.sh" .base_branch main)" || BASE=""
    if [ -z "$BASE" ]; then
        echo "prflow: resolve-existing-pr.sh: base_branch read failed (a malformed config, a missing python3, or config-get.sh itself absent/non-executable beside this helper); falling back to 'main' for the base-ref validation" >&2
        BASE=main
    fi
fi

# Both checks are written in ONE shape, so a third check is one more identical line and no
# `a && b || c` chain (which silently takes the else-branch if the true-branch ever becomes
# conditional). The ORDER OF THE TWO LINES BELOW is the emitted order that the `WARN:<checks>`
# contract pins (`closes-issue` before `base-ref`); the `${FAILED:+$FAILED,}` form only supplies
# the separator without a leading comma — it guarantees no ordering of its own.
FAILED=""
[ "$PR_CLOSES" = yes ]   || FAILED="${FAILED:+$FAILED,}closes-issue"
[ "$PR_BASE" = "$BASE" ] || FAILED="${FAILED:+$FAILED,}base-ref"
if [ -n "$FAILED" ]; then
    # The base clause distinguishes an UNESTABLISHED base (the jq `-` sentinel: the API returned
    # no baseRefName) from an ordinary mismatch. Both fail the check — fail-safe — but only one
    # of them is a fact about the PR, and the durable note the caller writes quotes this text.
    if [ "$PR_BASE" = - ]; then
        _base_clause="its base ref could not be established (the listing carried no baseRefName; expected '$BASE')"
    else
        _base_clause="targets base '$PR_BASE' (expected '$BASE')"
    fi
    # Recite ONLY the clauses whose check failed. Naming the base in a closes-issue-only
    # warning ("targets base 'main' (expected 'main')") reads as if the base were implicated
    # too, and this text is quoted verbatim into a durable workpad note.
    _why=""
    case ",$FAILED," in *,closes-issue,*) _why="it does not list issue #$ISSUE in closingIssuesReferences" ;; esac
    case ",$FAILED," in *,base-ref,*) _why="${_why:+$_why; }$_base_clause" ;; esac
    echo "prflow: resolve-existing-pr.sh: adopting open PR #$PR_NUMBER on branch '$BRANCH', but validation failed ($FAILED): $_why" >&2
    printf '%s\n' "ADOPT $PR_NUMBER WARN:$FAILED"
    exit 0
fi
echo "prflow: resolve-existing-pr.sh: adopting open PR #$PR_NUMBER on branch '$BRANCH' (closes issue #$ISSUE, targets base '$BASE')" >&2
printf '%s\n' "ADOPT $PR_NUMBER OK"
exit 0
