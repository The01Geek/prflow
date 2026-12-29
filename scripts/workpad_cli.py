#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Daniel Radman
# SPDX-License-Identifier: MIT
"""The argparse surface of scripts/workpad.py: every subcommand, flag and help text.

workpad.py's `_build_parser` passes its own `cmd_*` handlers in at call time, so a
handler replaced on the workpad module is the one a parse dispatches to."""

import argparse

from workpad_body import (
    _CLASSIFICATION_VALUES,
    _REFLECTION_KINDS,
    _REQUIRED_ARTIFACT_CHECKPOINT_KEYS,
    _REUSABLE_REVIEW_VERDICTS,
    _REVIEW_COVERAGE_CAUSE_CLASSES,
    _REVIEW_COVERAGE_GAPS,
    _REVIEW_COVERAGE_VOCABULARY,
    _ROSTER_MEMBER_STATUSES,
    _SHADOW_ALWAYS_ON_MEMBERS,
    _SHADOW_ROSTER_MEMBERS,
)


def build_parser(*, cmd_acs, cmd_acs_gate, cmd_acs_remirror, cmd_acs_resolve, cmd_body,
                 cmd_compact, cmd_create, cmd_deferred_presence,
                 cmd_deferred_reflection_audit, cmd_export_snapshot, cmd_handoff_state,
                 cmd_id, cmd_intake_triage, cmd_new_body, cmd_now, cmd_patch,
                 cmd_prior_status, cmd_progress, cmd_reset_resume_status,
                 cmd_resume_point, cmd_reuse_check, cmd_status, cmd_update,
                 cmd_write_handoff_record):
    p = argparse.ArgumentParser(prog='workpad.py')
    sub = p.add_subparsers(dest='cmd', required=True)

    # Shared marker-override help. Passing the marker as a regular argument
    # (rather than via the DEVFLOW_WORKPAD_MARKER env var, which forced a
    # leading env-assignment onto the command) keeps the helper path as the
    # command prefix so the cloud allow-list rule `Bash(.../workpad.py:*)`
    # still matches — /prflow:review relies on this for its
    # `<!-- prflow:review-progress -->` comment.
    _marker_help = (
        'Marker comment that tags this workpad. Overrides the '
        'DEVFLOW_WORKPAD_MARKER env var and the .prflow/config.json value; '
        "defaults to '<!-- prflow:workpad -->'."
    )

    s = sub.add_parser('id', help='Print workpad comment ID for an issue (exit 2 if absent; exit 1 on API/parse error).')
    s.add_argument('issue', type=int)
    s.add_argument('--marker', default=None, help=_marker_help)
    s.set_defaults(func=cmd_id)

    s = sub.add_parser('body', help='Print a workpad body — by comment id '
                       '(positional), or by issue number with --issue (exit 2 '
                       'if absent, exit 3 on read failure).')
    # Positional is optional so `--issue` can address by issue number instead.
    # Never make --issue type=int: a malformed value would then exit 2 from argparse,
    # the code this form uses for an absent workpad (issue #2040).
    s.add_argument('comment_id', type=int, nargs='?', default=None)
    s.add_argument('--issue', default=None,
                   help='Address the workpad by ISSUE number instead of a comment '
                        'id (resolves via the same marker scan as `id`/`status`).')
    s.add_argument('--marker', default=None, help=_marker_help)
    s.set_defaults(func=cmd_body)

    s = sub.add_parser(
        'export-snapshot',
        help='Write the canonical workpad body to the fixed intake-scratch '
             'intake-workpad-<issue>.md, verify the persisted bytes, and print a '
             'compact JSON receipt (exit 2 if no workpad, 3 on read failure, 4 on '
             'destination/write refusal, 5 on --expect-comment-id mismatch, 6 on '
             'read-back failure). Replaces intake\'s model-authored snapshot copy.')
    s.add_argument('issue', type=int)
    s.add_argument('--out', required=True,
                   help='Destination path; must resolve to the issue-owned '
                        'intake-workpad-<issue>.md under .prflow/tmp/ or '
                        '.prflow/tmp/implement/<issue>/ in this checkout.')
    s.add_argument('--expect-comment-id', default=None,
                   help='When set, the resolved workpad comment id must equal this '
                        'value or the export refuses (exit 5) before any write.')
    s.add_argument('--marker', default=None, help=_marker_help)
    s.set_defaults(func=cmd_export_snapshot)

    s = sub.add_parser(
        'compact',
        help='Shrink a workpad over the 40960-byte low watermark to that watermark '
             'by moving its oldest whole progress-note and "### ℹ️ Notes" bullets — '
             'never one carrying a <!-- prflow: marker, never a partial line — '
             'byte-for-byte into ONE overflow comment written BEFORE the workpad '
             'PATCH: appended to the newest overflow comment when it keeps its '
             'header lines and stays within 65536 bytes, else — or when that '
             'append fails — posted new. When the watermark is out of reach every '
             'movable bullet moves, provided the body is then at or below the '
             'smaller of its own size and 57344, less the 512-byte accounting '
             'reserve. Prints a JSON receipt. Exit 0 (compacted, '
             'or already at the watermark: no comment, no PATCH), 1 structural '
             'refusal, 2 no workpad, 3 gh failure (the workpad is left unchanged, '
             'except that a failed workpad PATCH may have landed and names the '
             'written comment), 5 unreachable '
             '(nothing movable, over the ceiling, or comment over the cap).')
    s.add_argument('issue', type=int)
    s.add_argument('--marker', default=None, help=_marker_help)
    s.set_defaults(func=cmd_compact)

    s = sub.add_parser(
        'status',
        help='Print the workpad Status as `CLASS GLYPH WORD` (CLASS is one of '
             'complete|blocked|failed|cancelled|interim). Exit 2 if no workpad, '
             'exit 1 if present but the Status is unreadable, exit 3 on a gh read '
             'failure.',
    )
    s.add_argument('issue', type=int)
    s.add_argument('--marker', default=None, help=_marker_help)
    s.set_defaults(func=cmd_status)

    s = sub.add_parser(
        'intake-triage',
        help='Print implement intake\'s whole read-only workpad triage state as '
             'one JSON object — {comment_id, status_class, status_word, body, '
             'prior_status} — from one repo resolution and one marker scan, '
             'replacing the separate id/status/body/prior-status reads. Exit 1 '
             'present-but-unreadable (duplicated workpad, unreadable Status, '
             'duplicated prior-status marker), 2 cleanly absent (empty stdout), '
             '3 gh read failure. Read-only; never reuse its body for a write.',
    )
    s.add_argument('issue', type=int)
    s.add_argument('--marker', default=None, help=_marker_help)
    s.set_defaults(func=cmd_intake_triage)

    # AC commands use the implement marker, with no per-call --marker override.
    # Environment/config still move the implement writer and its reader together.
    s = sub.add_parser(
        'acs',
        help="Print the workpad's ## Acceptance Criteria section unfiltered "
             '(every criterion carried through, tick state and (post-merge) '
             'tags preserved; the parsed items are re-rendered, so blank lines '
             'are dropped and "* [ ]" normalizes to "- [ ]"). Exit 2 with empty '
             'stdout AND empty stderr when no workpad exists; exit 3 on a gh '
             'read failure or when scripts/section_parse.py was not deployed '
             'beside workpad.py.',
    )
    s.add_argument('issue', type=int)
    s.add_argument('--emit-source-token', action='store_true',
                   help='Prefix stdout with one token line naming the workpad '
                        "section's state (workpad | workpad-unmirrored | "
                        'issue-body), so the un-mirrored placeholder is '
                        'distinguishable from a legitimately empty section.')
    s.set_defaults(func=cmd_acs)

    s = sub.add_parser(
        'acs-gate',
        help="Read the workpad's ## Acceptance Criteria for the /prflow:implement "
             'Phase 3.4 gate WITH a defined degradation (issue #1214). Line 1 of '
             'stdout is "source: <token>"; a missing scripts/section_parse.py exits '
             '3 with empty stdout. Exit/token pairs: 0 source: '
             'workpad (clean read); 2 source: workpad-absent (clean absence, the '
             'existing benign shape); 3 source: workpad-read-failed (workpad read '
             'failed, criteria recovered from the issue body via parse-acs.py — the '
             'gate must NOT pass); 4 source: unestablished (workpad read failed AND '
             'the issue-body fallback also failed — the gate must NOT pass).',
    )
    s.add_argument('issue', type=int)
    s.set_defaults(func=cmd_acs_gate)

    s = sub.add_parser(
        'acs-resolve',
        help='Resolve the reviewer-facing acceptance criteria from the workpad '
             'and the issue body, name the source, and report normalized '
             'divergence. Used by the review engine Phase 0.4.',
    )
    # NOT type=int (issue #857): the numeric guard is applied INSIDE cmd_acs_resolve
    # so a non-numeric argument is a routed `resolver-unavailable` outcome with exit 0,
    # not an argparse exit 2. This lets the §0.4 fence be a bare single-statement call.
    s.add_argument('issue', type=str)
    s.add_argument('--pr', type=int, default=None,
                   help='The PR under review. Scope-decision records must carry '
                        'this number to count; a record left at pr=pending, or '
                        'naming another PR, covers nothing. Omit it in '
                        'current-branch mode, where there is no PR to bind to: '
                        'no record can then be confirmed as this run\'s, so a '
                        'narrowed workpad fails closed to pr-identity-mismatch '
                        'exactly as it does for an unbound record.')
    s.add_argument('--criteria-out', default=None, metavar='PATH',
                   help='Also write the reviewer-facing criteria as a JSON array of '
                        '{"criterion": N, "text": T} (N from 1) for `checklist finalize`. '
                        'The path must resolve beneath a .prflow/tmp/review/ tree and its '
                        'leaf must not be a symlink. Any earlier file there is removed '
                        'first; nothing is written when the criteria set is empty. A '
                        'refused path is left untouched; it or a failed write is named '
                        'on stderr and still exits 0. On every route that prints the '
                        'stdout blocks, issue-compliance.md beside it, cleared and confined '
                        'the same way, receives the Issue Compliance text Phase 4 reports, '
                        'or a compliance-out: stderr line says why not.')
    s.set_defaults(func=cmd_acs_resolve)

    s = sub.add_parser(
        'acs-remirror',
        help="Replace the workpad's ## Acceptance Criteria with a fresh mirror of the "
             "issue body's (the implement mirror, run after amending the issue), "
             'restoring criteria the run deferred or rewrote. Takes no criteria '
             'operand. Refuses with no write: exit 3 when section_parse.py is missing '
             'or the issue body is unreadable; exit 1 when the body has no checkbox '
             'criterion or parse-acs.py fails. update then applies its own refusals, '
             'including exit 1 for an absent, unreadable or section-less workpad and '
             'exit 4 for a Status other than Complete.',
    )
    s.add_argument('issue', type=int)
    s.set_defaults(func=cmd_acs_remirror)

    s = sub.add_parser(
        'deferred-presence',
        help='Bounded three-state check for unfiled deferred criteria bound to '
             "this run's PR. Exits 0 outstanding / 1 not-outstanding / 2 "
             'unestablished (grep-style), prints one count line (none on a gh read '
             'failure) and, on exit 0, one criterion: line per outstanding record; '
             'exit 2 can add filed: lines naming criteria already filed. '
             'Never prints the body. '
             'Phase 4 gates the deferred-AC reference load on it.',
    )
    s.add_argument('issue', type=int)
    s.add_argument('pr', type=int,
                   help="This run's PR number, as a decimal literal. A record "
                        'bound to any other number — or still reading pending — '
                        'answers unestablished rather than a confident zero.')
    s.add_argument('--marker', default=None, help=_marker_help)
    s.set_defaults(func=cmd_deferred_presence)

    s = sub.add_parser(
        'resume-point',
        help="Print this run's recorded mid-phase re-anchor resume point (issue "
             '#1876). Exits 0 with the resume point on stdout / 1 when none is '
             'recorded (grep-style) / 2 unestablished (a gh read failure, no '
             'workpad, or no single ## Progress section). A navigation aid read by '
             'no verdict/gate; never prints the body.',
    )
    s.add_argument('issue', type=int)
    s.add_argument('--marker', default=None, help=_marker_help)
    s.set_defaults(func=cmd_resume_point)

    s = sub.add_parser(
        'reuse-check',
        help='Decide whether a recorded Plan (plan) or review (review) is reusable '
             'now (issue #616): the plan-inputs or reusable-review row must be the '
             'only one, well formed, and match the live issue body (and, for review, '
             'HEAD and its merge-base with the configured base branch, with every '
             'Review row before the AC gate ticked). '
             'Prints one "reuse-check:" line unless the GitHub repository or '
             'comment lookup fails. '
             'Exits 0 match / 1 nothing reusable (absent, duplicate, malformed, '
             'incomplete, mismatch) / 2 unestablished. Never prints the body.',
    )
    s.add_argument('issue', type=int)
    s.add_argument('kind', choices=('plan', 'review'))
    s.add_argument('--marker', default=None, help=_marker_help)
    s.set_defaults(func=cmd_reuse_check)

    s = sub.add_parser(
        'reset-resume-status',
        help='Reset a terminal workpad Status to an interim word at the earliest '
             'resume hook (issue #137), firing the status→label mirror so '
             'PRFlow:Stuck becomes PRFlow:Implementing before a live resume looks '
             'dead. Best-effort + idempotent (only a terminal Status is reset); '
             'always exits 0 and prints one outcome token (RESET/NOOP/NO_WORKPAD/'
             'UNAVAILABLE). The prior word is recorded for `prior-status` to read.',
    )
    s.add_argument('issue', type=int)
    s.add_argument('--marker', default=None, help=_marker_help)
    s.set_defaults(func=cmd_reset_resume_status)

    s = sub.add_parser(
        'prior-status',
        help="Print the prior terminal Status word recorded by `reset-resume-status` "
             '(issue #137). Exits 0 with the word / 1 when none is recorded or the '
             'marker set is duplicated-or-garbled (grep-style, so the caller falls '
             'back to the live Status) / 2 when there is no workpad or no single '
             '## Progress section / 3 on a gh read failure. Never prints the body.',
    )
    s.add_argument('issue', type=int)
    s.add_argument('--marker', default=None, help=_marker_help)
    s.set_defaults(func=cmd_prior_status)

    s = sub.add_parser(
        'deferred-reflection-audit',
        help="Bounded check that every deferred-kind reflection this run recorded "
             "is backed by a scope-decision-deferred record bound to this run's PR "
             '(issue #1513). Exits 0 backed / 1 unbacked / 2 unestablished '
             '(grep-style), prints one count line (none on a gh read failure) '
             'and, on exit 1, one text: line per deferred reflection. Never prints '
             'the body. Phase 4.0.6 surfaces '
             'an unbacked reflection.',
    )
    s.add_argument('issue', type=int)
    s.add_argument('pr', type=int,
                   help="This run's PR number, as a decimal literal. A deferred "
                        'reflection with no scope-decision record bound to this PR '
                        'is unbacked.')
    s.add_argument('--marker', default=None, help=_marker_help)
    s.set_defaults(func=cmd_deferred_reflection_audit)

    s = sub.add_parser('patch', help='PATCH a workpad comment from a body file.')
    s.add_argument('comment_id', type=int)
    s.add_argument('body_file')
    s.add_argument('--drop-leading-marker', action='append', default=[], metavar='KIND',
                   help='Do not re-insert a live leading marker of this kind '
                        '(e.g. review-verdict) the body file omits. Repeatable.')
    s.set_defaults(func=cmd_patch)

    s = sub.add_parser(
        'progress',
        help='Boundary-update a review progress comment by id: tick one '
             '## Blueprint row and/or append to ## Findings (live) in one PATCH. '
             'No issue lookup, no marker lookup.')
    s.add_argument('comment_id', type=int)
    s.add_argument('--tick', default=None,
                   help='Substring naming the unticked ## Blueprint row to tick.')
    g = s.add_mutually_exclusive_group()
    g.add_argument('--append', default=None,
                   help='Text to insert as the last line(s) of ## Findings (live).')
    g.add_argument('--append-file', default=None,
                   help='Path whose content is inserted the same way as --append.')
    s.set_defaults(func=cmd_progress)

    s = sub.add_parser('create', help='Create the workpad comment for an issue; prints new ID.')
    s.add_argument('issue', type=int)
    s.add_argument('body_file')
    s.set_defaults(func=cmd_create)

    s = sub.add_parser('now', help='UTC ISO-8601 timestamp.')
    s.set_defaults(func=cmd_now)

    s = sub.add_parser(
        'new-body',
        help='Print the lean initial workpad skeleton to stdout (pipe to a '
             'file, then `create`).',
    )
    # Accepted but unrendered: the skeleton's H1 no longer names the issue (the
    # workpad is a comment ON that issue), and a vendored workflow still passes it.
    s.add_argument('issue', type=int)
    s.add_argument('--run-link', metavar='VALUE', default=None,
                   help='Run front-matter value (markdown ok). Defaults to a '
                        '"_(local run)_" placeholder when omitted.')
    s.add_argument('--branch', metavar='VALUE', default=None,
                   help='Branch name. Defaults to a "_(creating…)_" placeholder.')
    s.add_argument('--no-reproduction', action='store_true',
                   help='Omit the bug-only "Reproduction captured" sub-item. '
                        'Pass when the recorded content classification is '
                        'non-bug; the line renders by default so a deterministic '
                        'label-based pre-render never drops it, and Phase 1.3 '
                        'reconciles it to the classification (issue #449).')
    s.add_argument('--marker', default=None, help=_marker_help)
    s.set_defaults(func=cmd_new_body)

    u = sub.add_parser(
        'update',
        help='Apply mutations to the workpad and PATCH. Re-fetches the body '
             'internally; Last updated is refreshed automatically. Structural '
             'failures abort with no PATCH; a per-row tick miss is reported and '
             'exits non-zero but still PATCHes the call\'s other mutations.',
        epilog='Mutation flags combine in one call (one PATCH), so a caller '
               'batches an entire moment into a single invocation; a refused '
               'combination makes no PATCH. Constraints include: '
               '--strip-inherited-checkpoints cannot be combined with a '
               '--checkpoint or --replace-checkpoint for a key it strips (a '
               'declared or attempt: key; strip and record in separate calls); '
               'one key cannot go to both --checkpoint and --replace-checkpoint; '
               '--branch and --branch-from-head are mutually '
               'exclusive (pass one), as are --status and --review-due, and the '
               'three --record-completion-evidence* flags; --review-waived-by and '
               '--adopt-reusable-review each refuse --record-review-coverage, '
               '--record-roster-member and --record-reusable-review; some '
               '--record-* flags require companion flags (e.g. '
               '--record-completion-evidence-ci requires --completion-ci-check; '
               '--record-verification-evidence requires its evidence operands); a --rewrite-ac pair that appends '
               'the (post-merge) tag requires a non-empty --note or --note-file '
               'rationale; and in a call with --rewrite-ac, any '
               '--scope-decision-rewritten records must pair one-to-one with its rows.',
    )
    u.add_argument('issue', type=int)
    u.add_argument('--status', help='Replace the Status line value; a text the '
                   'status command does not recognize is refused. A canonical '
                   'glyph (🚀 running / 🎉 Complete / 👎 Blocked / 💥 Failed / '
                   '🛑 Cancelled) is derived from the status word and prepended '
                   'automatically.')
    u.add_argument('--branch', help='Replace the Branch line value.')
    u.add_argument('--branch-from-head', action='store_true',
                   help='Replace the Branch line with the current branch name, '
                        'resolved in-process via git branch --show-current so the '
                        'caller emits no command substitution. Mutually exclusive '
                        'with --branch; fails closed (non-zero, no write) on a '
                        'detached HEAD or a git failure.')
    u.add_argument('--run-link', metavar='VALUE',
                   help='Set the Run front-matter line to VALUE (markdown ok). '
                        'Inserted after Branch if the line is absent.')
    u.add_argument('--pr-link', metavar='VALUE',
                   help='Set the PR front-matter line to VALUE (markdown ok). '
                        'Inserted after Branch if the line is absent.')
    u.add_argument('--tick-progress', metavar='TEXT', action='append', default=[],
                   help='Tick one ## Progress checkbox matching TEXT (substring). '
                        'Repeatable. A unique already-ticked match is satisfied; '
                        'no match or an ambiguous one is a volatile failure: the '
                        'call PATCHes its other mutations and exits non-zero '
                        'naming the miss (no index form for Progress).')
    u.add_argument('--tick-plan', metavar='TEXT', action='append', default=[],
                   help='Tick one Plan checkbox matching TEXT (substring). '
                        'Repeatable. Matching as --tick-progress.')
    u.add_argument('--tick-plan-n', metavar='N', type=int, action='append',
                   default=[],
                   help='Tick the Nth Plan checkbox (1-based, counting every '
                        '[ ] and [x] row within the ## Plan section, in document '
                        'order; section-scoped, not whole-document). Repeatable; '
                        'combinable with --tick-plan and every other flag. An '
                        'already-ticked N is satisfied; an out-of-range N is a '
                        'volatile failure (reported, non-zero exit, other '
                        'mutations applied).')
    u.add_argument('--tick-ac', metavar='TEXT', action='append', default=[],
                   help='Tick one Acceptance Criteria checkbox matching TEXT '
                        '(substring). Repeatable. Matching as --tick-progress.')
    u.add_argument('--tick-ac-n', metavar='N', type=int, action='append',
                   default=[],
                   help='Tick the Nth Acceptance Criteria checkbox (1-based, '
                        'counting every [ ] and [x] row within the ## Acceptance '
                        'Criteria section, in document order; section-scoped, not '
                        'whole-document). '
                        'Repeatable; combinable with --tick-ac and every other '
                        'flag. An already-ticked N is satisfied; an out-of-range N '
                        'is a volatile failure (reported, non-zero exit, other '
                        'mutations applied).')
    u.add_argument('--rewrite-ac', nargs=2, metavar=('OLD', 'NEW'),
                   action='append', default=[],
                   help='Find the one AC row whose text contains OLD (any '
                        'distinguishing fragment); replace the whole row text with '
                        'NEW, so NEW is the complete new criterion. Preserves the '
                        'checkbox state. For Phase 2.2.6. With '
                        '--scope-decision-rewritten in the same call, rewritten '
                        'rows and records must pair one-to-one (each row\'s text '
                        'before and after the call, normalized, equal to its '
                        'record\'s OLD and NEW), or the call aborts with no PATCH. '
                        'Repeatable: multiple pairs apply in argument order, each '
                        'validated by the exactly-one-match rule; any pair '
                        'matching zero or multiple rows aborts the whole call '
                        'with no PATCH (structural all-or-nothing). NEW must be a '
                        'single line: a line boundary would split the criterion '
                        'into an extra, unreviewed row, so it aborts the call. '
                        'A pair that '
                        'appends the (post-merge) tag (NEW ends with it; neither '
                        'OLD nor the row it targets already does) is a mid-run '
                        'retag and requires a non-empty --note or --note-file '
                        'rationale (issue #338); without one the call aborts '
                        'structurally before any PATCH. A pair targeting a row that already ends '
                        'with the tag, or that removes it, needs no note. Only '
                        '--note or --note-file satisfies the rationale; a '
                        '--reflection does not.')
    u.add_argument('--scope-decision-deferred', nargs=2, metavar=('PR', 'TEXT'),
                   action='append', default=[],
                   help='Record that criterion TEXT was deferred out of the '
                        'workpad Acceptance Criteria set by PR. PR is a number, '
                        "or the literal 'pending' when the draft PR does not "
                        'exist yet (Phase 2.2.5) — Phase 3.1 then binds it with '
                        '--bind-scope-decisions. Repeatable. Written as a '
                        'delimited ## Progress record the review engine reads.')
    u.add_argument('--scope-decision-rewritten', nargs=3,
                   metavar=('PR', 'OLD', 'NEW'), action='append', default=[],
                   help='Record that criterion OLD was rewritten to NEW by PR '
                        '(Phase 2.2.6, and Phase 3.4\'s retroactive '
                        '(post-merge) retag). Same PR/pending semantics as '
                        '--scope-decision-deferred. Repeatable.')
    u.add_argument('--bind-scope-decisions', metavar='PR', type=int, default=None,
                   help='Rewrite every scope-decision record still reading '
                        'pr=pending to this PR number, including one this call '
                        'records. Phase 3.1 runs it right '
                        'after gh pr create, which is the first moment the '
                        'number exists. Idempotent: a record already carrying a '
                        'number is left untouched.')
    u.add_argument('--mark-deferred-filed', metavar='NORMALIZED_TEXT',
                   action='append', default=[],
                   help='Record that a follow-up issue was filed for the '
                        'kind=deferred criterion whose NORMALIZED_TEXT is a '
                        'criterion: line `deferred-presence` printed — pass it '
                        'verbatim, never re-typed. Writes its own '
                        '<!-- prflow:deferred-filed ... --> Progress bullet, a '
                        'grammar distinct from prflow:scope-decision, so '
                        'acs-resolve still reports the criterion DEFERRED. A '
                        'matching record then reads not-outstanding, which is '
                        'what stops a second Phase 4 entry re-filing it. '
                        'Repeatable — one per filed criterion.')
    u.add_argument('--mark-deferred-filed-file', metavar='PATH', default=None,
                   help='The interpolation-free arm of --mark-deferred-filed: '
                        'read one NORMALIZED_TEXT per line from PATH (or stdin '
                        'when PATH is -), bypassing the shell. Use it whenever a '
                        'criterion text carries a backtick, an apostrophe or a '
                        '$ — neither quoting style is safe for those inline, so '
                        'the markers would go unwritten and a later Phase 4 '
                        'entry would re-file the same follow-up. Blank lines are '
                        'ignored; combines with inline --mark-deferred-filed.')
    u.add_argument('--note', metavar='TEXT', action='append', default=[],
                   help='Append a note bullet, prefixed with a time-only '
                        'HH:MM:SS UTC timestamp and nested under the current '
                        'Status\'s phase inside ## Progress. A note carrying line '
                        'breaks renders as one bullet with its continuation lines '
                        'indented under it and its blank lines dropped. May be '
                        'passed multiple times to append several entries (sharing '
                        'one timestamp) in one atomic update.')
    u.add_argument('--note-file', metavar='PATH', action='append', default=[],
                   help='Append a ## Progress note bullet whose text is read '
                        'verbatim as UTF-8 from PATH (or from stdin when PATH is '
                        '"-"), bypassing shell interpolation — use for text '
                        'containing backticks, $, or double quotes. Compose the '
                        'payload file with an editor/Write tool, never a shell '
                        'heredoc or redirect, or the interpolation hazard just '
                        'moves upstream. May be passed more than once to append '
                        'one bullet per payload, in order, each measured on its '
                        'own against the per-note byte budget. A payload carrying '
                        'line breaks renders as one bullet with its continuation '
                        'lines indented under it and its blank lines dropped; the '
                        'stdin form "-" '
                        'may be used at most once per flag. Combines with --note; '
                        'the file bullets append after any inline --note bullets. '
                        'An unreadable path, an undecodable (non-UTF-8) payload, or '
                        'an empty/whitespace-only payload aborts the call before '
                        'any PATCH.')
    u.add_argument('--reflection', metavar='TEXT', action='append', default=[],
                   help='Append a bullet to PRFlow Reflections (no timestamp). '
                        'May be passed multiple times to append several bullets '
                        'in one atomic update.')
    u.add_argument('--reflection-file', metavar='PATH', action='append', default=[],
                   help='Append a PRFlow Reflections bullet whose text is read '
                        'verbatim as UTF-8 from PATH (or from stdin when PATH is '
                        '"-"), bypassing shell interpolation — use for text '
                        'containing backticks, $, or double quotes. May be passed '
                        'more than once to append one bullet per payload, in '
                        'order; the stdin form "-" may be used at most once per '
                        'flag. The call\'s --reflection-kind applies to every file '
                        'bullet; the file bullets append after any --reflection '
                        'bullets. An unreadable path, an undecodable (non-UTF-8) '
                        'payload, or an empty/whitespace-only payload aborts the '
                        'call before any PATCH.')
    u.add_argument('--reflection-kind',
                   # Derive choices from the taxonomy dict so the CLI-validated
                   # set and the `_REFLECTION_KINDS[kind]` lookup can never drift
                   # (a kind added to one but not the other would KeyError). The
                   # accepted set and its order are exactly `_REFLECTION_KINDS`'s
                   # keys in insertion order — see that dict for the authoritative
                   # list (not re-enumerated here, which would rot on the next edit).
                   choices=list(_REFLECTION_KINDS),
                   default=None,
                   help="Kind for this update's --reflection / --reflection-file "
                        'bullet(s). blocked/deferred/dropped-failed render '
                        '(labeled) under "### ⚠️ Action required"; improvement '
                        '(glyph-only) under "### 💡 Improvements"; issue-accuracy '
                        '(labeled) and note (the default when omitted, glyph-only) '
                        'under "### ℹ️ Notes". Applies to every bullet in the '
                        'call.')
    u.add_argument('--replace-plan-file', metavar='FILE',
                   help='Replace the Plan section content with FILE contents.')
    u.add_argument('--replace-acs-file', metavar='FILE',
                   help='Replace Acceptance Criteria content with FILE contents. '
                        'For Phase 2.2.5 scope adjustment.')
    u.add_argument('--set-reproduction-file', metavar='FILE',
                   help='Set the Reproduction section to FILE contents. Inserts '
                        'the section after Acceptance Criteria if missing.')
    u.add_argument('--record-classification', nargs=2,
                   metavar=('CLASS', 'RATIONALE'),
                   help='Record the Phase 2.1.5 reproduce-first content '
                        'classification (issue #449) as a superseding '
                        '"classification: <CLASS> — <RATIONALE>" ## Progress note. '
                        'CLASS is bug-report or non-bug; RATIONALE is a non-empty '
                        'single line. Replaces any existing classification note, so '
                        'the workpad carries exactly one at all times.')
    u.add_argument('--reconcile-reproduction', choices=_CLASSIFICATION_VALUES,
                   help='Idempotently reconcile the bug-only "reproduction '
                        'captured" ## Progress row to the classification: '
                        'bug-report adds it when absent, non-bug removes it when '
                        'present and unticked (a ticked row is preserved), and it '
                        'no-ops when the skeleton already matches. Run on every '
                        'Phase 1.3 entry.')
    u.add_argument('--reconcile-extension-rows', action='store_true',
                   help='Idempotently repair the prompt-extension ## Progress '
                        'rows (issue #1462) into a workpad created before they '
                        'existed: a row missing in every tick state is inserted '
                        'under its phase, a present one is left alone. Run on '
                        'every Phase 1.3 entry.')
    u.add_argument('--checkpoint', nargs=2, metavar=('KEY', 'TEXT'),
                   action='append', default=[],
                   help='Write one timestamped ## Progress row carrying a hidden '
                        '"<!-- prflow:checkpoint KEY -->" marker (issue #537). '
                        'Idempotent: a second call with the same KEY is a replay '
                        'that adds no duplicate row. A checkpoint-only replay whose '
                        'keys all exist makes no Last-updated refresh and no PATCH; '
                        'combined with another mutation it applies that mutation '
                        'once and does not duplicate the checkpoint. KEY must match '
                        '[A-Za-z0-9._:-]+ . May be passed multiple times.')
    u.add_argument('--replace-checkpoint', nargs=2, metavar=('KEY', 'TEXT'),
                   action='append', default=[],
                   help='Like --checkpoint, but an existing row for KEY is replaced '
                        'by a fresh row carrying TEXT (issue #1947); a row with the '
                        'current marker and the same text is a replay. A key may not also be passed to '
                        '--checkpoint. May be passed multiple times.')
    u.add_argument('--strip-inherited-checkpoints', action='store_true',
                   help='Remove every declared required-artifact checkpoint row '
                        'from ## Progress (issue #1347), so a resumed run does not '
                        'inherit the previous attempt\'s record. Declared keys: '
                        + ', '.join(_REQUIRED_ARTIFACT_CHECKPOINT_KEYS)
                        + '. Also removes every row carrying an "attempt:"-prefixed '
                          'key (issue #1947). Combining it with --checkpoint or '
                          '--replace-checkpoint for one of those same keys is '
                          'rejected before any PATCH.')
    g = u.add_mutually_exclusive_group()  # Complete accepts exactly one record
    g.add_argument('--record-completion-evidence', default=None, metavar='FLIGHT_KEY',
                   help='Record a validated completion verification-flight key '
                        '(issue #1087). The canonical record '
                        '.prflow/tmp/verification-flights/<FLIGHT_KEY>.json is '
                        'validated under the implement-completion policy; only on a '
                        'pass is a hidden "<!-- prflow:checkpoint '
                        'completion-verification:<FLIGHT_KEY> -->" ## Progress row '
                        'written (replacing any prior completion-verification row). A '
                        'non-pass record aborts the whole call before any PATCH. This '
                        'marker is what a later "--status Complete" write requires.')
    g.add_argument('--record-completion-evidence-ci', nargs=3, default=None,
                   metavar=('HEAD_SHA', 'TIER', 'RUN_URL'),
                   help='Record a CI-derived completion-evidence reading (issue '
                        '#1611) — the local/interactive tier evidence family for a '
                        'run that established green required checks for the commit it '
                        'pushed (issue #1607). HEAD_SHA is the full 40-lowercase-hex '
                        'head that was read; TIER must be "local" (a cloud run owes an '
                        'in-environment result, so "cloud" is refused, issue #1898); '
                        'RUN_URL the run the conclusions were read from. The checks read '
                        'are supplied as one or more --completion-ci-check NAME '
                        'CONCLUSION pairs, which must cover the required-check set '
                        'declared in .github/workflows/ci.yml. Validated OFFLINE (no '
                        'network, no gh): HEAD_SHA must equal git rev-parse HEAD over a '
                        'clean tree, and every CONCLUSION must be a success. Only on a '
                        'pass is a hidden "<!-- prflow:checkpoint completion-ci:<payload> '
                        '-->" ## Progress row written (replacing any prior completion-ci '
                        'row); a non-pass record aborts the whole call before any PATCH. '
                        'Like the flight marker, this satisfies a later "--status '
                        'Complete" write — the completion-evidence families are counted '
                        'together and exactly one is required.')
    u.add_argument('--completion-ci-check', nargs=2, action='append', default=None,
                   metavar=('NAME', 'CONCLUSION'),
                   help='A required-check reading for --record-completion-evidence-ci '
                        '(issue #1898). Repeatable: pass one NAME CONCLUSION pair per '
                        'required check read (e.g. "lib + python tests" success). The '
                        'recorded set must cover the required-check set declared in '
                        '.github/workflows/ci.yml, and every CONCLUSION must be a '
                        'success, or the --status Complete write is refused.')
    g.add_argument('--record-completion-evidence-cloud-ci', default=None, metavar='FILE',
                   help='Record cloud-CI completion evidence (issue #403) read from '
                        'FILE, a JSON `cloud_ci_evidence` record (kind + schema_version '
                        '+ per-shard tallies + required checks + head_sha/run identity). '
                        'The record is validated offline against this tree and the '
                        'declared .github/workflows/ci.yml contract before any PATCH; a '
                        'non-pass record is refused with no write. Recorded in its own '
                        'completion family (the run is never labelled local) and '
                        'replaces any prior evidence of any family.')
    u.add_argument('--invalidate-completion-evidence', action='store_true',
                   help='Strip every recorded completion-evidence marker (all families) '
                        'from ## Progress without recording a new one (issue #403). Use '
                        'after a final edit, a base update that changes the candidate, or '
                        'a repair, so stale evidence cannot survive to Complete.')
    u.add_argument('--record-verification-evidence', action='store_true',
                   help='Record one `Verification evidence:` note-kind reflection row '
                        'for a whole-suite launch (issue #2131) — this option OWNS the '
                        "record's field set. Required: --command, --outcome, and "
                        '--run-root (repeatable for the two-root recombination case; the '
                        'literal `none` is the accepted value for a tier-denied or '
                        'ceiling-terminated launch, recorded verbatim as run-root=none). '
                        'Optional: --tallies, --elapsed, --started-at (a denied or '
                        'terminated launch has none). The tool stamps recorded-at (UTC) '
                        'and head (the full 40-char `git rev-parse HEAD`, `unestablished` '
                        'when git cannot answer). Refused before any PATCH: a call '
                        'missing a required field, or one whose --outcome names an '
                        'aggregate result (aggregate CLEAN / aggregate FAILED) while '
                        '--run-root is `none`. The row is appended (never replacing a '
                        'prior one), so two launches leave two rows.')
    u.add_argument('--command', default=None, metavar='C',
                   help='The suite command invoked, for --record-verification-evidence.')
    u.add_argument('--outcome', default=None, metavar='O',
                   help='The outcome as the coordinator reported it (its aggregate '
                        'line), for --record-verification-evidence.')
    u.add_argument('--run-root', action='append', default=None, metavar='R',
                   help='The retained-log root, for --record-verification-evidence. '
                        'Repeatable (the same-tree recombination names both roots); the '
                        'literal `none` records a denied/terminated launch verbatim.')
    u.add_argument('--tallies', default=None, metavar='T',
                   help='The pass/fail/skip tallies, for --record-verification-evidence '
                        '(optional).')
    u.add_argument('--elapsed', default=None, metavar='E',
                   help='The elapsed wall-clock time, for '
                        '--record-verification-evidence (optional).')
    u.add_argument('--started-at', default=None, metavar='S',
                   help="The launch's own start time, for "
                        '--record-verification-evidence (optional).')
    u.add_argument('--record-resume-point', default=None, metavar='TEXT',
                   help='Record this run\'s mid-phase re-anchor resume point (issue '
                        '#1876) as a hidden "<!-- prflow:checkpoint '
                        'resume-point:<payload> -->" ## Progress row, replacing any '
                        'prior one. TEXT is the step to resume at after a nested-skill '
                        'return (e.g. a phase-file and step). It is a NAVIGATION aid, '
                        'never evidence: no verdict, completion-evidence, or '
                        'review-coverage reader consumes it — read it back with the '
                        '"resume-point" subcommand. Needs no other mutation to PATCH.')
    u.add_argument('--strip-prior-status-marker', action='store_true',
                   help='Consume the resume prior-status marker (issue #137) by '
                        'removing its "<!-- prflow:checkpoint prior-status:<word> -->" '
                        '## Progress row, after Phase 1.3 has read it with the '
                        '"prior-status" subcommand to classify the resume. No marker '
                        'present is a no-op.')
    u.add_argument('--record-review-coverage', nargs=4, default=None,
                   metavar=('COVERAGE', 'DISPATCH', 'ROSTER', 'CHECKLIST'),
                   help='Record this run\'s resolved Phase 3 review-coverage state '
                        '(issue #1453) as a machine-readable "<!-- prflow:checkpoint '
                        'review-coverage:<coverage>:<dispatch>:<roster>:<checklist>'
                        '[:<head>:<asof>] '
                        '-->" ## Progress row, replacing any prior one. The optional '
                        '[:<head>:<asof>] as-of anchor (issue #1510) is stamped from '
                        '--record-review-coverage-head + the UTC write time. COVERAGE: '
                        + '|'.join(_REVIEW_COVERAGE_VOCABULARY['coverage'])
                        + '. DISPATCH (was a shadow fan-out attempted): '
                        + '|'.join(_REVIEW_COVERAGE_VOCABULARY['dispatch'])
                        + '. ROSTER: '
                        + '|'.join(_REVIEW_COVERAGE_VOCABULARY['roster'])
                        + ' (`all` is accepted as an alias for `complete`). CHECKLIST: '
                        + '|'.join(_REVIEW_COVERAGE_VOCABULARY['checklist'])
                        + ' (`all` is accepted as an alias for `complete`). An '
                          'unresolvable axis is recorded "unestablished", never '
                          'a clean value. A later "--status Complete" write is refused '
                          'unless this record is complete or every gap it reports '
                          'carries a --review-coverage-disposition.')
    u.add_argument('--record-roster-member', nargs=2, action='append', default=None,
                   metavar=('MEMBER', 'STATUS'),
                   help='Enumerate one shadow-review roster member and its dispatch '
                        'outcome (issue #1512). All members recorded in one call are '
                        'written as a single combined "<!-- prflow:checkpoint '
                        'review-roster:<encoded-roster> -->" ## Progress row beside the '
                        '--record-review-coverage record. MEMBER is the bare name or its '
                        '`prflow:`-prefixed spelling (issue #345: the shadow record spells '
                        'reviewers prflow:<name>; one leading prflow: is stripped to the '
                        'stored bare name), one of: '
                        + '|'.join(_SHADOW_ROSTER_MEMBERS)
                        + '. STATUS: '
                        + '|'.join(_ROSTER_MEMBER_STATUSES)
                        + '. Repeatable — one per member; must accompany '
                          '--record-review-coverage. The roster axis is cross-checked '
                          'against this enumeration: roster=complete is refused unless '
                          'every always-on member ('
                        + '|'.join(_SHADOW_ALWAYS_ON_MEMBERS)
                        + ') is dispatched and no member is missing, while a member its '
                          'applicability gate excluded (gated-off) does not block '
                          'complete; roster=short must name a missing member.')
    u.add_argument('--record-reusable-review', default=None, metavar='VERDICT',
                   choices=_REUSABLE_REVIEW_VERDICTS,
                   help='Beside a clean full-coverage --record-review-coverage record '
                        '(with --record-review-coverage-head and its roster rows), also '
                        'record a "reusable-review" row binding the reviewed head, its '
                        'merge-base with the configured base branch, a digest of the '
                        'live issue body, VERDICT, the checklist state and the roster '
                        '(issue #616). It survives --strip-inherited-checkpoints; any '
                        'later coverage record removes it. An input that does not '
                        'resolve skips the row with a note. VERDICT: '
                        + '|'.join(_REUSABLE_REVIEW_VERDICTS) + '.')
    u.add_argument('--adopt-reusable-review', action='store_true',
                   help='Re-stamp the review-coverage record, head anchor and roster '
                        'rows from the reusable-review row when HEAD, its merge-base '
                        'and the live issue body still match it (issue #616); refused '
                        'with no PATCH otherwise. Not combinable with the coverage, '
                        'roster or reusable-review record flags.')
    u.add_argument('--record-plan-inputs', action='store_true',
                   help='Record a "plan-inputs" row carrying a digest of the live issue '
                        'body the Plan was written from, replacing any prior one '
                        '(issue #616). It survives --strip-inherited-checkpoints. An '
                        'unreadable issue body removes the old row and writes a note '
                        'instead.')
    u.add_argument('--record-review-coverage-head', default=None, metavar='SHA',
                   help='The reviewed head SHA the review-coverage record is derived '
                        'from (issue #1510), stamped as the record\'s as-of anchor '
                        'beside the UTC write time so a reader can tell a record that '
                        'predates a later standalone review from a current one. A '
                        'lowercase-hex SHA; omit it to record the head as '
                        '"unestablished". Only meaningful with --record-review-coverage.')
    u.add_argument('--review-waived-by', default=None, metavar='SOURCE',
                   help='Only with --status Complete: an explicit human instruction '
                        'waived review (issue #2026). Skips the review-coverage gate '
                        'alone and appends a note disclosing the waiver, SOURCE (the '
                        'instruction\'s URL or locator) and that review is unverified, '
                        'once per distinct SOURCE. Writes no review record. Every other '
                        'Complete gate still applies.')
    u.add_argument('--review-coverage-disposition', nargs=3, action='append',
                   default=[], metavar=('GAP', 'CAUSE_CLASS', 'REASON'),
                   help='Carry a recorded review-coverage gap forward under a stated '
                        'cause class and reason (issue #1453; the cause class added by '
                        'issue #1984). GAP: '
                        + '|'.join(_REVIEW_COVERAGE_GAPS)
                        + '. CAUSE_CLASS is a CLOSED set with no elective member: '
                        + '|'.join(_REVIEW_COVERAGE_CAUSE_CLASSES)
                        + ' — environment-denial (a capability the runner did not '
                          'expose; must be corroborated by a recorded missing roster '
                          'row) or dispatched-but-lost (a reviewer that was dispatched '
                          'whose result was lost, or a shadow run inline after a refused, '
                          'dead or malformed engine dispatch). A budget belief or a partial pass '
                          'judged adequate has no admissible class and stops the run at '
                          'Blocked. Repeatable — one per gap; every gap the record '
                          'reports must be dispositioned. Accepted ONLY over a record '
                          'reading dispatch=attempted: a run that never dispatched the '
                          'shadow has no legal way to complete (issue #1230). REASON '
                          'must name the specific gap — a generic placeholder is '
                          'refused. Each accepted disposition also appends a '
                          'dropped-failed reflection bullet, so an incomplete-coverage '
                          'run always routes to the retrospective.')
    u.add_argument('--repo-root', default=None,
                   help='Repository root for resolving the canonical '
                        'verification-flights directory and re-deriving the '
                        'candidate identity in the completion-evidence gate '
                        '(issue #1087; default: the git top-level, else cwd).')
    u.add_argument('--claim-identity', default=None,
                   help='Pin the current candidate identity the completion-evidence '
                        'gate compares the flight record against (issue #1087); '
                        'default re-derives it via scripts/reception_identity.py.')
    u.add_argument('--expect-comment-id', default=None,
                   help='Hydration-race precondition (issue #537, AC24): abort '
                        'before any mutation/PATCH (exit 4) if the live workpad '
                        'comment id differs from this value (concurrent '
                        'delete/recreate).')
    u.add_argument('--expect-status', default=None,
                   help='Hydration-race precondition (issue #537, AC24): abort '
                        'before any mutation/PATCH (exit 4) if the live workpad '
                        'Status word differs from this value (concurrent status '
                        'change / terminal backstop transition).')
    u.add_argument('--review-due', action='store_true',
                   help='Show Status Review due when the fetched Status is '
                        'Evaluating; else change no Status. Not with --status.')
    u.add_argument('--print-body', action='store_true',
                   help='Write the patched workpad body to stdout (off by '
                        'default: it costs the whole body). '
                        'The volatile-tick-miss path echoes the body regardless, '
                        'because the caller must re-resolve a checkbox index '
                        'against it.')
    u.add_argument('--marker', default=None, help=_marker_help)
    u.set_defaults(func=cmd_update)

    s = sub.add_parser(
        'handoff-state',
        help='Validate the offline gate->claude handoff record (issue #537) and '
             'print one of created-current-run/adopted-existing/unknown. Always '
             'exits 0; every degraded shape prints "unknown" with a breadcrumb. '
             'No network access.',
    )
    s.add_argument('file', help='Path to the handoff JSON record.')
    s.add_argument('--issue', type=int, required=True,
                   help='The run\'s resolved issue number (identity check).')
    s.add_argument('--run-id', required=True,
                   help='The current GITHUB_RUN_ID (identity check).')
    s.add_argument('--run-attempt', required=True,
                   help='The current GITHUB_RUN_ATTEMPT (identity check).')
    s.set_defaults(func=cmd_handoff_state)

    w = sub.add_parser(
        'write-handoff-record',
        help='Write the offline gate->claude handoff record (issue #537), normalizing '
             'the gate origin to one of created-current-run/adopted-existing/unknown '
             '(empty or unrecognized -> unknown). The write-side counterpart to '
             'handoff-state. Prints nothing; no network access.',
    )
    w.add_argument('file', help='Path to write the handoff JSON record.')
    w.add_argument('issue', help="The run's resolved issue number (written as int).")
    w.add_argument('run_id', help='The current GITHUB_RUN_ID (written as a string).')
    w.add_argument('run_attempt',
                   help='The current GITHUB_RUN_ATTEMPT (written as a string).')
    w.add_argument('gate', help='The gate-provided handoff token to normalize.')
    w.set_defaults(func=cmd_write_handoff_record)
    return p
