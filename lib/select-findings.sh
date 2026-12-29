#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Daniel Radman
# SPDX-License-Identifier: MIT
# select-findings.sh — the owner of WHICH Stage B findings become filings for one
# pattern ON THE FINDINGS-ARRAY PATH (issue #893). The scope matters: the legacy
# `{title, body}` coexistence path never reaches this helper — the orchestrator
# files that shape under the bare category key and derives its own cap verdict — so
# this is not the sole cap decision in the run, only the sole one for a findings
# array. Sourced into the retrospective orchestrator's shell; it
# ranks tight clusters ahead of grab-bags (descending evidence-PR count), truncates to
# the top three, checks each kept finding's `existing_issue` on GitHub, resolves and
# legality-checks its filing key, and asks the SHIPPED `devflow_filing_cap_verdict`
# (lib/filing-decisions.sh) for every cap decision rather than re-implementing one.
#
# Defines: devflow_projection_eligible_findings, devflow_select_findings
#
# Contract (mirrors lib/filing-decisions.sh's sourceable, fail-closed-but-loud shape):
#   - This file is SOURCED, so it sets NO shell options — a `set -euo pipefail` here
#     would leak into the orchestrator, aborting the whole run on a later benign
#     non-zero. Every function validates its own operands and RETURNS a value.
#   - devflow_select_findings calls `exit` on NO path: an `exit` in a sourced helper
#     terminates the orchestrator's shell mid-loop, after issues were already filed,
#     leaving no report and no blocker line. It only ever `return`s.
#   - On stdout it prints a JSON array of the findings to file, each shaped
#     {key, subslug, title, body, evidence_prs, rationale, category, existing_issue?},
#     in the order they should be filed (descending evidence-PR count); a finding
#     keeps its existing_issue only when GitHub reports it as an open issue of the
#     run's repository, and carries the category of the one lifecycle record holding
#     it as a `filed` entry; without such a record it takes --category.
#     Report/breadcrumb lines go to stderr. The `empty` (a Stage B
#     result whose `findings` array has zero elements) and `malformed` (neither a
#     `findings` array nor a legacy `{title, body}` pair) report kinds are NOT
#     emitted by this helper — this function is never reached on either shape, since
#     the caller (Step 8c) branches on the overall result shape before calling in;
#     those two report lines are Step 8c's own.
#   - Prints NOTHING on stdout and RETURNS non-zero when a fault stops the selection,
#     for example when lib/filing-decisions.sh cannot be sourced (a missing cap owner
#     withholds rather than files uncapped) or when the overrides file is
#     absent/unreadable/unmigrated (an unreadable record set is not "no existing
#     record" — treating it as such would open a duplicate issue per run).

devflow_jq() { "$DEVFLOW_JQ" "$@"; }

# jq binary: resolved once via the sourced sibling resolver (issue #247);
# best-effort — a copied/vendored deployment without lib/ falls back to bare
# `jq` with a breadcrumb rather than aborting under set -e.
# shellcheck source=resolve-jq.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/resolve-jq.sh" \
  || { echo "prflow: resolve-jq.sh could not be sourced beside ${BASH_SOURCE[0]} — using bare 'jq' (set DEVFLOW_JQ to override)" >&2; : "${DEVFLOW_JQ:=jq}"; }

_SF_HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Filter a Stage B findings array through the shared projection predicate. Invalid
# findings are omitted individually; the optional second path receives structured
# drop records for the orchestrator's durable run report.
devflow_projection_eligible_findings() {
    local findings_file="${1:-}" dropped_file="${2:-}" _out="[]" _dropped="[]" _f _subslug
    if [ -z "$findings_file" ] || [ ! -r "$findings_file" ] || \
       ! devflow_jq -e 'type == "array"' "$findings_file" >/dev/null 2>&1; then
        echo "::error::select-findings: projection input is absent, unreadable, or not an array — withholding every finding" >&2
        return 1
    fi
    if [ ! -r "$_SF_HERE/projection-gate.jq" ]; then
        echo "::error::select-findings: projection-gate.jq is unavailable — withholding every finding" >&2
        return 1
    fi
    while IFS= read -r _f; do
        if devflow_jq -e -f "$_SF_HERE/projection-gate.jq" <<<"$_f" >/dev/null 2>&1; then
            _out="$(devflow_jq -c --argjson f "$_f" '. + [$f]' <<<"$_out")"
        else
            _subslug="$(devflow_jq -r '.subslug // "(missing)"' <<<"$_f" 2>/dev/null || echo '(unreadable)')"
            echo "select-findings: finding '${_subslug}' omitted because its projection disposition is unusable (requires represented plus zero unmatched Desired Behavior statements)" >&2
            _dropped="$(devflow_jq -c --arg subslug "$_subslug" '. + [{subslug:$subslug,reason:"projection-unusable"}]' <<<"$_dropped")"
        fi
    done < <(devflow_jq -c '.[]' "$findings_file")
    [ -z "$dropped_file" ] || printf '%s' "$_dropped" > "$dropped_file" || return 1
    printf '%s\n' "$_out"
}

