#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Daniel Radman
# SPDX-License-Identifier: MIT
"""The `update` subcommand's mutation planner behind scripts/workpad.py.

workpad.py's `_apply_mutations` passes its own namespace as `wp` at call time, so a name
replaced on the workpad module takes effect wherever the planner reads it through `wp`."""

import argparse
import os
import sys

from workpad_body import (
    _ATTEMPT_CHECKPOINT_KEY_PREFIX,
    _ATTEMPT_CHECKPOINT_MARKER_RE,
    _BRANCH_RE,
    _CLASSIFICATION_NOTE_PREFIX,
    _CLASSIFICATION_VALUES,
    _DEFAULT_REFLECTION_KIND,
    _LAST_UPDATED_RE,
    _NOTE_BYTE_BUDGET,
    _PLAN_INPUTS_KEY_PREFIX,
    _PLAN_INPUTS_MARKER_RE,
    _POST_MERGE_MARKER,
    _PR_RE,
    _REFLECTION_HEADING,
    _REQUIRED_ARTIFACT_CHECKPOINT_KEYS,
    _REQUIRED_ARTIFACT_MARKERS,
    _RESUME_POINT_MARKER_KEY_PREFIX,
    _REUSABLE_REVIEW_CHECKLISTS,
    _REUSABLE_REVIEW_KEY_PREFIX,
    _REUSABLE_REVIEW_MARKER_RE,
    _REUSABLE_REVIEW_VERDICTS,
    _REVIEW_COVERAGE_ANCHOR_HEAD_RE,
    _REVIEW_COVERAGE_ANCHOR_UNESTABLISHED,
    _REVIEW_COVERAGE_AXES,
    _REVIEW_COVERAGE_DISPOSITION_MARKER_RE,
    _REVIEW_COVERAGE_GAPS,
    _REVIEW_COVERAGE_MARKER_RE,
    _REVIEW_COVERAGE_REFLECTION_PREFIX,
    _REVIEW_COVERAGE_VOCABULARY,
    _REVIEW_ROSTER_MARKER_RE,
    _REVIEW_ROSTER_UNDECODABLE,
    _REVIEW_ROSTER_UNDECODABLE_TAIL,
    _REVIEW_WAIVED_KEY,
    _ROSTER_MEMBER_STATUSES,
    _RUN_RE,
    _SCOPE_DECISION_DEFERRED_KIND,
    _SCOPE_DECISION_RE,
    _SECTION_RE,
    _SHADOW_ALWAYS_ON_MEMBERS,
    _SHADOW_ROSTER_MEMBERS,
    _STATUS_RE,
    _announce_progress_repair,
    _announce_scope_binding,
    _append_progress_note,
    _append_reflection,
    _apply_section_ticks,
    _bind_scope_decisions,
    _byte_len,
    _carry_forward_ticks,
    _check_body_within_limit,
    _checkpoint_marker,
    _encode_resume_point,
    _encode_reuse_roster,
    _find_checkbox_row,
    _find_reflection_section,
    _find_section,
    _has_non_checkpoint_mutation,
    _insert_section_after,
    _is_recognized_status_word,
    _is_satisfied_tick_replay,
    _is_single_line,
    _isolated_progress_markers,
    _join_sections,
    _net_adds_post_merge,
    _NoOpReplay,
    _normalize_roster_member,
    _note_already_rendered,
    _pair_appends_post_merge,
    _plan_checkpoints,
    _post_merge_flags,
    _progress_content_or_none,
    _progress_phase_for_status,
    _recognized_status_vocabulary,
    _reconcile_extension_rows,
    _reconcile_reproduction_row,
    _remove_classification_notes,
    _render_deferred_filed,
    _render_review_coverage_disposition,
    _render_review_coverage_state,
    _render_review_roster,
    _repair_missing_progress_section,
    _require_arity,
    _reserved_checkpoint_marker_owner,
    _reserved_marker_error,
    _review_coverage_dispatch_uncorroborated,
    _review_coverage_disposition_cause_rejection,
    _review_coverage_disposition_marker,
    _review_coverage_incoherence,
    _review_coverage_marker,
    _review_coverage_profile_disproof,
    _review_coverage_reason_rejection,
    _review_coverage_roster_facts,
    _review_roster_incoherence,
    _review_roster_marker,
    _review_roster_members,
    _rewrite_checkbox,
    _set_or_insert_header,
    _set_section_content,
    _split_sections,
    _status_glyph,
    _status_key,
    _status_word_from_body,
    _strip_all_completion_marker_rows,
    _strip_marker_rows,
    _strip_prior_status_marker_rows,
    _strip_required_artifact_checkpoint_rows,
    _strip_resume_point_marker_rows,
    _strip_review_coverage_disposition_rows,
    _strip_review_coverage_marker_rows,
    _strip_review_coverage_reflection_bullets,
    _strip_status_glyph,
    _tick_top_level_progress_phases,
    _unb64,
    _UpdateError,
    _verification_evidence_row,
)