# Source the shipped cap owner. A missing owner must WITHHOLD (return non-zero),
# never file uncapped — so a failed source is a hard fail of the whole selection,
# not a degrade.
if ! . "$_SF_HERE/filing-decisions.sh" 2>/dev/null; then
    echo "::error::select-findings: could not source lib/filing-decisions.sh beside ${BASH_SOURCE[0]} — the cap owner is unavailable, so every finding is withheld this pattern (nothing filed uncapped)" >&2
    # Define a stub that always withholds, so a caller that sourced us despite the
    # failed cap-owner source still fails closed rather than calling an undefined
    # function.
    devflow_select_findings() {
        echo "::error::select-findings: refusing to select — lib/filing-decisions.sh was not sourced; every finding withheld" >&2
        return 1
    }
    return 0 2>/dev/null || true
fi

# _sf_issue_state <number> <repo> — print `open` when <number> is an open issue of
# <repo>, else why it is not one; when neither can be established, print the cause and
# return 1. Reads DEVFLOW_GH, which repo-identity.sh sets.
_sf_issue_state() {
    local _view _s
    if _view="$("$DEVFLOW_GH" issue view "$1" --repo "$2" --json url,state 2>&1)"; then
        # `gh issue view` also answers for a pull request or an issue of another
        # repository, so the URL is checked first. The answer is one line; gh can
        # add stderr lines on success (GH_DEBUG does), so the others are skipped.
        _s="$(devflow_jq -Rnr --arg n "$1" --arg repo "$2" '
            first(inputs | fromjson? | objects | select(.url and .state))
            | if (.url | ascii_downcase | endswith("/\($repo | ascii_downcase)/issues/\($n)") | not)
              then "not an issue of \($repo)"
              else (.state | ascii_downcase) end' <<<"$_view" 2>/dev/null)" && [ -n "$_s" ] \
          || { printf '%s' "GitHub's answer could not be read: ${_view//$'\n'/ }"; return 1; }
        printf '%s' "$_s"; return 0
    fi
    case "$_view" in
        *"Could not resolve to an "[Ii]"ssue"*"with the number of"*) printf '%s' "no such issue in $2" ;;
        '') printf 'gh failed without output'; return 1 ;;
        *) printf '%s' "${_view//$'\n'/ }"; return 1 ;;
    esac
}

# _sf_drop <finding> <reason> — name a dropped finding on stderr and in the caller's
# _dropped rows, which reach the run report. Runs only inside devflow_select_findings.
_sf_drop() {
    echo "select-findings: dropped finding '$1' (category '${category}') — $2" >&2
    _dropped="$(devflow_jq -c --arg s "$1" --arg r "dropped because $2" '. + [{subslug:$s,reason:$r}]' <<<"$_dropped")"
}

# devflow_select_findings
#   --category <cat>            attribution category (slug grammar) for these findings
#   --findings-file <path>      JSON file: the Stage B result's `findings` array
#   --overrides <path>          overrides.json (lifecycle records + cap comparands)
#   --status <status>           the pattern's lifecycle status (regressed bypass)
#   --filed-this-run <n>        findings posted so far this run (across all patterns)
#   --max-per-run <n>           .prflow_retrospective.max_issues_per_run
#   --max-per-cat <n>           .prflow_retrospective.max_open_per_category
#   --max-open <n>              .prflow_retrospective.max_open_issues
#   --withheld-file <path>      optional: JSON array of {tag, cap}, one per cap withhold
#   --dropped-file <path>       optional: JSON array for the run report: one
#                               {category, total, kept, dropped} object when the
#                               top-three truncation dropped findings, and one
#                               {subslug, reason} per finding otherwise dropped, or
#                               withheld on a failed existing_issue lookup
#
# Emits the to-file findings array on stdout; report lines on stderr. Returns 0 on a
# clean selection (including an empty result), non-zero when a fault stops it.
devflow_select_findings() {
    local category="" findings_file="" overrides="" status="" \
          filed_this_run="" max_per_run="" max_per_cat="" max_open="" withheld_file="" \
          dropped_file=""
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --category)       category="$2";       shift 2 ;;
            --findings-file)  findings_file="$2";  shift 2 ;;
            --overrides)      overrides="$2";      shift 2 ;;
            --status)         status="$2";         shift 2 ;;
            --filed-this-run) filed_this_run="$2"; shift 2 ;;
            --max-per-run)    max_per_run="$2";    shift 2 ;;
            --max-per-cat)    max_per_cat="$2";    shift 2 ;;
            --max-open)       max_open="$2";       shift 2 ;;
            # Optional: a path this call writes a JSON array of {tag, cap} objects to,
            # one per finding a cap withheld — so the orchestrator can surface them in
            # the run report's "withheld by a filing cap" section (issue #788's
            # disclosure guarantee), not only in this helper's stderr breadcrumbs.
            --withheld-file)  withheld_file="$2";  shift 2 ;;
            # Its rows are otherwise stderr-only, which never reaches the run report.
            --dropped-file)   dropped_file="$2";   shift 2 ;;
            *) echo "::error::select-findings: unknown argument '$1'" >&2; return 2 ;;
        esac
    done

    # ── Validate operands (withhold everything on any unusable one) ──────────────
    if [ -z "$category" ] || [ -z "$findings_file" ] || [ -z "$overrides" ]; then
        echo "::error::select-findings: missing required argument (--category='${category}' --findings-file='${findings_file}' --overrides='${overrides}') — withholding every finding for this pattern" >&2
        return 2
    fi
    # `filed_this_run` feeds `$(( filed_this_run + _filed_here ))` below; an empty or
    # unset value is silently coerced to 0 by bash arithmetic (unlike a non-numeric
    # string, which errors) — laundering an unestablished per-run count into a valid-
    # looking 0 before devflow_filing_cap_verdict ever sees it, resetting the per-run
    # cap comparand rather than reporting it unestablished. Validate it here, the same
    # way the other numeric cap operands are validated.
    case "$filed_this_run" in
        ''|*[!0-9]*)
            echo "::error::select-findings: --filed-this-run is not a non-negative integer (got '${filed_this_run}') — withholding every finding for this pattern rather than filing past the per-run cap on a laundered zero" >&2
            return 2 ;;
    esac
    if [ ! -r "$findings_file" ]; then
        echo "::error::select-findings: findings file '${findings_file}' is unreadable — withholding every finding for this pattern" >&2
        return 2
    fi

    # ── Overrides gate: absent/unreadable/unmigrated → withhold, coin no key ─────
    # `// 1` mirrors the migrator's own read so an absent version reads as v1 (a refused
    # version).
    if [ ! -f "$overrides" ] || [ ! -r "$overrides" ] || [ ! -s "$overrides" ]; then
        echo "::error::select-findings: overrides file '${overrides}' is absent, unreadable, or empty — withholding every finding for this pattern (an unreadable record set is not 'no existing record')" >&2
        return 1
    fi
    local _ov_schema
    _ov_schema="$(devflow_jq -r '.schema_version // 1' "$overrides" 2>/dev/null)" || _ov_schema=""
    if [ "$_ov_schema" != "4" ]; then
        echo "::error::select-findings: overrides file '${overrides}' reports schema_version '${_ov_schema:-unreadable}', not 4 (the version the lifecycle writer refuses to stamp) — withholding every finding for this pattern" >&2
        return 1
    fi

    # ── Rank by DESCENDING evidence-PR count, then truncate to the top three ─────
    # This is the single ordering in force: Stage B's dominant-first order is
    # advisory; the truncation and the caps consume THIS order. A malformed findings
    # value (non-array) yields an empty ranked list here — the caller decides the
    # malformed-vs-empty distinction before calling us (it passes an array).
    local _ranked _n_total _n_kept
    _ranked="$(devflow_jq -c '
        (. // []) | (arrays // [])
        | [ .[] | (objects // empty) ]
        | sort_by( -( (.evidence_prs | arrays // []) | length ) )' "$findings_file" 2>/dev/null)" \
      || { echo "::error::select-findings: could not read the findings array from '${findings_file}' (jq exited non-zero) — withholding every finding for this pattern" >&2; return 1; }
    _n_total="$(devflow_jq 'length' <<<"$_ranked" 2>/dev/null)" || _n_total=0
    local _dropped="[]"
    if [ "${_n_total:-0}" -gt 3 ]; then
        echo "select-findings: pattern category '${category}' returned ${_n_total} findings — keeping the top 3 by evidence-PR count and dropping $(( _n_total - 3 ))" >&2
        # Publish the drop to the structured channel too — stderr alone never reaches
        # the run report (the orchestrator captures stdout).
        _dropped="$(devflow_jq -nc --arg cat "$category" \
            --argjson total "$_n_total" --argjson dropped "$(( _n_total - 3 ))" \
            '[{category:$cat, total:$total, kept:3, dropped:$dropped}]')"
        _ranked="$(devflow_jq -c '.[0:3]' <<<"$_ranked")"
    fi
    _n_kept="$(devflow_jq 'length' <<<"$_ranked" 2>/dev/null)" || _n_kept=0

    # ── Per-category comparand (issue #891): summed across every record whose stored
    # `category` equals this category, so the cap bounds a whole category rather than
    # degenerating into a per-sub-pattern cap once each finding holds its own record.
    local _base_per_cat _base_open
    _base_per_cat="$(devflow_open_filed_for_category "$overrides" "$category")"
    _base_open="$(devflow_open_filed_total "$overrides")"
    # Both helpers fail CLOSED by printing NOTHING (never `0`) on a malformed record
    # set. An empty comparand in the `$(( ... ))` arithmetic below would silently
    # coerce to 0 — laundering an unknown count into an empty backlog and filing past
    # the caps. Unknown is not zero (CLAUDE.md): withhold every finding instead.
    case "$_base_per_cat" in ''|*[!0-9]*)
        echo "::error::select-findings: the per-category open-filed comparand for '${category}' is unestablished (got '${_base_per_cat}') — withholding every finding for this pattern rather than filing past the cap on a laundered zero" >&2
        return 1 ;;
    esac
    case "$_base_open" in ''|*[!0-9]*)
        echo "::error::select-findings: the open-filed total comparand is unestablished (got '${_base_open}') — withholding every finding for this pattern rather than filing past the cap on a laundered zero" >&2
        return 1 ;;
    esac

    # ── Walk the ranked findings, resolving/composing/legality-checking each key and
    # asking the cap owner per finding. `_filed_here` is the running count of findings
    # THIS call has accepted, so the per-run / per-category / open-total
    # comparands grow as findings are accepted.
    local _out="[]" _withheld="[]" _filed_here=0 i=0 _sf_repo=""
    # shellcheck source=repo-identity.sh
    if [ "$_n_kept" -gt 0 ] && ! { . "$_SF_HERE/repo-identity.sh" 2>/dev/null && _sf_repo="$(devflow_resolve_repo)"; }; then
        echo "::error::select-findings: the run's repository could not be resolved — withholding every finding for this pattern rather than filing a possible duplicate" >&2
        return 1
    fi
    while [ "$i" -lt "$_n_kept" ]; do
        local _f _subslug _title _body _rationale _evidence
        _f="$(devflow_jq -c ".[$i]" <<<"$_ranked")"
        _subslug="$(devflow_jq -r '.subslug // "" | if type=="string" then . else "" end' <<<"$_f" 2>/dev/null)" || _subslug=""

        # Drop a finding whose subslug is absent/empty — a legacy title/body result
        # (absent subslug) is handled by the CALLER, which passes it as a bare
        # category filing; a findings-array element with no subslug is a real drop.
        if [ -z "$_subslug" ]; then
            _sf_drop "(title: $(devflow_jq -r '.title // "(none)"' <<<"$_f" 2>/dev/null))" "it has an absent or empty subslug"
            i=$(( i + 1 )); continue
        fi

        # An absent or empty title/body was previously defaulted to "" and filed
        # anyway: an empty title surfaces only as a misattributed "meta-issue.sh
        # failed" blocker downstream, and an empty body files a real GitHub issue
        # with no content — silently, since only subslug was validated. Drop it here
        # instead, with its own breadcrumb naming which field was missing.
        _title="$(devflow_jq -r '.title // "" | if type=="string" then . else "" end' <<<"$_f" 2>/dev/null)" || _title=""
        _body="$(devflow_jq -r '.body // "" | if type=="string" then . else "" end' <<<"$_f" 2>/dev/null)" || _body=""
        if [ -z "$_title" ] || [ -z "$_body" ]; then
            _sf_drop "$_subslug" "it has an absent or empty title and/or body (title empty: $([ -z "$_title" ] && echo yes || echo no), body empty: $([ -z "$_body" ] && echo yes || echo no))"
            i=$(( i + 1 )); continue
        fi

        # existing_issue: an open issue of this run's repository is kept, under the one
        # lifecycle record holding it as a `filed` entry with that record's category
        # (meta-issue.sh rewrites the record's category to the --category it receives),
        # else under the composed key, with --category. A value known not to be one is
        # ignored, named on stderr; a failed issue lookup withholds the finding.
        local _key="" _fcat="$category" _ei _rec="" _ei_n="" _ei_state=""
        _ei="$(devflow_jq -c 'if has("existing_issue") then .existing_issue else empty end' <<<"$_f" 2>/dev/null)" || {
            echo "::error::select-findings: could not read existing_issue of finding '${_subslug}' — withholding every finding for this pattern rather than filing a possible duplicate" >&2
            return 1
        }
        if [ -n "$_ei" ]; then
            _ei_n="$(devflow_jq -r 'if type == "number" and . > 0 and . == floor then floor else "" end' <<<"$_ei" 2>/dev/null)" || _ei_n=""
            case "$_ei_n" in
                ''|*[!0-9]*) _ei_state="not a positive JSON integer" ;;
                *)
                    _ei_state="$(_sf_issue_state "$_ei_n" "$_sf_repo")" || {
                        echo "::warning::select-findings: withheld finding '${_subslug}' (category '${category}') — could not look up existing_issue ${_ei}: ${_ei_state}" >&2
                        _dropped="$(devflow_jq -c --arg s "$_subslug" --arg r "withheld because the issue it names, #${_ei_n}, could not be looked up: ${_ei_state}" '. + [{subslug:$s,reason:$r}]' <<<"$_dropped")"
                        i=$(( i + 1 )); continue
                    } ;;
            esac
            if [ "$_ei_state" != "open" ]; then
                echo "select-findings: ignored existing_issue ${_ei} of finding '${_subslug}' (category '${category}') — ${_ei_state}; filing under its composed key" >&2
                _ei_n=""
            elif ! _rec="$(devflow_jq -c --argjson n "$_ei_n" --arg repo "$_sf_repo" '
                    [ (.patterns // {}) | to_entries[]
                      | select(any((.value.meta_issues // [])[]; .number == $n and .repo == $repo and .state == "filed"))
                      | {key, category: .value.category} ]
                    | if length == 1 then .[0] else empty end' "$overrides" 2>/dev/null)"; then
                echo "::error::select-findings: the lifecycle-record lookup for existing_issue ${_ei} failed — withholding every finding for this pattern rather than filing a possible duplicate" >&2
                return 1
            elif [ -n "$_rec" ]; then
                _key="$(devflow_jq -r '.key | strings' <<<"$_rec")" \
                  && _fcat="$(devflow_jq -r '.category | strings' <<<"$_rec")" || {
                    echo "::error::select-findings: could not read the lifecycle record existing_issue ${_ei} resolved to — withholding every finding for this pattern rather than filing a possible duplicate" >&2
                    return 1
                }
            fi
        fi

        if [ -z "$_rec" ]; then
            # Precheck the composer so a missing helper is not misread below as a
            # rejected subslug, which would silently drop every finding.
            if [ ! -x "$_SF_HERE/compose-filing-key.sh" ]; then
                echo "::error::select-findings: '$_SF_HERE/compose-filing-key.sh' is missing or not executable — the filing-key composer is unavailable; withholding every finding for this pattern rather than attributing the drop to a rejected input" >&2
                return 1
            fi
            if ! _key="$("$_SF_HERE/compose-filing-key.sh" "$category" "$_subslug" 2>/dev/null)"; then
                _sf_drop "$_subslug" "compose-filing-key.sh rejected subslug '${_subslug}' (illegal or empties after canonicalization)"
                i=$(( i + 1 )); continue
            fi
        fi

        # Legality: meta-issue.sh refuses a key outside its grammar and a category
        # outside the slug grammar, so a finding carrying either is dropped here,
        # loudly, rather than turned into a failed filing.
        case "$_key" in
            ''|*[!A-Za-z0-9_-]*)
                _sf_drop "$_subslug" "filing key '${_key}' falls outside the [A-Za-z0-9_-]+ grammar"
                i=$(( i + 1 )); continue ;;
        esac
        case "$_fcat" in
            ''|*[!a-z0-9-]*)
                _sf_drop "$_subslug" "category '${_fcat}' for key '${_key}' falls outside the [a-z0-9-]+ grammar"
                i=$(( i + 1 )); continue ;;
        esac

        # Drop a finding only when its used_prs (the pull requests the open issue it names
        # already uses) and the findings accepted for the same issue together hold every
        # pull request it cites; one with no readable citation is kept. A finding's
        # issue is the one it names, else the open one meta-issue.sh takes from its key's
        # record, else whatever its key reaches.
        local _why
        _why="$(devflow_jq -r --arg key "$_key" --arg ei "$_ei_n" --argjson f "$_f" \
              --arg repo "$_sf_repo" --slurpfile ov "$overrides" '
              def target: .existing_issue // ([ ($ov[0].patterns[.key].meta_issues // [])[]
                  | select(.repo == $repo and .state == "filed") | .number | numbers
                  | select(. > 0 and . == floor) ] | max) // .key;
              ({key: $key, existing_issue: ($ei | tonumber? // null)} | target) as $t
              | [ .[] | select(target == $t) ] as $same
              | ($f.evidence_prs | arrays // []) as $prs
              | (if $ei == "" then [] else ($f.used_prs | arrays // []) end) as $used
              | if ($prs | length) > 0
                  and ($prs - [ ($used, ($same[].evidence_prs | arrays)) | .[] | numbers, strings ]) == []
                then ($t | if type == "number" then "issue #\(.) or " else "" end)
                  + "findings already accepted for the same issue cite every pull request it cites"
                else empty end' <<<"$_out")" || {
            echo "::error::select-findings: the repeat check of finding '${_subslug}' failed — withholding every finding for this pattern rather than filing a possible duplicate" >&2
            return 1
        }
        if [ -n "$_why" ]; then
            _sf_drop "$_subslug" "$_why"
            i=$(( i + 1 )); continue
        fi

        # Cap decision — from the SHIPPED owner, no cap arm of our own. The comparands
        # grow with _filed_here (findings this call already accepted).
        local _per_cat_now _open_now _verdict
        _per_cat_now=$(( _base_per_cat + _filed_here ))
        _open_now=$(( _base_open + _filed_here ))
        _verdict="$(devflow_filing_cap_verdict "$status" "$(( filed_this_run + _filed_here ))" "$max_per_run" "$_per_cat_now" "$max_per_cat" "$_open_now" "$max_open")"
        if [ "$_verdict" != "file" ]; then
            echo "select-findings: withheld finding '${_key}' (category '${category}') by cap '${_verdict}'" >&2
            # Record the withhold so the orchestrator can name it in the report's
            # "withheld by a filing cap" section — the same {tag, cap} shape the
            # legacy path appends (issue #788 disclosure guarantee).
            _withheld="$(devflow_jq -c --arg tag "$_key" --arg cap "$_verdict" '. + [{tag:$tag,cap:$cap}]' <<<"$_withheld")"
            i=$(( i + 1 )); continue
        fi

        # Accepted — append the enriched finding, carrying the resolved key, category
        # and issue number.
        _out="$(devflow_jq -c --arg key "$_key" --arg cat "$_fcat" --arg sub "$_subslug" --arg ei "$_ei_n" --argjson f "$_f" '
            . + [ { key: $key, subslug: $sub, category: $cat,
                    title: ($f.title // ""), body: ($f.body // ""),
                    evidence_prs: ($f.evidence_prs // []), rationale: ($f.rationale // "") }
                  + (if $ei == "" then {} else {existing_issue: ($ei | tonumber | floor)} end) ]' <<<"$_out")"
        _filed_here=$(( _filed_here + 1 ))
        i=$(( i + 1 ))
    done

    # Publish the cap-withheld findings for the report, when asked (best-effort: a
    # write failure never changes the filing decision already on stdout).
    if [ -n "$withheld_file" ]; then
        printf '%s' "$_withheld" > "$withheld_file" 2>/dev/null \
          || echo "::warning::select-findings: could not write the withheld-findings file '${withheld_file}' — cap-withheld findings for '${category}' will be absent from the report's withheld section (they are still named on stderr)" >&2
    fi

    if [ -n "$dropped_file" ]; then
        printf '%s' "$_dropped" > "$dropped_file" 2>/dev/null \
          || echo "::warning::select-findings: could not write the dropped-findings file '${dropped_file}' — its rows for '${category}' will be absent from the report (stderr still carries them)" >&2
    fi

    printf '%s\n' "$_out"
    return 0
}