def apply_mutations(body: str, args, failed_ticks, wp) -> str:
    """Return the mutated body or raise _UpdateError for structural failure; never PATCH here.
    Collect volatile row misses in required failed_ticks while retaining other mutations.
    The caller persists the body, then reports those misses.
    `wp` is workpad.py's namespace: helpers that live there, and names that tests replace
    there, are read from it."""
    now_dt = wp.datetime.datetime.now(wp.datetime.timezone.utc)
    # Friendly UTC for the human-facing `Last updated` line (the `now`
    # subcommand still prints full ISO-8601 for machine uses like follow-up
    # issue bodies; note bullets keep their time-only HH:MM:SS prefix).
    last_updated = now_dt.strftime('%Y-%m-%d %H:%M UTC')
    now_time = now_dt.strftime('%H:%M:%S')        # time-only for note bullets

    # Before the replay exits below, which read a 0 as the flag not given.
    bind_pr = getattr(args, 'bind_scope_decisions', None)
    if bind_pr is not None and bind_pr < 1:
        raise _UpdateError(
            f'--bind-scope-decisions: PR must be a positive number, got {bind_pr}. '
            f'No PATCH was made.')

    # Plan checkpoints before mutation; an all-replayed checkpoint-only call skips PATCH.
    checkpoint_reqs = getattr(args, 'checkpoint', None) or []
    # Arity before ANY positional unpack of a checkpoint request (issue #1501): the
    # --strip-inherited-checkpoints clash set below unpacks `k, _t` before
    # _plan_checkpoints runs, so a wrong-length element on the strip path would raise a
    # bare ValueError there rather than the named refusal. Validate every element here,
    # above that unpack; _plan_checkpoints keeps its own guard for its standalone contract.
    for _req in checkpoint_reqs:
        _require_arity('--checkpoint', _req, 2, ('KEY', 'TEXT'))
    # `--replace-checkpoint` (issue #1947): the upsert sibling of `--checkpoint`. A
    # key absent from ## Progress is inserted, a present row is replaced; a row with the
    # current marker and the same text is a replay. One key under both flags is ambiguous.
    replace_reqs = getattr(args, 'replace_checkpoint', None) or []
    for _req in replace_reqs:
        _require_arity('--replace-checkpoint', _req, 2, ('KEY', 'TEXT'))
    _both = sorted({k for k, _t in checkpoint_reqs} & {k for k, _t in replace_reqs})
    if _both:
        raise _UpdateError(
            "--checkpoint and --replace-checkpoint name the same key(s): "
            f"{', '.join(_both)}. Pass each key to one flag. No PATCH was made.")
    replace_writes: list[tuple[str, str]] = []
    checkpoint_inserts: list[tuple[str, str]] = []
    # Bound here, not inside the `if checkpoint_reqs:` arm below, because the
    # deferred announce at this function's return reads it on EVERY path.
    _did_repair = False
    strip_inherited = bool(getattr(args, 'strip_inherited_checkpoints', False))
    if strip_inherited:
        # Reject strip+insert for the same key: planning sees the pre-strip row as replay,
        # so stripping it afterward would silently lose the record.
        _clash = sorted(
            k for k, _t in [*checkpoint_reqs, *replace_reqs]
            if k in _REQUIRED_ARTIFACT_CHECKPOINT_KEYS
            or k.startswith(_ATTEMPT_CHECKPOINT_KEY_PREFIX)
        )
        if _clash:
            raise _UpdateError(
                "--strip-inherited-checkpoints cannot be combined with "
                f"--checkpoint or --replace-checkpoint for the same stripped key(s): "
                f"{', '.join(_clash)}. "
                "Strip and record in separate calls. No PATCH was made."
            )
    if checkpoint_reqs or replace_reqs:
        # Repair an absent `## Progress` BEFORE the section-shape validation below,
        # so the validation sees the repaired body (issue #1347). The breadcrumb for
        # it is deferred all the way to this function's successful return — see the
        # announce site there for why "after `_plan_checkpoints`" was not far enough.
        _repaired_body = _repair_missing_progress_section(body)
        _did_repair = _repaired_body is not body
        body = _repaired_body
        if checkpoint_reqs:
            checkpoint_inserts = _plan_checkpoints(body, checkpoint_reqs)
        if replace_reqs:
            _plan_checkpoints(body, replace_reqs, '--replace-checkpoint')
            # A whole rendered row, never a substring: a stored `A — B` is not `B`.
            _progress = _progress_content_or_none(body)
            replace_writes = [
                (k, t) for k, t in replace_reqs
                if not _note_already_rendered(_progress, f'{t} {_checkpoint_marker(k)}')]
        if (not checkpoint_inserts and not replace_writes
                and not _has_non_checkpoint_mutation(args)):
            raise _NoOpReplay()

    # A resumed run can repeat a tick whose row an earlier call already ticked.
    # Decide that pure replay before Last updated or any other body mutation.
    if _is_satisfied_tick_replay(body, args):
        raise _NoOpReplay('satisfied-ticks')

    completion_plan = wp._plan_completion_evidence(args, now_dt)
    verification_evidence_rows = (
        [completion_plan.verification_row] if completion_plan.verification_row is not None else [])
    _ve_recorded_at = now_dt.strftime('%Y-%m-%dT%H:%M:%SZ')

    # Validate BEFORE any body mutation (no PATCH on refusal). The head is stamped here,
    # never caller-supplied: a passed-in head could name a commit the suite never ran on.
    if getattr(args, 'record_verification_evidence', False):
        _ve_command = getattr(args, 'command', None)
        _ve_outcome = getattr(args, 'outcome', None)
        _ve_run_roots = list(getattr(args, 'run_root', None) or [])
        wp._validate_verification_evidence(_ve_command, _ve_outcome, _ve_run_roots)
        verification_evidence_rows.append(_verification_evidence_row(
            _ve_command, _ve_outcome, _ve_run_roots,
            getattr(args, 'tallies', None), getattr(args, 'elapsed', None),
            getattr(args, 'started_at', None), _ve_recorded_at,
            wp._git_head_or_unestablished(wp._devflow_repo_root(args))))

    # Mid-phase resume-point record (issue #1876). No validation — it is a NAVIGATION
    # aid, never evidence — so unlike the completion families above it needs no
    # before-mutation validation pass; the payload is encoded here and the row written
    # below (replacing any prior resume-point row).
    record_resume_point = getattr(args, 'record_resume_point', None)
    resume_point_payload = (
        _encode_resume_point(record_resume_point) if record_resume_point else None)

    # Issue #2026: a human review waiver is caller authorization, never review
    # evidence — so it writes no review record.
    review_waived_by = getattr(args, 'review_waived_by', None)
    _wv_note = None
    if review_waived_by is not None:
        if not (args.status and _status_glyph(args.status) == '🎉'):
            raise _UpdateError(
                "--review-waived-by is accepted only with --status Complete. "
                "No PATCH was made.")
        if not review_waived_by.strip():
            raise _UpdateError(
                "--review-waived-by: SOURCE must be a non-empty reference to the human "
                "instruction that waived review. No PATCH was made.")
        if not _is_single_line(review_waived_by):
            raise _UpdateError(
                "--review-waived-by: SOURCE must be a single line. No PATCH was made.")
        _wv_note = (
            f'Review waived by human instruction ({review_waived_by.strip()}) — the '
            'review-coverage prerequisite was not applied; this change remains '
            # The marker keeps `compact` from relocating the disclosure.
            'unverified by review ' + _checkpoint_marker(_REVIEW_WAIVED_KEY))
        if _byte_len(_wv_note) > _NOTE_BYTE_BUDGET:
            raise _UpdateError(
                f"--review-waived-by: its disclosure note is over the {_NOTE_BYTE_BUDGET}-"
                "byte per-note budget (measured as UTF-8 bytes); shorten SOURCE. "
                "No PATCH was made.")
        if any(getattr(args, _f, None) for _f in (
                'record_review_coverage', 'record_roster_member', 'record_reusable_review',
                'adopt_reusable_review', 'review_coverage_disposition')):
            raise _UpdateError(
                "--review-waived-by cannot be combined with --record-review-coverage, "
                "--record-roster-member, --record-reusable-review, --adopt-reusable-review "
                "or --review-coverage-disposition: a waiver is not review evidence. "
                "No PATCH was made.")
        _wv_owner = _reserved_checkpoint_marker_owner(review_waived_by)
        if _wv_owner:
            raise _reserved_marker_error("the --review-waived-by source", _wv_owner)
    # Validate coverage before mutation. Reuse adoption follows the same validators
    # as fresh measurements; getattr permits older programmatic argument shapes.
    adopt_review = bool(getattr(args, 'adopt_reusable_review', False))
    adopted_review = None
    if adopt_review:
        if (getattr(args, 'record_review_coverage', None)
                or getattr(args, 'record_roster_member', None)
                or getattr(args, 'record_reusable_review', None)):
            raise _UpdateError(
                "--adopt-reusable-review cannot be combined with "
                "--record-review-coverage, --record-roster-member or "
                "--record-reusable-review. No PATCH was made."
            )
        _ar_content = _progress_content_or_none(body)
        if _ar_content is None:
            raise _UpdateError(
                "--adopt-reusable-review: the workpad does not carry exactly one "
                "'## Progress' section. No PATCH was made."
            )
        _ar_result, _ar_detail, adopted_review = wp._reuse_evaluate(
            _ar_content, 'review', args.issue,
            getattr(args, 'repo_root', None) or wp._repo_root())
        if _ar_result != 'match':
            raise _UpdateError(
                f"--adopt-reusable-review: the reusable-review record is not "
                f"reusable (result={_ar_result}"
                + (f", {_ar_detail}" if _ar_detail else '')
                + "). No PATCH was made."
            )
        args = argparse.Namespace(**vars(args))
        args.record_review_coverage = [
            'full', 'attempted', 'complete', adopted_review['checklist']]
        args.record_review_coverage_head = adopted_review['head']
        args.record_roster_member = [
            [m, st] for m, st in sorted(adopted_review['roster'].items())]
    review_coverage = getattr(args, 'record_review_coverage', None)
    review_coverage_payload = None
    review_coverage_auto_notes: list[str] = []
    if review_coverage:
        # Arity is guaranteed by argparse's nargs=4 from the CLI, but a programmatic
        # caller (the suite builds `args` directly) can pass a short list, which `zip`
        # would silently truncate — or a bare str, which `len()` alone would wave
        # through to a character-wise unpack. `_require_arity` rejects the non-sequence
        # explicitly and enforces the count, so the guarantee is local rather than
        # inherited from a distant declaration.
        _require_arity(
            '--record-review-coverage', review_coverage,
            len(_REVIEW_COVERAGE_AXES), _REVIEW_COVERAGE_AXES)
        # issue #42: normalize the `all` alias to `complete` on ROSTER/CHECKLIST only, and
        # keep it ABOVE the vocabulary loop — below it, `all` on roster/checklist reaches the
        # check unnormalized and is refused, breaking the alias.
        review_coverage = [
            'complete' if axis in ('roster', 'checklist') and value == 'all' else value
            for axis, value in zip(_REVIEW_COVERAGE_AXES, review_coverage)
        ]
        for axis, value in zip(_REVIEW_COVERAGE_AXES, review_coverage):
            if value not in _REVIEW_COVERAGE_VOCABULARY[axis]:
                raise _UpdateError(
                    f"--record-review-coverage: unknown {axis} value {value!r}; "
                    f"expected one of "
                    f"{', '.join(_REVIEW_COVERAGE_VOCABULARY[axis])}. "
                    "No PATCH was made."
                )
        incoherent = _review_coverage_incoherence(
            dict(zip(_REVIEW_COVERAGE_AXES, review_coverage)))
        if incoherent:
            raise _UpdateError(
                f"--record-review-coverage: {incoherent}. No PATCH was made."
            )
        # issue #1510: stamp the record's as-of anchor — the reviewed head SHA it was
        # derived from (from the caller, else `unestablished`) and the UTC write time.
        # A bad head is a structural refusal here so no half-anchored record is written.
        _anchor_head = (getattr(args, 'record_review_coverage_head', None)
                        or _REVIEW_COVERAGE_ANCHOR_UNESTABLISHED)
        if not _REVIEW_COVERAGE_ANCHOR_HEAD_RE.match(_anchor_head):
            raise _UpdateError(
                f"--record-review-coverage-head: {_anchor_head!r} is not a "
                "lowercase-hex head SHA (or 'unestablished'). No PATCH was made."
            )
        # Recompute intentional-skip eligibility at the reviewed head/base.
        # Disproved claims fail; unknown measurements become unestablished; override
        # becomes non-clean skipped. Copy only after arity validation.
        review_coverage = list(review_coverage)
        _checklist_idx = _REVIEW_COVERAGE_AXES.index('checklist')
        if review_coverage[_checklist_idx] == 'skipped-intentional':
            _rc_repo_root = getattr(args, 'repo_root', None) or wp._repo_root()
            # issue #359: measure against the CONFIGURED base (origin/<base_branch>,
            # origin/main when unset) — never origin/HEAD, which is the repo default
            # branch locally and is absent on a cloud checkout. Malformed config → unestablished.
            _rc_base, _rc_base_err = wp._review_coverage_base_ref(_rc_repo_root)
            if _rc_base_err is not None:
                sys.stderr.write(
                    'workpad.py: review-coverage base branch could not be '
                    f'resolved — {_rc_base_err}\n')
                _rc_facts = {'resolved': False, 'reason': _rc_base_err}
            else:
                _rc_facts = wp._recompute_diff_facts(
                    _anchor_head, _rc_base, _rc_repo_root)
            if not _rc_facts['resolved']:
                review_coverage[_checklist_idx] = 'unestablished'
                review_coverage_auto_notes.append(
                    'review-coverage checklist recorded `unestablished` — the '
                    'skipped-intentional diff could not be recomputed: '
                    + _rc_facts['reason'])
            else:
                _rc_disproof = _review_coverage_profile_disproof(_rc_facts)
                if _rc_disproof:
                    raise _UpdateError(
                        "--record-review-coverage: a `skipped-intentional` "
                        "checklist claim is not authorized by the diff (measured "
                        f"{_rc_facts['files']} file(s), {_rc_facts['lines']} "
                        f"line(s)): {_rc_disproof}. No PATCH was made."
                    )
                # AC4: a confirmed write reports the measured values on success.
                sys.stderr.write(
                    'workpad.py: review-coverage skipped-intentional confirmed — '
                    f"{_rc_facts['files']} changed file(s), {_rc_facts['lines']} "
                    f'changed line(s), path-set config-only\n')
        _anchor_asof = wp._utc_now_compact()
        review_coverage_payload = ':'.join(
            list(review_coverage) + [_anchor_head, _anchor_asof])
    # Shadow-review roster enumeration (issue #1512): validated before any body mutation
    # and cross-checked against the roster axis. Read via getattr so an older arg shape
    # (no --record-roster-member) degrades to "flag absent" rather than raising.
    roster_member_pairs = list(getattr(args, 'record_roster_member', None) or [])
    roster_members: dict = {}
    if roster_member_pairs and not review_coverage_payload:
        raise _UpdateError(
            "--record-roster-member must accompany --record-review-coverage, whose "
            "roster axis it cross-checks. No PATCH was made."
        )
    for _pair in roster_member_pairs:
        _require_arity('--record-roster-member', _pair, 2, ('member', 'status'))
    for member, status in roster_member_pairs:
        member = _normalize_roster_member(member)
        if member not in _SHADOW_ROSTER_MEMBERS:
            raise _UpdateError(
                f"--record-roster-member: unknown member {member!r}; expected one of "
                f"{', '.join(_SHADOW_ROSTER_MEMBERS)}. No PATCH was made."
            )
        if status not in _ROSTER_MEMBER_STATUSES:
            raise _UpdateError(
                f"--record-roster-member: unknown status {status!r} for member "
                f"{member!r}; expected one of {', '.join(_ROSTER_MEMBER_STATUSES)}. "
                "No PATCH was made."
            )
        if member in roster_members:
            raise _UpdateError(
                f"--record-roster-member: member {member!r} given more than once; pass "
                "one status per member. No PATCH was made."
            )
        roster_members[member] = status
    if review_coverage_payload:
        # #1984: corroborate a claimed shadow fan-out — a dispatch=attempted record
        # with a measured roster needs the combined roster row's per-member entries
        # proving members were dispatched.
        # Runs BEFORE the incoherence cross-check so a `short` roster whose rows name no
        # dispatched member (which incoherence, needing only one `missing`, would admit)
        # is refused here. The same predicate re-runs at the Complete gate.
        if _review_coverage_dispatch_uncorroborated(
                dict(zip(_REVIEW_COVERAGE_AXES, review_coverage)), roster_members):
            raise _UpdateError(
                "--record-review-coverage: dispatch=attempted with a measured roster "
                "must be corroborated by --record-roster-member rows covering every "
                "always-on reviewer ("
                + ', '.join(_SHADOW_ALWAYS_ON_MEMBERS)
                + ") with at least one dispatched, but the enumeration does not "
                "[review-coverage-dispatch-uncorroborated]. No PATCH was made."
            )
        _roster_incoherent = _review_roster_incoherence(
            dict(zip(_REVIEW_COVERAGE_AXES, review_coverage)), roster_members)
        if _roster_incoherent:
            raise _UpdateError(
                f"--record-review-coverage: {_roster_incoherent}. No PATCH was made."
            )
    # Reusable-review record (issue #616): written only beside a clean full-coverage
    # record. A caller pairing it with any other record is refused; an input this
    # call cannot resolve skips the record with a note, so the coverage record still
    # lands and a later attempt simply finds nothing to reuse.
    reusable_review_payload = None
    reuse_skip_notes: list[str] = []
    _rr_verdict = getattr(args, 'record_reusable_review', None)
    if _rr_verdict is not None:
        if _rr_verdict not in _REUSABLE_REVIEW_VERDICTS:
            raise _UpdateError(
                f"--record-reusable-review: unknown verdict {_rr_verdict!r}; expected "
                f"one of {', '.join(_REUSABLE_REVIEW_VERDICTS)}. No PATCH was made."
            )
        if not review_coverage_payload:
            raise _UpdateError(
                "--record-reusable-review must accompany --record-review-coverage. "
                "No PATCH was made."
            )
        _rr_axes = dict(zip(_REVIEW_COVERAGE_AXES, review_coverage))
        _rr_downgraded = (_rr_axes['checklist'] == 'unestablished'
                          and bool(review_coverage_auto_notes))
        if ((_rr_axes['coverage'], _rr_axes['dispatch'], _rr_axes['roster'])
                != ('full', 'attempted', 'complete')
                or (_rr_axes['checklist'] not in _REUSABLE_REVIEW_CHECKLISTS
                    and not _rr_downgraded)):
            raise _UpdateError(
                "--record-reusable-review requires a clean full-coverage record "
                "(full attempted complete complete|skipped-intentional). "
                "No PATCH was made."
            )
        if _anchor_head == _REVIEW_COVERAGE_ANCHOR_UNESTABLISHED:
            raise _UpdateError(
                "--record-reusable-review requires --record-review-coverage-head. "
                "No PATCH was made."
            )
        if _rr_downgraded:
            reuse_skip_notes.append(
                'reusable-review record not written — the checklist axis was '
                'recorded unestablished')
        else:
            _rr_candidate, _rr_err = wp._reuse_candidate(
                _anchor_head, getattr(args, 'repo_root', None) or wp._repo_root())
            _rr_digest = None
            if _rr_err is None:
                _rr_digest, _rr_err = wp._reuse_issue_digest(args.issue)
            if _rr_err is not None:
                sys.stderr.write(
                    f'workpad.py: reusable-review record not written — {_rr_err}\n')
                reuse_skip_notes.append(
                    'reusable-review record not written — its inputs did not resolve')
            else:
                reusable_review_payload = ':'.join((
                    _rr_candidate['head'], _rr_candidate['merge_base'], _rr_digest,
                    _rr_verdict, _rr_axes['checklist'],
                    _encode_reuse_roster(roster_members)))
    # Plan-inputs record (issue #616): an unreadable issue body removes the old
    # record without writing a new one, so a replaced Plan is never vouched for by
    # a record written for an earlier Plan.
    record_plan_inputs = bool(getattr(args, 'record_plan_inputs', False))
    plan_inputs_digest = None
    if record_plan_inputs:
        plan_inputs_digest, _pi_err = wp._reuse_issue_digest(args.issue)
        if _pi_err is not None:
            sys.stderr.write(
                f'workpad.py: plan-inputs record not written — {_pi_err}\n')
            reuse_skip_notes.append(
                'plan-inputs record not written — the issue body did not resolve')
    review_dispositions = list(getattr(args, 'review_coverage_disposition', []) or [])
    _seen_gaps: set[str] = set()
    # #1984: `environment-denial` must be corroborated by a recorded `missing` roster
    # row (the denied member) — read the durable rows already in ## Progress and merge
    # this call's own rows, so a disposition recorded in a later call than the roster
    # enumeration still sees it. Guarded by `review_dispositions` so a note-only or
    # checkpoint update pays no extra section parse.
    _disp_has_missing = _disp_has_dispatched = False
    if review_dispositions:
        if review_coverage_payload:
            # This call re-stamps coverage, which strips the prior roster rows before the
            # append below, so the durable state is exactly this call's own enumeration;
            # reading the pre-strip body (which may not decode) would refuse the re-stamp
            # that fixes it.
            _disp_roster = dict(roster_members)
        else:
            _disp_existing = _review_roster_members(
                _progress_content_or_none(body) or '')
            if _disp_existing is _REVIEW_ROSTER_UNDECODABLE:
                raise _UpdateError(
                    "--review-coverage-disposition: "
                    + _REVIEW_ROSTER_UNDECODABLE_TAIL)
            _disp_roster = dict(_disp_existing)
            _disp_roster.update(roster_members)
        _disp_has_missing, _disp_has_dispatched = _review_coverage_roster_facts(
            _disp_roster)
    for _triple in review_dispositions:
        # Validate programmatic arguments too: argparse's nargs does not protect those callers.
        _require_arity('--review-coverage-disposition', _triple, 3,
                       ('gap', 'cause-class', 'reason'))
    for gap, cause_class, reason in review_dispositions:
        # The reason is caller-supplied and embedded verbatim in the exempted producer
        # row, so screen it for a reserved marker before that row is composed (issue #321).
        _disp_owner = _reserved_checkpoint_marker_owner(reason)
        if _disp_owner:
            raise _reserved_marker_error(
                "the --review-coverage-disposition reason", _disp_owner)
        if gap not in _REVIEW_COVERAGE_GAPS:
            raise _UpdateError(
                f"--review-coverage-disposition: unknown gap {gap!r}; expected one "
                f"of {', '.join(_REVIEW_COVERAGE_GAPS)}. No PATCH was made."
            )
        if gap in _seen_gaps:
            # A repeated gap would write two rows for one gap, and the reader keeps
            # only the last — so the reason a human sees would not be the reason the
            # gate judged. Reject the ambiguity rather than silently picking one.
            raise _UpdateError(
                f"--review-coverage-disposition: gap {gap!r} given more than once; "
                "pass one disposition per gap. No PATCH was made."
            )
        _seen_gaps.add(gap)
        # #1984: cause-class admissibility is defined once, in
        # `_review_coverage_disposition_cause_rejection`; do not restate it here.
        _cause_rej = _review_coverage_disposition_cause_rejection(
            cause_class, has_missing_roster_row=_disp_has_missing,
            has_dispatched_roster_row=_disp_has_dispatched)
        if _cause_rej:
            raise _UpdateError(
                f"--review-coverage-disposition: gap {gap!r} {_cause_rej} "
                "[review-coverage-cause-inadmissible]. No PATCH was made."
            )
        if not _is_single_line(reason):
            # A line boundary would split the row and orphan its marker, the same
            # hazard `--checkpoint`'s single-line TEXT rule guards against.
            raise _UpdateError(
                f"--review-coverage-disposition: the reason for gap {gap!r} must be "
                "a single line (a line boundary would split the row and orphan its "
                "marker). No PATCH was made."
            )
        _rejection = _review_coverage_reason_rejection(reason)
        if _rejection:
            raise _UpdateError(
                f"--review-coverage-disposition: the reason for gap {gap!r} is "
                f"unacceptable: {_rejection} [review-coverage-boilerplate]. Name the "
                "specific gap and why it is being carried forward. No PATCH was made."
            )

    # Scope-decision records (issue #781). Validate + render them BEFORE any body
    # mutation, so a malformed PR value or an empty criterion text is a structural
    # failure that changes nothing — the same all-or-nothing contract
    # `--rewrite-ac` and `--checkpoint` hold.
    scope_decision_notes = wp._render_scope_decisions(args)

    # Front-matter mutations.
    if args.status and getattr(args, 'review_due', False):
        raise _UpdateError('--review-due and --status are mutually exclusive; pass at most one')
    if args.status:
        clean = _strip_status_glyph(args.status)
        # A text the reads do not recognize, stored here, would make `status` and `intake-triage` exit 1.
        if not _is_recognized_status_word(clean):
            raise _UpdateError(
                f'--status {clean.strip()!r} is not a recognized status '
                f'(expected one of {_recognized_status_vocabulary()})')
        glyph = _status_glyph(clean)
        body, n = _STATUS_RE.subn(f'**Status:** {glyph} {clean}', body, count=1)
        if n == 0:
            raise _UpdateError('Status line not found in workpad')
    # Display only, read from the header above the first section so copied text grants
    # nothing. Never route this through args.status, whose read-back and label mirror
    # would add requests and remedies to the note call.
    if getattr(args, 'review_due', False) and _status_key(
            _status_word_from_body(_SECTION_RE.split(body, maxsplit=1)[0])) == 'evaluating':
        body = _STATUS_RE.sub(f'**Status:** {_status_glyph("Review due")} Review due', body, count=1)
    branch_value = args.branch
    if getattr(args, 'branch_from_head', False):
        if args.branch is not None:
            raise _UpdateError(
                '--branch and --branch-from-head are mutually exclusive; pass '
                'exactly one'
            )
        branch_value = wp._resolve_head_branch()
    if branch_value:
        body, n = _BRANCH_RE.subn(
            lambda _m: f'**Branch:** `{branch_value}`', body, count=1,
        )
        if n == 0:
            raise _UpdateError('Branch line not found in workpad')
    if args.run_link:
        body = _set_or_insert_header(body, _RUN_RE, 'Run', args.run_link, [_BRANCH_RE])
    if args.pr_link:
        # Anchor PR after Run when Run exists (else Branch), so the canonical
        # Run-then-PR order holds whether one or both lines are being inserted.
        body = _set_or_insert_header(
            body, _PR_RE, 'PR', args.pr_link, [_RUN_RE, _BRANCH_RE],
        )

    # Always refresh Last updated.
    body, n = _LAST_UPDATED_RE.subn(f'**Last updated:** {last_updated}', body, count=1)
    if n == 0:
        raise _UpdateError('Last updated line not found in workpad')

    # Notes nest under their lifecycle phase inside ## Progress. Read the
    # post-mutation Status so a combined `--status X --note Y` call files the
    # note under X's phase (the status line was already rewritten above). Strip
    # the leading glyph so the phase lookup keys on the bare word ("Reviewing").
    _live_status = _status_word_from_body(body)
    current_phase = _live_status or None

    # Section-level mutations.
    preamble, sections = _split_sections(body)

    # Repair row shapes before ticks so a same-call tick can find its inserted row.
    _reconcile_ext = getattr(args, 'reconcile_extension_rows', False)
    if args.reconcile_reproduction or _reconcile_ext:
        idx = _find_section(sections, 'Progress')
        if idx is None:
            raise _UpdateError("section '## Progress' not found")
        heading, content = sections[idx]
        if args.reconcile_reproduction:
            content = _reconcile_reproduction_row(content, args.reconcile_reproduction)
        if _reconcile_ext:
            content = _reconcile_extension_rows(content)
        sections[idx] = (heading, content)

    # Replace whole sections before ticks so indices address the new rows.
    if args.replace_plan_file:
        new_content = wp._read_section_file(args.replace_plan_file, '--replace-plan-file')
        # Carry each old ticked row's tick onto the new row with the same text
        # (issue #635) so a re-plan no longer unticks the steps that already
        # landed. Same in-memory mutation as the replacement, so both ride one PATCH.
        _plan_idx = _find_section(sections, 'Plan')
        if _plan_idx is not None:
            new_content = _carry_forward_ticks(
                sections[_plan_idx][1], new_content)
        sections = _set_section_content(sections, 'Plan', new_content)

    if args.replace_acs_file:
        new_content = wp._read_section_file(args.replace_acs_file, '--replace-acs-file')
        sections = _set_section_content(
            sections, 'Acceptance Criteria', new_content,
        )

    if args.set_reproduction_file:
        new_content = wp._read_section_file(
            args.set_reproduction_file, '--set-reproduction-file',
        )
        if _find_section(sections, 'Reproduction') is not None:
            sections = _set_section_content(sections, 'Reproduction', new_content)
        else:
            sections = _insert_section_after(
                sections, 'Acceptance Criteria', '## Reproduction', new_content,
            )

    # Progress has no index form (Progress checkboxes stay substring-addressed);
    # Plan/AC accept both the substring and `-n` index forms in one call.
    _apply_section_ticks(
        sections, 'Progress', 'progress', args.tick_progress, [], failed_ticks,
    )
    # Only Complete backfills parent-phase ticks. Use the same glyph predicate as
    # the terminal gate so their Complete classifications cannot diverge.
    if args.status and _status_glyph(args.status) == '🎉':
        _tick_top_level_progress_phases(sections)
    _apply_section_ticks(
        sections, 'Plan', 'plan', args.tick_plan, args.tick_plan_n, failed_ticks,
    )
    _apply_section_ticks(
        sections, 'Acceptance Criteria', 'ac', args.tick_ac, args.tick_ac_n,
        failed_ticks,
    )

    if args.rewrite_ac:
        idx = _find_section(sections, 'Acceptance Criteria')
        if idx is None:
            raise _UpdateError("section '## Acceptance Criteria' not found")
        # Retagging a previously untagged row needs a nonempty Progress note.
        # This proves a note exists, not its truth or connection to that row.
        # Only rewrite-ac is covered; replace-acs-file remains outside this guard.
        # Validate pair arity before indexing/unpacking programmatic arguments.
        for _pair in args.rewrite_ac:
            _require_arity('--rewrite-ac', _pair, 2, ('OLD', 'NEW'))
        has_note = any(n.strip() for n in args.note) or bool(getattr(args, 'note_file', None))
        # Reject every splitlines boundary in NEW before rewriting.
        # Injected rows would bypass terminal-tag checks and destroy stable row positions.
        offending_nl = next((p for p in args.rewrite_ac if not _is_single_line(p[1])),
                            None)
        if offending_nl:
            raise _UpdateError(
                f"--rewrite-ac pair {offending_nl[0]!r} -> {offending_nl[1]!r} has a line "
                f"boundary in NEW; an AC row is a single line (it would split into an "
                f"extra, unreviewed row). No PATCH was made."
            )
        # Apply repeated rewrites in order to local content; any ambiguous/missing row
        # aborts before the section is assigned or PATCHed.
        heading, content = sections[idx]
        # Compare tag flags positionally to catch multi-pair nonterminal-to-terminal
        # shuttles and remove-one/add-one swaps. Include ticked rows.
        # Single-line replacement preserves positions; replace-acs-file remains out of scope.
        pre_pm = _post_merge_flags(content)
        # Row index -> [text before this call, text after it], for the record
        # cross-check below. Indices are stable for the reason given above.
        rewritten_rows: dict[int, list[str]] = {}
        for old, new in args.rewrite_ac:
            # Resolve the row this pair targets with the rewriter's own resolution.
            _, _row_idx, _row_m = _find_checkbox_row(content, old, 'Acceptance Criteria')
            _row_text = _row_m.group(4)
            rewritten_rows.setdefault(_row_idx, [_row_text, new])[1] = new
            # Without a note, ask whether the pair terminally tags the row it targets.
            if not has_note and _pair_appends_post_merge(old, new, _row_text):
                raise _UpdateError(
                    f"--rewrite-ac pair {old!r} -> {new!r} appends the "
                    f"{_POST_MERGE_MARKER} tag but no non-empty --note "
                    f"rationale was supplied; a mid-run {_POST_MERGE_MARKER} "
                    f"retag must record why the deferral is genuinely-live "
                    f"(§3.4). No PATCH was made."
                )
            content = _rewrite_checkbox(content, old, new, 'Acceptance Criteria')
        if not has_note and _net_adds_post_merge(pre_pm, _post_merge_flags(content)):
            raise _UpdateError(
                f"a --rewrite-ac in this call net-adds a {_POST_MERGE_MARKER} "
                f"criterion but no non-empty --note rationale was supplied; a "
                f"mid-run {_POST_MERGE_MARKER} retag must record why the deferral "
                f"is genuinely-live (§3.4). No PATCH was made."
            )
        wp._check_rewrites_match_records(
            rewritten_rows.values(), getattr(args, 'scope_decision_rewritten', None) or [])
        sections[idx] = (heading, content)

    # Append notes before checkpoint/scope/filed records through one Progress path.
    # Keep machine records isolated so their readers can reject prose-embedded markers.
    mark_filed = list(getattr(args, 'mark_deferred_filed', None) or [])
    mark_filed.extend(wp._deferred_filed_file_values(args))
    if mark_filed:
        # Best-effort: a marker whose value matches no deferred record on the body
        # being written discharges nothing, and the writer would not learn that
        # until a duplicate follow-up appeared a phase later. The value must be a
        # `criterion:` line the predicate printed (already normalized); the note's
        # verbatim text is the natural slip. Breadcrumb only — never a mutation
        # failure, since the record set is PR-scoped and this writer is not.
        _filed_targets = {
            m.group(3) for m in _isolated_progress_markers(
                _progress_content_or_none(body) or '', _SCOPE_DECISION_RE)
            if m.group(2) == _SCOPE_DECISION_DEFERRED_KIND
        }
        _filed_texts = {t for t in (_unb64(b, 'scope-decision') for b in _filed_targets) if t}
        for _t in mark_filed:
            if _t not in _filed_texts:
                sys.stderr.write(
                    f"workpad.py: --mark-deferred-filed value {_t!r} matches no kind=deferred "
                    f"record on this workpad; the marker will discharge nothing — pass a "
                    f"`criterion:` line `deferred-presence` printed, verbatim\n"
                )
    deferred_filed_notes = [_render_deferred_filed(t) for t in mark_filed]
    # Suppress a note only when identical text is recorded by an inserted or existing
    # checkpoint row. A replayed key with different text does not cover the new note.
    _checkpoint_covered_texts = {text for _key, text in checkpoint_inserts + replace_writes}
    for _ckey, _ctext in checkpoint_reqs + replace_reqs:
        if f'{_ctext} {_checkpoint_marker(_ckey)}' in body:
            _checkpoint_covered_texts.add(_ctext)
    # --note-file payloads (issues #1813/#2076) are ordinary notes appended AFTER
    # the inline --note bullets, one per path in command-line order, mirroring the
    # --reflection/--reflection-file order. The reads are memoized (see
    # `_note_file_payloads`), so this reuses the text `_cmd_update_inner` already
    # read for buffering rather than re-reading it.
    _notes_in = list(args.note)
    if getattr(args, 'note_file', None):
        _notes_in.extend(wp._note_file_payloads(args))
    _notes = [n for n in _notes_in if n not in _checkpoint_covered_texts]
    # issue #1509: a review-coverage downgrade/override records its reason as an ordinary
    # ## Progress note alongside the (mutated) record row.
    progress_notes = _notes + review_coverage_auto_notes + scope_decision_notes + deferred_filed_notes + [
        f'{text} {_checkpoint_marker(key)}'
        for key, text in checkpoint_inserts + replace_writes
    ]
    progress_notes.extend(completion_plan.progress_rows)
    _producer_reserved_rows = set(completion_plan.progress_rows)
    # Mid-phase resume-point marker (issue #1876): a later record REPLACES the prior
    # one, so any existing resume-point row is stripped below before this is appended.
    if resume_point_payload:
        _rp_ck = _RESUME_POINT_MARKER_KEY_PREFIX + resume_point_payload
        _rp_row = f'mid-phase resume point recorded {_checkpoint_marker(_rp_ck)}'
        progress_notes.append(_rp_row)
        _producer_reserved_rows.add(_rp_row)
    # Resume-reuse records (issue #616): validated above; the prior row of each
    # family is stripped just before the append loop.
    if plan_inputs_digest:
        _pi_row = (f'Plan-inputs recorded (issue body {plan_inputs_digest[:12]}…) '
                   f'{_checkpoint_marker(_PLAN_INPUTS_KEY_PREFIX + plan_inputs_digest)}')
        progress_notes.append(_pi_row)
        _producer_reserved_rows.add(_pi_row)
    if reusable_review_payload:
        _rr_origin = ':'.join(filter(None, (
            os.environ.get('GITHUB_RUN_ID'),
            os.environ.get('GITHUB_RUN_ATTEMPT')))) or 'local'
        _rr_row = (
            f'reusable review recorded ({_rr_verdict}; head '
            f'{_rr_candidate["head"][:12]}, merge-base '
            f'{_rr_candidate["merge_base"][:12]}; origin {_rr_origin}) '
            + _checkpoint_marker(_REUSABLE_REVIEW_KEY_PREFIX + reusable_review_payload))
        progress_notes.append(_rr_row)
        _producer_reserved_rows.add(_rr_row)
    if adopted_review:
        progress_notes.append(
            'review reused from the reusable-review record '
            f"({adopted_review['verdict']}; head {adopted_review['head'][:12]}); "
            'head, merge-base and issue body match')
    progress_notes.extend(reuse_skip_notes)
    # One disclosure per distinct source: a Complete follow-up repeating a source whose
    # exact note `## Progress` already renders adds none.
    if _wv_note is not None:
        _wv_idx = _find_section(sections, 'Progress')
        if not _note_already_rendered(
                sections[_wv_idx][1] if _wv_idx is not None else None, _wv_note):
            progress_notes.append(_wv_note)
            _producer_reserved_rows.add(_wv_note)
    # Review-coverage record + dispositions (issue #1453): validated above; the prior
    # rows were stripped just before the append loop, mirroring the completion-evidence
    # marker's replace-rather-than-accumulate semantics.
    _review_coverage_rows: set[str] = set()
    if review_coverage_payload:
        _state = _render_review_coverage_state(
            dict(zip(_REVIEW_COVERAGE_AXES, review_coverage)))
        # issue #1510: surface the as-of anchor in the visible row (from the locals
        # composed above — no re-parse) so a human reader can tell a record that predates
        # a later standalone review from a current one.
        _head_disp = (_anchor_head if _anchor_head == _REVIEW_COVERAGE_ANCHOR_UNESTABLISHED
                      else _anchor_head[:12])
        _review_coverage_rows.add(
            f'review coverage recorded ({_state}; as of head {_head_disp} '
            f'at {_anchor_asof}) '
            f'{_review_coverage_marker(review_coverage_payload)}'
        )
    if roster_members:
        _review_coverage_rows.add(
            f'{_render_review_roster(roster_members)} '
            f'{_review_roster_marker(roster_members)}'
        )
    for _gap, _cause, _reason in review_dispositions:
        _review_coverage_rows.add(
            f'{_render_review_coverage_disposition(_gap, _reason)} '
            f'{_review_coverage_disposition_marker(_gap, _cause)}'
        )
    progress_notes.extend(sorted(_review_coverage_rows))
    _producer_reserved_rows |= _review_coverage_rows
    # Inherited required-artifact strip (issue #1347). Runs on BOTH resume arms —
    # it rides its own flag rather than the cloud-only `--checkpoint`/`--expect-*`
    # set the local arm drops — and BEFORE the note append below, so a row this
    # call writes is never stripped by the same call. An absent `## Progress` is a
    # no-op: there is nothing to strip, and the strip alone never fails the call.
    if strip_inherited:
        idx = _find_section(sections, 'Progress')
        if idx is not None:
            heading, content = sections[idx]
            # Strip inherited review coverage by its shared regex; variable payloads cannot
            # join the literal required-artifact key set.
            sections[idx] = (
                heading,
                _strip_marker_rows(
                    _strip_review_coverage_marker_rows(
                        _strip_required_artifact_checkpoint_rows(content)),
                    _ATTEMPT_CHECKPOINT_MARKER_RE),
            )
        # Warn about markers surviving outside the first Progress section: whole-body
        # readers could still credit them. Do not block resume hydration on that shape.
        _joined = _join_sections(preamble, sections)
        _rc_survivors = (
            ['review-coverage record']
            if _REVIEW_COVERAGE_MARKER_RE.search(_joined) else []
        ) + (
            ['review-coverage disposition']
            if _REVIEW_COVERAGE_DISPOSITION_MARKER_RE.search(_joined) else []
        ) + (
            ['review-roster enumeration']
            if _REVIEW_ROSTER_MARKER_RE.search(_joined) else []
        ) + (
            ['attempt-scoped checkpoint']
            if _ATTEMPT_CHECKPOINT_MARKER_RE.search(_joined) else []
        )
        _survivors = _rc_survivors + sorted(
            v for v in _REQUIRED_ARTIFACT_MARKERS
            if v in _join_sections(preamble, sections)
        )
        if _survivors:
            sys.stderr.write(
                "workpad.py update: WARNING: --strip-inherited-checkpoints left "
                f"declared marker(s) {', '.join(_survivors)} in the body, outside "
                "the '## Progress' section it rewrites (a duplicate, absent, or "
                "unrecognised section heading). The inherited record was NOT fully "
                "cleared; repair the workpad's section shape.\n"
            )

    # Consume the resume prior-status marker (issue #137) on its own flag, before the
    # note append below (so a row this call writes is never stripped) and independently
    # of `progress_notes` (so a note-less hydration still consumes it).
    if getattr(args, 'strip_prior_status_marker', False):
        idx = _find_section(sections, 'Progress')
        if idx is not None:
            heading, content = sections[idx]
            sections[idx] = (heading, _strip_prior_status_marker_rows(content))

    # Keep the strip outside the append guard so invalidation-only calls still clear old rows.
    if completion_plan.strip_all:
        idx = _find_section(sections, 'Progress')
        if idx is not None:
            heading, content = sections[idx]
            sections[idx] = (heading, _strip_all_completion_marker_rows(content))

    if progress_notes:
        idx = _find_section(sections, 'Progress')
        if idx is None:
            raise _UpdateError("section '## Progress' not found")
        heading, content = sections[idx]
        if replace_writes:
            _replaced = [_checkpoint_marker(k) for k, _t in replace_writes]
            content = ''.join(ln for ln in content.splitlines(keepends=True)
                              if not any(v in ln for v in _replaced))
        if resume_point_payload:
            content = _strip_resume_point_marker_rows(content)
        if record_plan_inputs:
            content = _strip_marker_rows(content, _PLAN_INPUTS_MARKER_RE)
        # A new review-coverage record supersedes an older reusable review, except
        # the adoption that re-stamps coverage from that very record.
        if review_coverage_payload and not adopt_review:
            content = _strip_marker_rows(content, _REUSABLE_REVIEW_MARKER_RE)
        if review_coverage_payload:
            # A fresh record REPLACES the prior one (and its now-stale dispositions),
            # so the reader's "exactly one record" contract holds across a re-recorded
            # Phase 3.3 exit.
            content = _strip_review_coverage_marker_rows(content)
        elif review_dispositions:
            content = _strip_review_coverage_disposition_rows(
                content, [g for g, _c, _r in review_dispositions])
        phase_label = _progress_phase_for_status(content, current_phase)
        for text in progress_notes:
            # `_producer_reserved_rows` holds exactly the rows the validated producers
            # above composed, so the chokepoint guard admits those and refuses a
            # marker arriving through any caller-supplied text (issue #321).
            content = _append_progress_note(
                content, text, now_time, phase_label,
                reserved_marker_ok=text in _producer_reserved_rows)
        sections[idx] = (heading, content)

    if args.reflection or args.reflection_file:
        idx = _find_reflection_section(sections)
        if idx is None:
            raise _UpdateError(f"section '## {_REFLECTION_HEADING}' not found")
        heading, content = sections[idx]
        # argparse always supplies reflection_kind (default=None), so reading it
        # directly makes a missing attribute a wiring regression that fails loud
        # rather than silently filing every bullet as a `note`. The `or _DEFAULT_REFLECTION_KIND` handles only the
        # legitimate flag-omitted None case.
        kind = args.reflection_kind or _DEFAULT_REFLECTION_KIND
        replay_kinds = getattr(args, 'replayed_reflection_kinds', None) or {}
        for bullet in args.reflection:
            content = _append_reflection(
                content, replay_kinds.get(bullet, kind), bullet)
        # Append memoized file reflections after inline ones, in path order.
        # Read failures abort before PATCH; buffering reuses the exact payloads/stdin read.
        for bullet in wp._reflection_file_payloads(args):
            content = _append_reflection(content, kind, bullet)
        sections[idx] = (heading, content)

    # Verification-evidence rows (issue #2131) are appended, never replacing a prior row.
    if verification_evidence_rows:
        idx = _find_reflection_section(sections)
        if idx is None:
            # An explicit call refuses (no PATCH); the CI rider's row only degrades to a
            # breadcrumb because --record-completion-evidence-ci's own contract does not
            # require the section — do not promote that degrade to a refusal.
            if getattr(args, 'record_verification_evidence', False):
                raise _UpdateError(
                    f"--record-verification-evidence: section '## {_REFLECTION_HEADING}' "
                    "not found, so the Verification evidence row cannot be recorded. "
                    "No PATCH was made."
                )
            sys.stderr.write(
                f"workpad.py: no '## {_REFLECTION_HEADING}' section — the CI reading's "
                "Verification evidence row was not appended (the completion-ci marker "
                "still recorded)\n"
            )
        else:
            heading, content = sections[idx]
            for row in verification_evidence_rows:
                content = _append_reflection(content, 'note', row)
            sections[idx] = (heading, content)

    # Every disposition emits fixed-kind dropped-failed friction, regardless of caller
    # reflection flags. Strip superseded dispositions' bullets before replacing them.
    if review_coverage_payload or review_dispositions or strip_inherited:
        idx = _find_reflection_section(sections)
        if idx is None:
            if review_dispositions:
                raise _UpdateError(
                    f"--review-coverage-disposition: section '## {_REFLECTION_HEADING}' "
                    "not found, so the disposition's friction reflection cannot be "
                    "recorded; refusing to record a disposition that would not route "
                    "to the retrospective. No PATCH was made."
                )
        else:
            heading, content = sections[idx]
            if review_coverage_payload or strip_inherited:
                content = _strip_review_coverage_reflection_bullets(content)
            else:
                # A dispositions-only write replaces only the bullets for the gaps it
                # re-states, mirroring its row-level strip.
                _restated = {
                    f'{_REVIEW_COVERAGE_REFLECTION_PREFIX}{g}:'
                    for g, _c, _r in review_dispositions
                }
                content = ''.join(
                    ln for ln in content.splitlines(keepends=True)
                    if not any(p in ln for p in _restated))
            for _gap, _cause, _reason in review_dispositions:
                content = _append_reflection(
                    content, 'dropped-failed',
                    f'{_REVIEW_COVERAGE_REFLECTION_PREFIX}{_gap}: {_reason}')
            sections[idx] = (heading, content)

    # Record the reproduce-first content classification (issue #449) as a
    # superseding `classification: ` Progress note — exactly one at all times.
    if args.record_classification:
        _require_arity(  # issue #1501
            '--record-classification', args.record_classification, 2,
            ('class', 'rationale'))
        cls, rationale = args.record_classification
        if cls not in _CLASSIFICATION_VALUES:
            raise _UpdateError(
                f"--record-classification: unknown class {cls!r}; expected one of "
                f"{', '.join(_CLASSIFICATION_VALUES)}"
            )
        # Empty-check the STRIPPED value (a whitespace-only rationale is empty), but
        # single-line-check the RAW value so a trailing newline is still rejected
        # rather than silently trimmed into acceptance.
        stripped_rationale = rationale.strip()
        if not stripped_rationale:
            raise _UpdateError(
                "--record-classification: a non-empty rationale is required (the "
                "note form is 'classification: <class> — <rationale>')"
            )
        if not _is_single_line(rationale):
            # A line boundary would split the note bullet (same hazard --rewrite-ac
            # guards against); reject before any PATCH so all-or-nothing holds.
            raise _UpdateError(
                "--record-classification: rationale must be a single line (a line "
                "boundary would split the note bullet). No PATCH was made."
            )
        idx = _find_section(sections, 'Progress')
        if idx is None:
            raise _UpdateError("section '## Progress' not found")
        heading, content = sections[idx]
        content = _remove_classification_notes(content)
        note_text = f'{_CLASSIFICATION_NOTE_PREFIX}{cls} — {stripped_rationale}'
        phase_label = _progress_phase_for_status(content, current_phase)
        content = _append_progress_note(content, note_text, now_time, phase_label)
        sections[idx] = (heading, content)

    # Gate Complete last against post-mutation sections, allowing same-call final ticks.
    # Use the shared glyph predicate; other statuses are ungated.
    if args.status and _status_glyph(args.status) == '🎉':
        unticked_plan = wp._terminal_complete_gate(sections, args)  # AC/evidence hard-fail raises here
        if unticked_plan:
            rows = '; '.join(t.strip() for t in unticked_plan)
            sys.stderr.write(
                "workpad.py update: warning: finalizing Status: Complete with "
                f"{len(unticked_plan)} unticked ## Plan row(s) — a genuinely "
                "dropped/superseded step may honestly stay unticked, but verify: "
                f"{rows}\n"
            )

    body = _join_sections(preamble, sections)
    # Bind the finished body, or a pending record this call adds stays unbound.
    bound = 0
    if bind_pr is not None:
        body, bound = _bind_scope_decisions(body, bind_pr)
    _check_body_within_limit(_byte_len(body))
    # Announce only after every raising validation has passed.
    _announce_scope_binding(bound, bind_pr)
    if _did_repair:
        _announce_progress_repair()
    return body
