#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Daniel Radman
# SPDX-License-Identifier: MIT
"""PRFlow's stateless workpad CLI for /implement.

Reads live GitHub state through gh and the repo-root .prflow/config.json.
One marker-tagged comment is canonical per issue; concurrent create races remain.
Use --help and update --help for the CLI surface.

Update re-fetches before mutation. Structural failures prevent PATCH; volatile
tick misses still persist other mutations and echo the body for re-resolution.
The final stderr outcome pairs observed persistence with a safe retry remedy."""

import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from typing import NamedTuple

if sys.version_info < (3, 11):  # fail fast, before any PEP 604 annotation is evaluated below
    sys.stderr.write(
        "prflow: Python 3.11+ required (found {}.{}.{}). This helper requires"
        " features of Python 3.11+. Install Python 3.11+; on Windows/Git-Bash"
        " run scripts/provision-python3-shim.sh --apply.\n".format(*sys.version_info[:3])
    )
    sys.exit(1)

# Resolve .prflow/ through the sibling lib; standalone copies keep canonical defaults.
try:
    # `__file__` is absent when this module is read and exec'd rather than imported
    # (the #343 gate exercise does exactly that), so the path insert degrades with the
    # import instead of raising ahead of a gate that must fail fast.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
    # Nested-repository detection (issue #12): a resolved root with no .prflow/ under
    # an ancestor that has one reads built-in defaults while looking configured.
    from ancestor_config import warn_ancestor_config as _warn_ancestor_config
    from state_dir import resolve_state_dir as _resolve_state_dir
except Exception:  # pragma: no cover - partial-copy / exec'd-source arm
    def _resolve_state_dir(repo_root):
        return str(Path(repo_root) / ".prflow")

    def _warn_ancestor_config(repo_root, reader, remedy="", stream=None):
        return None

# Share AC parsing with parse-acs.py, in-process for Windows.
# Keep imports below the Python-version gate and optional: status/id/update run
# without this sibling. AC operations fail through _require_section_parse when it
# is absent. Explicit sys.path also supports importlib.
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from section_parse import (
        extract_section,
        is_post_merge_tagged,
        normalize_criterion,
        parse_checkboxes,
        render_line,
    )
    _SECTION_PARSE_IMPORT_ERROR = None
except ImportError as _e:      # standalone deployment
    _SECTION_PARSE_IMPORT_ERROR = str(_e)

# Refreshed-token env for gh calls on native Windows (see gh_fresh_env.py).
# Optional for standalone deployments; without it, gh inherits the ambient token.
try:
    from gh_fresh_env import fresh_gh_env
except ImportError:
    def fresh_gh_env(env=None, os_name=None):
        return env

# The body model, the CLI surface and the update planner ship beside this file and are
# required: a copy without them fails here. Every body-model name is re-exported, so
# `workpad.<name>` keeps resolving for callers and tests.
from workpad_body import (  # noqa: F401
    _AC_GATE_ROW,
    _AC_PENDING_PLACEHOLDER,
    _ATTEMPT_CHECKPOINT_KEY_PREFIX,
    _ATTEMPT_CHECKPOINT_MARKER_RE,
    _BACKSTOP_EXCLUDED_PHASES,
    _BACKSTOP_PROGRESS_PHASES,
    _BRANCH_RE,
    _CHECKBOX_ROW_RE,
    _CHECKPOINT_KEY_RE,
    _CI_PAYLOAD_INFLATE_LIMIT,
    _CLASSIFICATION_NOTE_PREFIX,
    _CLASSIFICATION_NOTE_RE,
    _CLASSIFICATION_VALUES,
    _COMMENT_BYTE_LIMIT,
    _COMPACT_ACCOUNTING_RESERVE,
    _COMPACT_BULLET_RE,
    _COMPACT_CHECKBOX_RE,
    _COMPACT_LOW_WATER_BYTES,
    _COMPACT_OVERFLOW_MARKER,
    _COMPACT_TARGET_BYTES,
    _COMPLETION_CI_MARKER_KEY_PREFIX,
    _COMPLETION_CI_MARKER_RE,
    _COMPLETION_CLOUD_CI_MARKER_KEY_PREFIX,
    _COMPLETION_CLOUD_CI_MARKER_RE,
    _COMPLETION_FLIGHT_KEY_RE,
    _COMPLETION_MARKER_KEY_PREFIX,
    _COMPLETION_MARKER_RE,
    _CRLF_RUN_RE,
    _DEFAULT_REFLECTION_KIND,
    _DEFAULT_WORKPAD_MARKER,
    _DEFERRED_FILED_RE,
    _EXTENSION_ROWS,
    _LAST_UPDATED_RE,
    _LEADING_MARKER_RE,
    _LEADING_MARKER_SCAN,
    _MANAGED_LABEL_COLORS,
    _MANAGED_STATUS_LABELS,
    _MARKER_NS_CURRENT,
    _MARKER_NS_RE,
    _NOTE_BYTE_BUDGET,
    _PLAN_INPUTS_KEY_PREFIX,
    _PLAN_INPUTS_MARKER_RE,
    _POST_MERGE_MARKER,
    _PR_RE,
    _PRIOR_STATUS_MARKER_KEY_PREFIX,
    _PRIOR_STATUS_MARKER_RE,
    _PROGRESS_BULLET_PREFIX_RE,
    _PROGRESS_BULLET_RE,
    _PROGRESS_PHASES,
    _REFLECTION_HEADING,
    _REFLECTION_KINDS,
    _REFLECTION_SUBSECTIONS,
    _REPLAY_CONTEXT_ARGS,
    _REPRODUCTION_ROW,
    _REPRODUCTION_ROW_SUBSTR,
    _REPRODUCTION_ROW_TEXT,
    _REQUIRED_ARTIFACT_CHECKPOINT_KEYS,
    _REQUIRED_ARTIFACT_MARKERS,
    _REQUIRED_ARTIFACTS,
    _RESERVED_CHECKPOINT_KEY_PREFIXES,
    _RESERVED_CHECKPOINT_MARKER_SCREENS,
    _RESUME_POINT_MARKER_KEY_PREFIX,
    _RESUME_POINT_MARKER_RE,
    _REUSABLE_REVIEW_CHECKLISTS,
    _REUSABLE_REVIEW_KEY_PREFIX,
    _REUSABLE_REVIEW_MARKER_RE,
    _REUSABLE_REVIEW_VERDICTS,
    _REVIEW_AND_FIX_ROW,
    _REVIEW_BLOCK_ROWS,
    _REVIEW_BLUEPRINT_SECTION,
    _REVIEW_COVERAGE_ANCHOR_ASOF_RE,
    _REVIEW_COVERAGE_ANCHOR_FIELDS,
    _REVIEW_COVERAGE_ANCHOR_HEAD_RE,
    _REVIEW_COVERAGE_ANCHOR_UNESTABLISHED,
    _REVIEW_COVERAGE_AXES,
    _REVIEW_COVERAGE_AXIS_GAP,
    _REVIEW_COVERAGE_AXIS_SPECS,
    _REVIEW_COVERAGE_BOILERPLATE,
    _REVIEW_COVERAGE_CAUSE_CLASSES,
    _REVIEW_COVERAGE_CLEAN,
    _REVIEW_COVERAGE_CONFIG_ONLY_EXTS,
    _REVIEW_COVERAGE_DISPOSITION_KEY_PREFIX,
    _REVIEW_COVERAGE_DISPOSITION_MARKER_RE,
    _REVIEW_COVERAGE_DUPLICATE_DISPOSITION,
    _REVIEW_COVERAGE_GAPS,
    _REVIEW_COVERAGE_KEY_PREFIX,
    _REVIEW_COVERAGE_MARKER_RE,
    _REVIEW_COVERAGE_REASON_MIN_LEN,
    _REVIEW_COVERAGE_REFLECTION_PREFIX,
    _REVIEW_COVERAGE_REFLECTION_PREFIX_SUPERSEDED,
    _REVIEW_COVERAGE_SMALL_DIFF_FILE_CEILING,
    _REVIEW_COVERAGE_SMALL_DIFF_LINE_CEILING,
    _REVIEW_COVERAGE_VOCABULARY,
    _REVIEW_FINDINGS_PLACEHOLDER,
    _REVIEW_FINDINGS_SECTION,
    _REVIEW_FIX_ITERATION_RE,
    _REVIEW_PROGRESS_ROWS,
    _REVIEW_ROSTER_DUPLICATE,
    _REVIEW_ROSTER_KEY_PREFIX,
    _REVIEW_ROSTER_MARKER_RE,
    _REVIEW_ROSTER_UNDECODABLE,
    _REVIEW_ROSTER_UNDECODABLE_TAIL,
    _REVIEW_WAIVED_KEY,
    _REVIEW_WAIVED_KEY_PREFIX,
    _ROSTER_MEMBER_PREFIX,
    _ROSTER_MEMBER_STATUSES,
    _RUN_RE,
    _SCOPE_DECISION_DEFERRED_KIND,
    _SCOPE_DECISION_KINDS,
    _SCOPE_DECISION_PENDING_PR,
    _SCOPE_DECISION_RE,
    _SECTION_RE,
    _SHA40_RE,
    _SHA256_HEX_RE,
    _SHADOW_ALWAYS_ON_MEMBERS,
    _SHADOW_GATED_MEMBERS,
    _SHADOW_ROSTER_MEMBERS,
    _STATUS_CLASS_TO_LABEL,
    _STATUS_GLYPHS,
    _STATUS_LABEL_COMPLETE,
    _STATUS_LABEL_IMPLEMENTING,
    _STATUS_LABEL_STUCK,
    _STATUS_RE,
    _STATUS_TO_PROGRESS_PHASE,
    _STATUS_VALUE_RE,
    _SUBSECTION_HEADING_ORDER,
    _SUBSECTION_HEADING_RE,
    _SUBSECTION_HEADINGS,
    _TERMINAL_STATUS_CLASS_BY_GLYPH,
    _TICK_ARGS,
    _TOP_LEVEL_CHECKBOX_RE,
    _VERIFICATION_EVIDENCE_AGGREGATE_TOKENS,
    _VERIFICATION_EVIDENCE_HEAD_UNESTABLISHED,
    _VERIFICATION_EVIDENCE_PREFIX,
    _VERIFICATION_FLIGHT_DIRNAME,
    _announce_progress_repair,
    _announce_scope_binding,
    _append_progress_note,
    _append_reflection,
    _apply_section_ticks,
    _b64,
    _bind_scope_decisions,
    _bound_deferred_records,
    _byte_len,
    _canonicalize_body,
    _carried_tick_key,
    _carry_forward_ticks,
    _check_body_within_limit,
    _check_note_within_budget,
    _checkpoint_marker,
    _compact_accounting_note,
    _compact_bullets_in,
    _compact_ceiling,
    _compact_heading_hits,
    _compact_indent,
    _compact_is_protected,
    _compact_notes_region,
    _compact_plan,
    _compact_progress_region,
    _compact_section_bounds,
    _compact_status_line,
    _completion_ci_marker_payloads,
    _completion_cloud_ci_marker_payloads,
    _completion_marker_keys,
    _compose_overflow_append,
    _compose_overflow_comment,
    _decode_ci_payload,
    _decode_resume_point,
    _decode_roster_payload,
    _decode_scope_payload,
    _decode_utf8,
    _deferred_reflection_texts,
    _encode_ci_payload,
    _encode_resume_point,
    _encode_reuse_roster,
    _ends_with_post_merge,
    _extension_row_verdict,
    _extension_rows_block,
    _filed_criteria,
    _find_checkbox_row,
    _find_reflection_section,
    _find_section,
    _has_non_checkpoint_mutation,
    _insert_into_findings,
    _insert_reflection_bullet,
    _insert_section_after,
    _insert_section_at_head,
    _is_recognized_status_word,
    _is_satisfied_tick_replay,
    _is_single_line,
    _isolated_progress_markers,
    _join_preserving_newline,
    _join_sections,
    _leading_markers,
    _managed_progress_rows,
    _merge_leading_markers,
    _net_adds_post_merge,
    _NoOpReplay,
    _normalize_roster_member,
    _note_already_rendered,
    _pair_appends_post_merge,
    _parse_numstat_counts,
    _parse_reflection_blocks,
    _parse_reusable_review_payload,
    _parse_review_coverage_anchor,
    _parse_review_coverage_payload,
    _parse_scope_decisions,
    _place_bullet_in_blocks,
    _plan_checkpoints,
    _post_merge_flags,
    _prior_status_marker_payloads,
    _progress_content_or_none,
    _progress_phase_for_status,
    _ProgressStructureError,
    _recognized_status_vocabulary,
    _reconcile_extension_rows,
    _reconcile_reproduction_row,
    _reflection_already_rendered,
    _remove_classification_notes,
    _render_deferred_filed,
    _render_note,
    _render_reflection_blocks,
    _render_review_coverage_disposition,
    _render_review_coverage_state,
    _render_review_roster,
    _repair_missing_progress_section,
    _report_failed_ticks,
    _require_arity,
    _required_artifact_verdict,
    _reserved_checkpoint_marker_owner,
    _reserved_marker_error,
    _resume_point_marker_payloads,
    _reuse_record,
    _review_block_block,
    _review_coverage_dispatch_uncorroborated,
    _review_coverage_disposition_cause_rejection,
    _review_coverage_disposition_marker,
    _review_coverage_disposition_reason_re,
    _review_coverage_dispositions,
    _review_coverage_gaps,
    _review_coverage_incoherence,
    _review_coverage_marker,
    _review_coverage_marker_rows,
    _review_coverage_payloads,
    _review_coverage_profile_disproof,
    _review_coverage_reason_rejection,
    _review_coverage_roster_facts,
    _review_coverage_verdict,
    _review_roster_incoherence,
    _review_roster_marker,
    _review_roster_members,
    _rewrap_details,
    _rewrite_checkbox,
    _set_or_insert_header,
    _set_section_content,
    _single_reflection_content,
    _single_section_content,
    _split_details,
    _split_sections,
    _status_class,
    _status_glyph,
    _status_key,
    _status_value_from_body,
    _status_word_from_body,
    _strip_all_completion_marker_rows,
    _strip_completion_ci_marker_rows,
    _strip_completion_cloud_ci_marker_rows,
    _strip_completion_marker_rows,
    _strip_marker_rows,
    _strip_prior_status_marker_rows,
    _strip_required_artifact_checkpoint_rows,
    _strip_resume_point_marker_rows,
    _strip_review_coverage_disposition_rows,
    _strip_review_coverage_marker_rows,
    _strip_review_coverage_reflection_bullets,
    _strip_status_glyph,
    _tick_checkbox,
    _tick_checkbox_by_index,
    _tick_top_level_progress_phases,
    _TickMatchError,
    _unb64,
    _unticked_review_rows,
    _unticked_rows,
    _update_headroom_line,
    _UpdateError,
    _validate_review_coverage_axis_specs,
    _validate_scope_decision_pr,
    _validate_verification_evidence,
    _verification_evidence_row,
    _warn_empty_scope_payload,
    _whole_body_deferred_count,
)
from workpad_cli import build_parser
from workpad_update import apply_mutations


def _require_section_parse(cmd: str) -> None:
    """Fail closed, with a specific breadcrumb, on the surfaces that need the
    shared parsing module when it was not deployed beside this file."""
    if _SECTION_PARSE_IMPORT_ERROR is None:
        return
    sys.stderr.write(
        f"workpad.py {cmd}: the shared parsing module scripts/section_parse.py "
        f"could not be imported ({_SECTION_PARSE_IMPORT_ERROR}); it must be "
        f"deployed alongside workpad.py. Refusing rather than guessing at the "
        f"acceptance-criteria section's shape.\n"
    )
    sys.exit(3)


# The gh binary to shell out to. `DEVFLOW_GH` (the documented override the shell
# helpers resolve via lib/resolve-gh.sh) wins when set and non-empty; otherwise
# bare `gh`. Read once at import so every subprocess call uses the same binary.
GH = os.environ.get("DEVFLOW_GH") or "gh"


def _force_utf8_streams():
    """Set CLI streams to UTF-8/LF without mutating an importer's streams.
    Tolerate streams without reconfigure; native Windows defaults are unsuitable."""
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", newline="\n")
        except (AttributeError, TypeError, ValueError, OSError):
            pass


def _run(cmd, *, stdout=subprocess.PIPE, stdin=None):
    # `encoding="utf-8"` pins both directions of the gh pipe: DECODING gh's
    # output (issue/comment bodies, titles — routinely non-ASCII) and ENCODING
    # any stdin, so neither raises under a non-UTF-8 ambient codec. Implies text
    # mode, so `text=True` is dropped (passing both is redundant/conflicting).
    return subprocess.run(
        cmd, check=True, stdin=stdin, stdout=stdout,
        stderr=subprocess.PIPE, encoding="utf-8", env=fresh_gh_env(),
    )


_UPDATE_REMEDY_BY_OUTCOME = {
    'landed': 'none',
    'replay': 'none',
    'landed-partial-ticks': 'retick-named-rows',
    'landed-status-unverified': 'reset-status',
    'landed-partial-ticks-status-unverified': 'retick-and-reset-status',
    'not-persisted': 'reissue-call',
    'precondition-mismatch': 're-resolve-state',
}


_UPDATE_OUTCOME_EMITTED = False

# Do not key the fallback outcome on the exit code instead of this flag: an
# unmapped code then reports `not-persisted` over a landed write, and that
# remedy re-sends the call, double-writing the append-only notes.
_UPDATE_PATCH_LANDED = False

# The one exit code that names its own outcome: both precondition guards refuse
# before any mutation. Every other code is resolved from `_UPDATE_PATCH_LANDED`.
_UPDATE_UNSELECTED_OUTCOME = {4: 'precondition-mismatch'}


def _emit_update_outcome(outcome):
    """Emit the mapped outcome/remedy as the last stderr line.
    Unknown outcomes raise rather than inventing a retry remedy."""
    global _UPDATE_OUTCOME_EMITTED
    _UPDATE_OUTCOME_EMITTED = True
    sys.stderr.write(
        f"workpad.py update: outcome={outcome} "
        f"remedy={_UPDATE_REMEDY_BY_OUTCOME[outcome]}\n"
    )


def _update_fallback_outcome(exit_code=None):
    """Resolve from observed persistence: a post-PATCH failure must not invite replay."""
    if exit_code in _UPDATE_UNSELECTED_OUTCOME:
        return _UPDATE_UNSELECTED_OUTCOME[exit_code]
    return 'landed-status-unverified' if _UPDATE_PATCH_LANDED else 'not-persisted'


def cmd_update(args):
    """Emit an outcome even for post-PATCH exceptions, then preserve the original exit."""
    global _UPDATE_OUTCOME_EMITTED, _UPDATE_PATCH_LANDED
    _UPDATE_OUTCOME_EMITTED = False
    _UPDATE_PATCH_LANDED = False
    try:
        _cmd_update_inner(args)
    except SystemExit as e:
        if not _UPDATE_OUTCOME_EMITTED:
            _emit_update_outcome(_update_fallback_outcome(e.code))
        raise
    except BaseException:
        if not _UPDATE_OUTCOME_EMITTED:
            _emit_update_outcome(_update_fallback_outcome())
        raise
    if not _UPDATE_OUTCOME_EMITTED:
        _emit_update_outcome(_update_fallback_outcome())


def _fail(prefix, exc, code=1):
    # Callers use code=3 to distinguish read/auth failures from unusable content.
    # _gh_error_detail handles missing, bytes and string stderr consistently.
    sys.stderr.write(f"workpad.py {prefix}: {_gh_error_detail(exc)}\n")
    sys.exit(code)


def _gh_error_detail(e) -> str:
    """The most specific text a failed gh call carries: its stderr when the
    subprocess left one, else the exception's own message."""
    detail = getattr(e, 'stderr', None) if isinstance(
        e, subprocess.CalledProcessError) else None
    if isinstance(detail, bytes):
        detail = detail.decode('utf-8', 'replace')
    return (detail.strip() if isinstance(detail, str) else '') or str(e)


def _repo_root():
    # Anchor default config to the nearest git root, falling back to cwd.
    try:
        r = _run(['git', 'rev-parse', '--show-toplevel'])
    except (subprocess.CalledProcessError, OSError):
        return None
    root = r.stdout.strip()
    return root or None


def _git_root_error_suffix():
    # Report git's actual failure: unresolved root does not prove "outside a repo".
    try:
        r = subprocess.run(
            ['git', 'rev-parse', '--show-toplevel'],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, encoding='utf-8',
        )
        err = (r.stderr or '').strip() if r.returncode != 0 else ''
    except OSError as e:
        err = str(e)
    except Exception:
        err = ''
    return f" (git: {err})" if err else ""


def _repo_full(api_fail_code=1):
    # Never send a set GH_REPO to `gh repo view`: it ignores the variable and
    # answers for the cwd remotes, so the workpad lands in the wrong repository.
    if os.environ.get('GH_REPO'):
        cmd = [GH, 'api', 'repos/{owner}/{repo}', '-q', '.full_name']
    else:
        cmd = [GH, 'repo', 'view', '--json', 'nameWithOwner', '-q', '.nameWithOwner']
    try:
        r = _run(cmd)
    except (subprocess.CalledProcessError, OSError) as e:
        _fail('repo lookup', e, code=api_fail_code)
    return r.stdout.strip()


def _workpad_marker(explicit=None):
    # Precedence: CLI marker, environment, config, default.
    # Prefer --marker: the cloud matcher requires the script path as command prefix.
    override = (explicit or '').strip() or os.environ.get('DEVFLOW_WORKPAD_MARKER', '').strip()
    if override:
        return override
    # Read config in-process for Windows, anchored like scripts/config-get.sh.
    # Missing root config is normal; ancestor_config warns about a nested repo
    # whose nearest git root hides an ancestor's configuration.
    _root = _repo_root()
    if _root is not None:
        _warn_ancestor_config(_root, 'workpad.py',
                              'pass --marker or set DEVFLOW_WORKPAD_MARKER')
        config_file = Path(_resolve_state_dir(_root)) / 'config.json'
    else:
        cwd = Path.cwd()
        config_file = Path(_resolve_state_dir(str(cwd))) / 'config.json'
        # Warn only when neither git root nor .prflow/ resolves; include git's stderr.
        # A root without config is the normal, silent unconfigured case.
        if not (cwd / '.prflow').is_dir():
            sys.stderr.write(
                f"workpad.py: could not resolve a git repo root"
                f"{_git_root_error_suffix()} and no .prflow/ at {str(cwd)!r}; "
                f"falling back to default marker\n"
            )
    try:
        with config_file.open(encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        # Absent config (or an absent .prflow/ dir) is the normal
        # unconfigured case — silent, unlike the breadcrumbed failures below.
        return _DEFAULT_WORKPAD_MARKER
    except (OSError, ValueError, RecursionError) as e:
        # ValueError includes malformed JSON and invalid UTF-8 (e.g. PowerShell UTF-16).
        # Warn when a present config is unreadable before falling back to the default.
        sys.stderr.write(
            f"workpad.py: could not read {str(config_file)!r} ({e}); "
            f"falling back to default marker\n"
        )
        return _DEFAULT_WORKPAD_MARKER
    devflow = data.get('prflow') if isinstance(data, dict) else None
    if not isinstance(devflow, dict) or 'workpad_marker' not in devflow:
        return _DEFAULT_WORKPAD_MARKER
    value = devflow['workpad_marker']
    # A non-string or blank value is "not configured" — never coerce a
    # misconfigured type into a garbage marker stamped into a comment — but a
    # PRESENT-and-invalid key gets a breadcrumb: silently defaulting would be
    # indistinguishable from "nothing configured", the same masked-fallback
    # class the malformed-JSON branch above breadcrumbs.
    if isinstance(value, str) and value.strip():
        return value.strip()
    sys.stderr.write(
        f"workpad.py: ignoring non-string or blank prflow.workpad_marker in "
        f"{str(config_file)!r}; falling back to default marker\n"
    )
    return _DEFAULT_WORKPAD_MARKER


def _stage_body_bytes(text, into_dir=None):
    """Stage UTF-8 bytes in a temp file; the caller unlinks it.
    Binary writes avoid Windows newline expansion. Set into_dir to the destination
    directory when the caller needs a same-filesystem atomic rename."""
    # Encode BEFORE creating the temp file: a UnicodeEncodeError (a lone surrogate) must
    # raise before the delete=False file exists, or it would leak that file uncaught.
    data = text.encode('utf-8')
    tf = tempfile.NamedTemporaryFile('wb', suffix='.md', delete=False, dir=into_dir)
    staged = Path(tf.name)
    try:
        with tf:
            tf.write(data)
    except OSError:
        staged.unlink(missing_ok=True)
        raise
    return staged


def _find_workpad_comment(cmd, repo, issue, marker, api_fail_code=1,
                          collect_all=False):
    """Scan paginated comments for the first marker match, or None on clean absence.
    With collect_all, return every match for duplicate/overflow detection.
    API, parse, and page-shape failures exit with api_fail_code; they are not absence."""
    page = 1
    matches = []
    while True:
        try:
            r = _run([
                GH, 'api',
                (f'/repos/{repo}/issues/{issue}/comments'
                f'?page={page}&per_page=100'),
            ])
        except (subprocess.CalledProcessError, OSError) as e:
            _fail(cmd, e, code=api_fail_code)
        try:
            items = json.loads(r.stdout)
        except json.JSONDecodeError as e:
            _fail(cmd, f"could not parse gh comments response: {e}", code=api_fail_code)
        # Wrong-shaped rc-0 JSON (including error envelopes) is an API failure, not absence.
        if not isinstance(items, list):
            _fail(
                cmd,
                f"gh comments response was not a JSON array "
                f"(got {type(items).__name__}): {str(items)[:200]}",
                code=api_fail_code,
            )
        for c in items:
            # Canonicalize before the marker test AND before returning, so every
            # consumer of the returned comment reads an LF-only body (issue #349).
            c['body'] = _canonicalize_body(c.get('body') or '')
            if c['body'].startswith(marker):
                if not collect_all:
                    return c
                matches.append(c)
        if len(items) < 100:
            return matches if collect_all else None
        page += 1


def cmd_id(args):
    marker = _workpad_marker(args.marker)
    c = _find_workpad_comment('id', _repo_full(), args.issue, marker)
    if c is not None:
        print(c['id'])
        return
    # Clean absence is exit 2 with empty stderr; failed scans must not invite create.
    sys.exit(2)


def _comment_body(repo, comment_id):
    """The live body of one comment. Raises; each caller picks its own arm."""
    return _run([
        GH, 'api',
        f'/repos/{repo}/issues/comments/{comment_id}',
        '--jq', '.body',
    ]).stdout


def _comment_body_established(repo, comment_id):
    """Return (body, established) from the raw comment object.
    Require a string body key: --jq .body conflates a missing key with literal "null".
    Transport failures raise; invalid object/body shapes return established=False."""
    out = _run([
        GH, 'api',
        f'/repos/{repo}/issues/comments/{comment_id}',
    ]).stdout
    try:
        obj = json.loads(out)
    except ValueError:
        return '', False
    if not isinstance(obj, dict) or not isinstance(obj.get('body'), str):
        return '', False
    return _canonicalize_body(obj['body']), True


def cmd_body(args):
    issue = args.issue
    comment_id = args.comment_id
    # The operand errors below exit 1, because with --issue this function's exit 2
    # means an absent workpad. argparse's own usage errors still exit 2.
    if issue is not None and comment_id is not None:
        sys.stderr.write(
            "workpad.py body: pass either a positional comment id or --issue <n>, "
            "not both\n")
        sys.exit(1)
    if issue is None and comment_id is None:
        sys.stderr.write(
            "workpad.py body: no operand — pass a positional comment id, or "
            "--issue <n> to address the workpad by issue number\n")
        sys.exit(1)
    if issue is not None:
        if not (issue.isascii() and issue.isdigit()):
            sys.stderr.write(
                f"workpad.py body: --issue value must be a non-empty decimal "
                f"issue number (got {issue!r})\n")
            sys.exit(1)
        # Same marker scan `id`/`status` run; the scan result already carries the
        # full body, so no second fetch. Adopt status's exit vocabulary via
        # api_fail_code=3: exit 3 on a read failure, exit 2 on a clean-absent scan.
        marker = _workpad_marker(args.marker)
        c = _find_workpad_comment(
            'body', _repo_full(api_fail_code=3), issue, marker, api_fail_code=3)
        if c is None:
            sys.exit(2)
        sys.stdout.write(c.get('body') or '')
        return
    repo = _repo_full()
    try:
        out = _comment_body(repo, comment_id)
    except (subprocess.CalledProcessError, OSError) as e:
        # The positional arm cannot tell a wrong-operand 404 (an issue number in
        # the comment-id slot) from a transport/auth failure on a valid id, so it
        # documents the operand rather than diagnosing — the existing _fail detail
        # still follows (issue #2040/#2006).
        sys.stderr.write(
            "workpad.py body: the positional operand is read as a comment id; to "
            "read a workpad by issue number use: body --issue <n>\n")
        _fail('body', e)
    sys.stdout.write(out)


# Intake snapshots use a fixed scratch home and mirror preflight's symlink model.

def _snapshot_scratch_dir(root):
    return os.path.join(root, ".prflow", "tmp")


def _snapshot_issue_folder(root, issue):
    return os.path.join(_snapshot_scratch_dir(root), "implement", issue)


def _snapshot_symlink_offender(root, folder):
    """The first symlinked intermediate directory between .prflow/tmp and `folder`'s
    own components, or None — a symlinked component would let the write land OUTSIDE
    the .prflow/tmp scope. Mirrors preflight.py's `_scratch_symlink_offender`; the
    trusted .prflow/tmp boundary itself is not checked."""
    boundary = _snapshot_scratch_dir(root)
    parts = [p for p in os.path.relpath(folder, boundary).split(os.sep)
             if p not in ("", os.curdir)]
    prefix = boundary
    for part in parts:
        prefix = os.path.join(prefix, part)
        if os.path.islink(prefix):
            return prefix
    return None


def _snapshot_place(staged, dest):
    """Atomically move the staged temp file onto `dest` (same-filesystem rename, so a
    killed process never leaves a partial file under the destination name). A seam so
    a test can inject a placement failure."""
    os.replace(staged, dest)


def _snapshot_read_back(dest):
    """Read the persisted bytes back for the equality check. A seam so a test can
    simulate an on-disk / read divergence from the bytes just written."""
    return Path(dest).read_bytes()


def _snapshot_fail(msg, code):
    # Delegate to the shared module-level exit helper so the two stderr-breadcrumb
    # surfaces of workpad.py cannot drift in format; _fail renders a plain-string
    # `msg` as `workpad.py export-snapshot: <msg>` and exits `code` identically.
    _fail('export-snapshot', msg, code)


def cmd_export_snapshot(args):
    """Export and verify canonical workpad bytes, then print a JSON receipt.
    Exit 2: absent source; 3: read failure; 4: destination/write refusal;
    5: identity mismatch; 6: read-back mismatch. No failure emits a receipt."""
    issue = str(args.issue)
    marker = _workpad_marker(args.marker)
    repo = _repo_full(api_fail_code=3)
    # Same marker scan `body --issue` runs; a gh/parse failure exits 3 from inside,
    # and the returned body is already `_canonicalize_body`-normalized.
    c = _find_workpad_comment('export-snapshot', repo, issue, marker, api_fail_code=3)
    if c is None:
        _snapshot_fail(
            f"no workpad comment on issue #{issue} (marker scan clean-absent); "
            f"nothing to snapshot", 2)
    if 'id' not in c:
        # Both the identity guard and the receipt read c['id']; a matched comment
        # object with no 'id' is a malformed comments response, so refuse via the
        # documented read-failure code rather than let KeyError escape as the
        # undocumented exit-1 traceback the "any non-zero exit == unavailable
        # snapshot" contract forbids.
        _snapshot_fail(
            f"workpad comment on issue #{issue} carries no id field (malformed "
            f"comments response); cannot snapshot", 3)
    # Identity guard BEFORE any write: refuse a comment the caller did not adopt.
    if (args.expect_comment_id is not None
            and str(c['id']) != str(args.expect_comment_id)):
        _snapshot_fail(
            f"resolved workpad comment id {c['id']} does not match "
            f"--expect-comment-id {args.expect_comment_id}; refusing to snapshot a "
            f"different comment", 5)
    # Destination validation BEFORE any write.
    root = _repo_root()
    if not root:
        _snapshot_fail("repository root unavailable; cannot bind the snapshot "
                       "destination to the current checkout", 4)
    dest = os.path.abspath(args.out)
    candidates = (
        os.path.normpath(os.path.join(
            _snapshot_scratch_dir(root), f"intake-workpad-{issue}.md")),
        os.path.normpath(os.path.join(
            _snapshot_issue_folder(root, issue), f"intake-workpad-{issue}.md")),
    )
    if dest not in candidates:  # dest is os.path.abspath'd, already normalized
        _snapshot_fail(
            f"--out {args.out!r} is not the issue-owned intake-workpad-{issue}.md "
            f"under the scratch home (.prflow/tmp/ or "
            f".prflow/tmp/implement/{issue}/); refusing", 4)
    offender = _snapshot_symlink_offender(root, os.path.dirname(dest))
    if offender is not None:
        _snapshot_fail(
            f"refusing a symlinked scratch component {offender}; not writing outside "
            f"the .prflow/tmp scope", 4)
    dest_dir = os.path.dirname(dest)
    if not os.path.isdir(dest_dir):
        _snapshot_fail(
            f"destination directory {dest_dir} does not exist; the caller owns scratch "
            f"creation, export does not mkdir", 4)
    # Stage beside the destination for atomic rename; encoding/write failures exit 4.
    try:
        staged = _stage_body_bytes(c['body'], into_dir=dest_dir)
    except (UnicodeError, OSError) as e:
        _snapshot_fail(
            f"could not stage the workpad snapshot for {dest}: {e}", 4)
    try:
        _snapshot_place(staged, dest)
    except OSError as e:
        Path(staged).unlink(missing_ok=True)
        _snapshot_fail(f"could not place the staged snapshot at {dest}: {e}", 4)
    # Remove the placed file on either read-back failure so a non-zero exit never
    # leaves an unverified snapshot the caller could mistake for a verified one
    # (the no-receipt-means-no-file invariant the write-failure arm already keeps).
    try:
        saved = _snapshot_read_back(dest)
    except OSError as e:
        Path(dest).unlink(missing_ok=True)
        _snapshot_fail(
            f"could not read the snapshot back from {dest} for verification: {e}", 6)
    if saved != c['body'].encode('utf-8'):
        Path(dest).unlink(missing_ok=True)
        _snapshot_fail(
            f"read-back verification failed: the persisted bytes at {dest} differ "
            f"from the canonical workpad body; not reporting a snapshot", 6)
    # Only after read-back equality: emit the compact receipt. `bytes`/`sha256`
    # attest to the bytes actually on disk (read back), not the pre-write buffer.
    receipt = {
        "repo": repo,
        "issue": args.issue,
        "comment_id": c['id'],
        "updated_at": c.get('updated_at'),
        "path": dest,
        "bytes": len(saved),
        "sha256": hashlib.sha256(saved).hexdigest(),
    }
    sys.stdout.write(json.dumps(receipt) + "\n")


def cmd_status(args):
    """Print CLASS GLYPH WORD using the shared status vocabulary.
    Exit 0: printed; 1: present but unreadable status; 2: clean workpad absence;
    3: repository/API/transport/parse failure. A failed read is not corrupt content."""
    marker = _workpad_marker(args.marker)
    c = _find_workpad_comment(
        'status', _repo_full(api_fail_code=3), args.issue, marker,
        api_fail_code=3,
    )
    if c is None:
        # Scanned every page, no workpad — same benign exit 2 as `id`.
        sys.exit(2)
    word = _recognized_status_word_or_exit1(c.get('body') or '', 'status')
    glyph = _status_glyph(word)
    cls = _status_class(glyph)
    print(f"{cls} {glyph} {word}")


def _recognized_status_word_or_exit1(body, cmd):
    """Read the recognized Status word or exit 1 for unusable content, not transport."""
    if not _STATUS_VALUE_RE.search(body):
        sys.stderr.write(
            f"workpad.py {cmd}: workpad found but no Status line in it\n"
        )
        sys.exit(1)
    word = _status_word_from_body(body)
    if not word:
        sys.stderr.write(
            f"workpad.py {cmd}: workpad Status line has no value\n"
        )
        sys.exit(1)
    if not _is_recognized_status_word(word):
        sys.stderr.write(
            f"workpad.py {cmd}: workpad Status word {word!r} is not a "
            f"recognized status (expected one of {_recognized_status_vocabulary()}) — "
            "present-but-unreadable\n"
        )
        sys.exit(1)
    return word


def cmd_intake_triage(args):
    """Read intake state through one repo resolution and one complete marker scan.
    On exit 0, emit comment_id, status_class, status_word, canonical body, prior_status.
    Exit 1: malformed/duplicated workpad state; 2: clean absence; 3: API/read failure.
    Never emit a partial object or reuse this snapshot for an update's live re-fetch."""
    marker = _workpad_marker(args.marker)
    issue = args.issue
    matches = _find_workpad_comment(
        'intake-triage', _repo_full(api_fail_code=3), issue, marker,
        api_fail_code=3, collect_all=True,
    )
    if not matches:
        sys.stderr.write(
            f"workpad.py intake-triage: no workpad comment carrying {marker!r} on "
            f"issue #{issue}; nothing to triage\n"
        )
        sys.exit(2)
    if len(matches) > 1:
        sys.stderr.write(
            f"workpad.py intake-triage: found {len(matches)} comments carrying "
            f"{marker!r} on issue #{issue} (expected exactly 1); refusing to pick "
            "one\n"
        )
        sys.exit(1)
    c = matches[0]
    comment_id = c.get('id')
    # bool is an int subclass, so screen it out explicitly; a malformed comments
    # response must not become a plausible `comment_id`.
    if isinstance(comment_id, bool) or not isinstance(comment_id, int) or comment_id <= 0:
        sys.stderr.write(
            f"workpad.py intake-triage: the workpad comment on issue #{issue} "
            f"carries no positive integer id (got {comment_id!r}); malformed "
            "comments response\n"
        )
        sys.exit(1)
    body = c.get('body') or ''
    word = _recognized_status_word_or_exit1(body, 'intake-triage')
    # A garbled marker matches no payload and reads as absent (null) — the same
    # answer the caller's live-Status fallback already handles. A DUPLICATED set
    # is refused instead: emitting one of two conflicting words, or null beside
    # them, would be exactly the plausible partial state this command forbids.
    progress = _progress_content_or_none(body)
    words = _prior_status_marker_payloads(progress) if progress is not None else []
    if len(words) > 1:
        sys.stderr.write(
            f"workpad.py intake-triage: found {len(words)} prior-status markers "
            "(expected at most 1); the prior status cannot be established\n"
        )
        sys.exit(1)
    sys.stdout.write(json.dumps({
        'comment_id': comment_id,
        'status_class': _status_class(_status_glyph(word)),
        'status_word': word,
        'body': body,
        'prior_status': words[0] if words else None,
    }, ensure_ascii=False) + '\n')


# Acceptance criteria: read both issue and workpad, bind decisions to the PR,
# and report divergence. These commands use workpad.py's existing review grant.

# Keep source tokens distinct: absence, failed reads and unmirrored state differ.
_ACS_SOURCE_WORKPAD = 'workpad'
_ACS_SOURCE_ISSUE_BODY = 'issue-body'
_ACS_SOURCE_WORKPAD_UNMIRRORED = 'workpad-unmirrored'
_ACS_SOURCE_WORKPAD_READ_FAILED = 'workpad-read-failed'
_ACS_SOURCE_PR_IDENTITY_MISMATCH = 'pr-identity-mismatch'
_ACS_SOURCE_NONE = 'none'
# Routed when the `issue` argument is empty or non-numeric (issue #857). The §0.4
# fence's S1 numeric guard moved INTO this subcommand so the fence is a bare
# single-statement call; a non-numeric argument means no surface can be examined at
# all, exactly what `resolver-unavailable` names — so it reuses that existing token
# rather than widening the `acceptance_criteria_source` vocabulary Phase 4 renders.
_ACS_SOURCE_RESOLVER_UNAVAILABLE = 'resolver-unavailable'
# AC gate sources distinguish clean absence, fallback after read failure, and
# both sources unavailable. Degraded sources cannot establish tick completion.
_ACS_SOURCE_WORKPAD_ABSENT = 'workpad-absent'
_ACS_SOURCE_UNESTABLISHED = 'unestablished'

_ACS_SECTION = 'Acceptance Criteria'


def _acs_render(items: list[dict], *, neutralize_boxes: bool) -> str:
    """Render every parsed criterion back to a checkbox line."""
    return '\n'.join(render_line(it, neutralize_box=neutralize_boxes) for it in items)


def _acs_filtered(items: list[dict]) -> list[dict]:
    """Exclude stored post-merge tags; never re-derive tags from trigger phrases."""
    return [it for it in items if not is_post_merge_tagged(it['text'])]


_CRITERIA_OUT_CRUMB = 'workpad.py acs-resolve: criteria-out:'
_COMPLIANCE_OUT_CRUMB = 'workpad.py acs-resolve: compliance-out:'
_COMPLIANCE_FILE = 'issue-compliance.md'
# The acs-resolve divergence kinds and their Issue Compliance labels; a kind carries a new text
# only when it is CHANGED.
_DIV_DROP, _DIV_DEFERRED, _DIV_CHANGED = 'DROP', 'DEFERRED', 'CHANGED'
_DIVERGENCE_LABELS = {_DIV_DROP: 'In the issue body, not in the workpad (no recorded decision)',
                      _DIV_DEFERRED: 'Deferred by this run', _DIV_CHANGED: 'Rewritten by this run'}


def _confined_out_path(path: str) -> str | None:
    """The refusal cause for an `acs-resolve` output path, or None when it is usable: the
    leaf must not be a symlink and its resolved parent must sit beneath contiguous
    `.prflow/tmp/review` segments."""
    parts = os.path.realpath(os.path.dirname(os.path.abspath(path))).replace('\\', '/').split('/')
    if not any(parts[i:i + 3] == ['.prflow', 'tmp', 'review'] for i in range(len(parts) - 2)):
        return 'it does not resolve beneath a .prflow/tmp/review/ tree'
    if os.path.islink(path):
        return 'the leaf is a symlink'
    return None


def _acs_clear_out(path: str | None, crumb: str, beside: str | None = None) -> bool:
    """Clear a usable output path before reading; refuse it if its companion is refused.
    Return success/absence. Failures print one breadcrumb without aborting resolution."""
    if path is None:
        return False
    cause = _confined_out_path(path)
    if not cause and beside is not None and _confined_out_path(beside):
        cause = f'{beside!r} beside it is refused'
    if cause:
        print(f'{crumb} refused {path!r}: {cause}; nothing written', file=sys.stderr)
        return False
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        print(f'{crumb} could not remove the earlier file {path!r} '
              f'({type(e).__name__}: {e}); not writing', file=sys.stderr)
        return False
    return True


def _acs_write_out(path: str, text: str, crumb: str, verify=None) -> None:
    """Publish `text` at `path` through a fresh temp and `os.replace`; `verify(fh)` must
    hold on the temp read back. The caller already cleared `path` via `_acs_clear_out`;
    a failure is one `crumb` stderr line and leaves no file."""
    tmp = path + '.tmp'
    try:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644),
                  'w', encoding='utf-8', newline='\n') as fh:
            fh.write(text)
        if verify is not None:
            with open(tmp, encoding='utf-8') as fh:
                if not verify(fh):
                    raise ValueError('read-back differs from the value written')
        os.replace(tmp, path)
    except (OSError, ValueError) as e:
        print(f'{crumb} write failed for {path!r} ({type(e).__name__}: {e}); nothing written',
              file=sys.stderr)
        try:
            os.remove(tmp)
        except OSError:
            pass  # the temp may never have been created; the breadcrumb above already fired


def _acs_write_criteria(path: str, items: list[dict]) -> None:
    """Write `items` as the criteria file when non-empty, publishing only bytes that
    read back equal."""
    if not items:
        return
    value = [{'criterion': n, 'text': it['text']} for n, it in enumerate(items, 1)]
    _acs_write_out(path, json.dumps(value, indent=2, ensure_ascii=False) + '\n',
                   _CRITERIA_OUT_CRUMB, verify=lambda fh: json.load(fh) == value)


def _acs_divergence_line(entry: tuple[str, str, str | None]) -> str:
    """One `divergence:` stdout line for an `_acs_diverge` entry."""
    kind, text, new = entry
    return f'{kind}: {text}' if new is None else f'{kind}: {text} -> {new}'


def _acs_follow_up(divergence: list[tuple[str, str, str | None]] | None) -> list[str]:
    """The lines that end the `divergence:` block and the compliance text: the follow-up line for
    a DEFERRED entry, then the rewrite-check line for a CHANGED entry."""
    kinds = {kind for kind, _, _ in divergence or ()}
    lines = []
    if _DIV_DEFERRED in kinds:
        lines.append('Confirm the narrowed work was filed as a follow-up issue before merging.')
    if _DIV_CHANGED in kinds:
        lines.append("Check each rewritten criterion against the issue's original before merging.")
    return lines


def _acs_compliance(issue: str, source: str, count: int,
                    divergence: list[tuple[str, str, str | None]] | None) -> str:
    """The text Phase 4 reports for this resolution: `## Issue Compliance` with its
    explanation, or, for a clean resolution, the one headline line it puts in Run details.
    `divergence` is None when `not-applicable`, empty when `none`."""
    if source == _ACS_SOURCE_NONE:
        return ('## Issue Compliance\n'
                f'Issue #{issue} resolved, but neither the workpad nor the issue body carried any '
                'acceptance criteria — requirement compliance not checked.')
    if source == _ACS_SOURCE_RESOLVER_UNAVAILABLE:
        return ('## Issue Compliance\n'
                'The acceptance-criteria resolver could not be invoked (issue argument is not '
                'numeric); neither the workpad nor the issue body was examined, so this PR was '
                'reviewed WITHOUT a resolved specification.')
    kinds = [kind for kind, _, _ in divergence or ()]
    deferred, rewritten = kinds.count(_DIV_DEFERRED), kinds.count(_DIV_CHANGED)
    if divergence is None:
        scope = 'not-established'
    elif not divergence:
        scope = 'unchanged'
    else:
        scope = (f"changed: {deferred} deferred, {rewritten} rewritten, "
                 f"{kinds.count(_DIV_DROP)} not in the workpad")
    surface = 'the workpad' if source == _ACS_SOURCE_WORKPAD else 'the issue body'
    # A workpad fallback that found no issue-body criteria either resolved nothing.
    unresolved = not count and source in (_ACS_SOURCE_WORKPAD_UNMIRRORED, _ACS_SOURCE_WORKPAD_READ_FAILED)
    origin = 'no criteria resolved' if unresolved else f'criteria from {surface}'
    headline = f'Reviewed against issue #{issue} — {origin}; scope {scope}.'
    if count and ((source == _ACS_SOURCE_WORKPAD and divergence == [])
                  or (source == _ACS_SOURCE_ISSUE_BODY and divergence is None)):
        return headline
    supplied = "so the issue body's `## Acceptance Criteria` section supplied them"
    sentence = {
        _ACS_SOURCE_WORKPAD: ("Criteria came from the `/prflow:implement` workpad comment — this "
                              "run's authoritative set, possibly changed from the issue."),
        _ACS_SOURCE_ISSUE_BODY: f'This PR has no workpad criteria to use, {supplied}.',
        _ACS_SOURCE_WORKPAD_UNMIRRORED: (
            "A workpad exists but its criteria were never mirrored from the issue — a PRFlow "
            "run's mirroring silently failed and the section still holds the seeded pending "
            f"placeholder — {supplied}."),
        _ACS_SOURCE_WORKPAD_READ_FAILED: (
            f"The workpad read failed (a `gh` transport blip), {supplied} and the workpad's own "
            "criteria were never seen this run."),
        _ACS_SOURCE_PR_IDENTITY_MISMATCH: (
            "The workpad lacks issue criteria no recorded decision explains — the issue's "
            "criteria changed after the run mirrored them, or another run on the issue "
            f"overwrote that section — {supplied}. After an issue amendment, run "
            f"`workpad.py acs-remirror {issue}` and re-review."),
    }[source]
    if unresolved and source == _ACS_SOURCE_WORKPAD_UNMIRRORED:
        sentence = ("A workpad exists but its criteria were never mirrored from the issue, and "
                    "the issue body carries no `## Acceptance Criteria` section either — so no "
                    "specification was resolved.")
    elif unresolved:
        sentence = ("The workpad read failed (a `gh` transport blip) and the issue body carries "
                    "no `## Acceptance Criteria` section, so no specification was resolved — the "
                    "workpad's own criteria were never seen this run, so whether criteria exist "
                    "is unknown, not zero.")
    lines = ['## Issue Compliance',
             headline if unresolved else (
                 f'{headline} Requirement-based checklist items are listed under `## Code Review '
                 'Findings` and `## Run details`.' if count
                 else f'{headline} No criterion is left for this review to check.'),
             sentence]
    if divergence == []:
        lines.append("No divergence between the workpad's criteria and the issue body's.")
    for kind, text, new in divergence or ():
        lines.append(f'- {_DIVERGENCE_LABELS[kind]}: {text}' + ('' if new is None else f' → {new}'))
    return '\n'.join(lines + _acs_follow_up(divergence))


def _acs_publish(issue: str, source: str, items: list[dict],
                 divergence: list[tuple[str, str, str | None]] | None,
                 criteria_out: str | None, compliance_out: str | None) -> None:
    """Write the criteria file, print the stdout blocks Phase 0.4 parses, then write the
    compliance file: a fault while building its text is one `compliance-out:` stderr line.
    The `divergence:` block carries `_acs_follow_up`'s lines too, so the lines Phase 0.4 stores
    hold the follow-up and rewrite-check lines when no compliance file is written."""
    if criteria_out:
        _acs_write_criteria(criteria_out, items)
    print(f'source: {source}')
    print('criteria:')
    rendered = _acs_render(items, neutralize_boxes=True)
    if rendered:
        print(rendered)
    print(f'criteria-count: {len(items)}')
    print('divergence:')
    if divergence is None:
        print('not-applicable')
    else:
        for line in ([_acs_divergence_line(e) for e in divergence] or ['none']) + _acs_follow_up(divergence):
            print(line)
    if compliance_out:
        try:
            text = _acs_compliance(issue, source, len(items), divergence) + '\n'
        except Exception as e:  # the blocks above are already out; the file is secondary
            print(f'{_COMPLIANCE_OUT_CRUMB} could not build the text for {compliance_out!r} '
                  f'({type(e).__name__}: {e}); nothing written', file=sys.stderr)
            return
        _acs_write_out(compliance_out, text, _COMPLIANCE_OUT_CRUMB)


def _acs_workpad_state(section_lines: list[str], items: list[dict]) -> str:
    """Distinguish mirrored-empty criteria from the pending, never-mirrored sentinel."""
    if items:
        return _ACS_SOURCE_WORKPAD
    if any(_AC_PENDING_PLACEHOLDER in ln for ln in section_lines):
        return _ACS_SOURCE_WORKPAD_UNMIRRORED
    return _ACS_SOURCE_ISSUE_BODY


def _acs_read_workpad(cmd: str, issue: str):
    """Return (body, section_lines, items) for the configured implement marker.
    Exit 2 with empty stdout/stderr on clean absence; exit 3 on read failure.
    No per-call marker override: environment/config still match the implement writer."""
    marker = _workpad_marker(None)
    c = _find_workpad_comment(
        cmd, _repo_full(api_fail_code=3), issue, marker, api_fail_code=3,
    )
    if c is None:
        sys.exit(2)
    body = c.get('body') or ''
    section_lines = extract_section(body, _ACS_SECTION)
    return body, section_lines, parse_checkboxes(section_lines)


def cmd_acs(args):
    """Re-render all parsed criteria, preserving ticks and stored post-merge tags.
    This deterministic read normalizes checkbox formatting; it is not a byte copy."""
    _require_section_parse('acs')
    _, section_lines, items = _acs_read_workpad('acs', args.issue)
    out = []
    if args.emit_source_token:
        out.append(_acs_workpad_state(section_lines, items))
    rendered = _acs_render(items, neutralize_boxes=False)
    if rendered:
        out.append(rendered)
    if out:
        print('\n'.join(out))


# Exit codes for the degrading Phase 3.4 acceptance-criteria read (issue #1214).
# Each shape carries a distinct code AND a distinct `source:` token so the gate
# can tell a clean read from a transport-degraded fallback from an unestablished
# measurement — and never read any degraded shape as a passing gate.
_ACS_GATE_OK = 0             # workpad read cleanly; criteria + tick state authoritative
_ACS_GATE_ABSENT = 2         # clean absence — no workpad (the existing benign shape; AC6)
_ACS_GATE_DEGRADED = 3       # workpad read FAILED; criteria recovered from the issue body
_ACS_GATE_UNESTABLISHED = 4  # workpad read FAILED and the issue-body fallback also failed


def _acs_gate_issue_body_criteria(issue: str) -> "str | None":
    """Recover criteria through parse-acs.py and the independent issue-body endpoint.
    Return rendered criteria (possibly empty), or None when the read is unestablished."""
    parse_acs = str(Path(__file__).resolve().parent / 'parse-acs.py')
    try:
        r = subprocess.run(
            [sys.executable, parse_acs, '--issue', str(issue), '--format', 'md'],
            capture_output=True, text=True, encoding="utf-8", check=False,
        )
    except OSError:
        return None
    if r.returncode != 0:
        return None
    return r.stdout.strip('\n')


def cmd_acs_gate(args):
    """Emit source and criteria for the AC gate; degraded reads never establish ticks.
    Exit/source pairs: 0/workpad, 2/workpad-absent, 3/workpad-read-failed
    (issue-body fallback available), 4/unestablished (both reads failed)."""
    _require_section_parse('acs-gate')
    try:
        _, _section_lines, items = _acs_read_workpad('acs-gate', str(args.issue))
    except SystemExit as e:
        if e.code == 2:
            # Clean absence — the existing benign shape. Kept distinct from the
            # transport-failure label (AC6); the exit-2 contract is preserved.
            print(f'source: {_ACS_SOURCE_WORKPAD_ABSENT}')
            sys.exit(_ACS_GATE_ABSENT)
        if e.code == 3:
            # A transport/parse failure reaching the workpad. Fall back to the
            # issue body — the endpoint the outage did not touch.
            body_md = _acs_gate_issue_body_criteria(str(args.issue))
            if body_md is None:
                print(f'source: {_ACS_SOURCE_UNESTABLISHED}')
                sys.exit(_ACS_GATE_UNESTABLISHED)
            print(f'source: {_ACS_SOURCE_WORKPAD_READ_FAILED}')
            if body_md:
                print(body_md)
            sys.exit(_ACS_GATE_DEGRADED)
        # Any other SystemExit is an unexpected shape this handler must not absorb.
        raise
    # Clean workpad read: render the section exactly as `acs` does (unfiltered,
    # tick state and (post-merge) tags preserved), prefixed with the source token.
    print(f'source: {_ACS_SOURCE_WORKPAD}')
    rendered = _acs_render(items, neutralize_boxes=False)
    if rendered:
        print(rendered)


def _acs_diverge(issue_items: list[dict], workpad_items: list[dict],
                 decisions: list[dict]) -> list[tuple[str, str, str | None]]:
    """Return (kind, issue_text, rewrite_target) for normalized issue criteria missing
    from the workpad. Ignore ticks, whitespace and post-merge tags; workpad additions
    may be mirrored Test Plan items and are not findings.
    Follow PR-bound rewrites/deferrals. Unexplained criteria remain DROP, or CHANGED
    when their own rewrite record names a target; that display alone grants no coverage."""
    issue_norm = [normalize_criterion(it['text']) for it in issue_items]
    workpad_norm = {normalize_criterion(it['text']) for it in workpad_items}
    # A `rewritten` record with no `newtext=` field records nothing about what
    # replaced the criterion, so it licenses no text change: it is excluded here
    # and, unless the walk explains its criterion, that criterion routes to `DROP`.
    # Crediting it as an audited `CHANGED:` would report a scope narrowing as
    # reviewed on a record that establishes nothing.
    rewritten = {d['text']: d['new_text'] for d in decisions
                 if d['kind'] == 'rewritten' and d['new_text']}

    lines = []
    for text in issue_norm:
        if text in workpad_norm:
            continue
        reached = _acs_rewrite_walk(text, workpad_norm, decisions)
        if reached is not None:
            kind, target = reached
            lines.append((_DIV_CHANGED, text, target) if kind == 'workpad'
                         else (_DIV_DEFERRED, text, None))
        elif text in rewritten:
            lines.append((_DIV_CHANGED, text, rewritten[text]))
        else:
            lines.append((_DIV_DROP, text, None))
    return lines


def _acs_pr_identity_ok(issue_items: list[dict], workpad_items: list[dict],
                        decisions: list[dict]) -> bool:
    """Accept a superset, or explain every missing issue criterion with a PR-bound
    rewrite chain reaching the workpad or a deferral. Unrelated records grant nothing.
    This prevents unexplained narrowing, not proof of which run authored the workpad;
    an amended issue can cause the same mismatch as a foreign run."""
    issue_norm = {normalize_criterion(it['text']) for it in issue_items}
    workpad_norm = {normalize_criterion(it['text']) for it in workpad_items}
    if not issue_norm or not workpad_norm:
        return True
    # A superset needs no narrowing explanation.
    if workpad_norm >= issue_norm:
        return True
    return all(_acs_rewrite_walk(text, workpad_norm, decisions) is not None
               for text in issue_norm - workpad_norm)


def _acs_rewrite_walk(text: str, workpad_norm: set[str],
                      decisions: list[dict]) -> tuple[str, str] | None:
    """Breadth-first walk PR-bound rewrite edges in record order, visiting each text once.
    Return the first reachable workpad text, else first deferred text, else None.
    A rewritten record without newtext is no edge; callers must bind records first."""
    deferred = {d['text'] for d in decisions if d['kind'] == 'deferred'}
    edges = [(d['text'], d['new_text']) for d in decisions
             if d['kind'] == 'rewritten' and d['new_text']]
    order, seen = [text], {text}
    for cur in order:
        for old, new in edges:
            if old == cur and new not in seen:
                seen.add(new)
                order.append(new)
    hit = next((t for t in order if t in workpad_norm), None)
    if hit is not None:
        return 'workpad', hit
    hit = next((t for t in order if t in deferred), None)
    return None if hit is None else ('deferred', hit)


def _acs_fetch_issue_body(issue: str, cmd: str = 'acs-resolve') -> str:
    try:
        r = _run([GH, 'issue', 'view', str(issue), '--json', 'body', '-q', '.body'])
    except (subprocess.CalledProcessError, OSError) as e:
        _fail(cmd, e, code=3)
    return r.stdout


def cmd_acs_resolve(args):
    """Resolve both criteria sources and report divergence from the unfiltered sets.
    Render the selected workpad set separately with post-merge criteria excluded.
    Routed workpad failures exit 0; unreadable issue body/missing parser exits 3.
    Only clean workpad absence plus empty issue criteria becomes source=none;
    unmirrored/unreadable workpads retain their distinct tokens. Invalid issue input
    routes to resolver-unavailable with a stderr diagnostic.
    With criteria-out, clear both prior outputs and write issue-compliance.md beside
    the criteria; refused or failed compliance output gets its own breadcrumb."""
    # `issue` is a required positional accepted as a string (see the argparse note),
    # so `args.issue` is always present; the ASCII-only digit test is deliberate — it
    # rejects the non-ASCII digits `str.isdigit()`/`isdecimal()` would accept, matching
    # the seed helper's `*[!0-9]*` shell guard.
    issue_arg = args.issue
    criteria_out = args.criteria_out if _acs_clear_out(args.criteria_out, _CRITERIA_OUT_CRUMB) else None
    compliance_out = None
    if args.criteria_out is not None:
        compliance_out = os.path.join(os.path.dirname(args.criteria_out), _COMPLIANCE_FILE)
        if not _acs_clear_out(compliance_out, _COMPLIANCE_OUT_CRUMB, beside=args.criteria_out):
            compliance_out = None
    if not issue_arg or not all(c in '0123456789' for c in issue_arg):
        # Distinguish malformed caller input on stderr; stdout keeps the routed token.
        print(
            f"workpad.py acs-resolve: issue argument {issue_arg!r} is not numeric — "
            f"no surface can be examined; routing as "
            f"{_ACS_SOURCE_RESOLVER_UNAVAILABLE}",
            file=sys.stderr,
        )
        _acs_publish(issue_arg, _ACS_SOURCE_RESOLVER_UNAVAILABLE, [], None,
                     criteria_out, compliance_out)
        return
    _require_section_parse('acs-resolve')
    issue_body = _acs_fetch_issue_body(args.issue)
    issue_items = parse_checkboxes(extract_section(issue_body, _ACS_SECTION))

    # The workpad read is best-effort: each failure shape becomes a token, so a
    # `gh` transport blip can never present as a normal issue-body resolution.
    workpad_items: list[dict] = []
    comment_body = ''
    try:
        comment_body, section_lines, workpad_items = _acs_read_workpad(
            'acs-resolve', args.issue)
        state = _acs_workpad_state(section_lines, workpad_items)
    except SystemExit as e:
        # Only the TWO exits `_acs_read_workpad` documents are routed here: 2
        # (clean absence) and 3 (`_fail`'s read failure). Any other SystemExit is
        # an unexpected shape this handler must not absorb — swallowing it would
        # report an unrelated abort as a routine issue-body resolution, so it is
        # re-raised.
        if e.code == 2:
            state = _ACS_SOURCE_ISSUE_BODY      # clean absence — no workpad at all
        elif e.code == 3:
            state = _ACS_SOURCE_WORKPAD_READ_FAILED
        else:
            raise

    decisions = _parse_scope_decisions(comment_body, args.pr)

    if state == _ACS_SOURCE_WORKPAD and not _acs_pr_identity_ok(
            issue_items, workpad_items, decisions):
        state = _ACS_SOURCE_PR_IDENTITY_MISMATCH

    if state == _ACS_SOURCE_WORKPAD:
        source = _ACS_SOURCE_WORKPAD
        selected = workpad_items
    else:
        # Every non-workpad state falls back to the issue body; only the TOKEN
        # differs, so Phase 4 reports the reason distinctly while the reviewer
        # still gets a specification whenever one exists anywhere.
        source = state
        selected = issue_items
        # Only clean absence can become none. Empty fallbacks cannot establish that an
        # unreadable or unmirrored workpad has no criteria.
        if not issue_items and state == _ACS_SOURCE_ISSUE_BODY:
            source = _ACS_SOURCE_NONE

    divergence = (_acs_diverge(issue_items, workpad_items, decisions)
                  if state in (_ACS_SOURCE_WORKPAD, _ACS_SOURCE_PR_IDENTITY_MISMATCH) else None)
    _acs_publish(args.issue, source, _acs_filtered(selected), divergence,
                 criteria_out, compliance_out)


def cmd_acs_remirror(args):
    """Mirror live issue-body criteria into a Complete workpad in one noted PATCH.
    Exit 3: missing parser/unreadable body; 1: no criteria, parse failure, or unusable
    workpad; 4: status precondition mismatch. No caller-supplied criteria can land."""
    _require_section_parse('acs-remirror')
    body = _acs_fetch_issue_body(args.issue, 'acs-remirror')
    if not parse_checkboxes(extract_section(body, _ACS_SECTION)):
        sys.stderr.write(
            f"workpad.py acs-remirror: issue #{args.issue} has no checkbox criterion "
            f"under '## {_ACS_SECTION}'; nothing re-mirrored\n")
        sys.exit(1)
    staged = []
    try:
        staged.append(_stage_body_bytes(body))
        parse_acs = str(Path(__file__).resolve().parent / 'parse-acs.py')
        try:
            r = subprocess.run(
                [sys.executable, parse_acs, '--body-file', str(staged[0])],
                capture_output=True, text=True, encoding='utf-8', check=False,
            )
            cause = f'exited {r.returncode}: {r.stderr.strip()}' if r.returncode else ''
        except OSError as e:
            cause = f'could not run: {e}'
        if cause:
            sys.stderr.write(
                f"workpad.py acs-remirror: parse-acs.py {cause}; nothing re-mirrored\n")
            sys.exit(1)
        sys.stderr.write(r.stderr)
        staged.append(_stage_body_bytes(r.stdout))
        update_args = _build_parser().parse_args([
            'update', str(args.issue), '--replace-acs-file', str(staged[1]),
            '--expect-status', 'Complete',
            '--note', ("Re-mirrored `## Acceptance Criteria` from the issue body "
                       "(`workpad.py acs-remirror`)"),
        ])
        # The note claims the replacement, which a failed PATCH does not buffer.
        update_args.unbuffered_notes = True
        cmd_update(update_args)
    finally:
        for p in staged:
            p.unlink(missing_ok=True)


def _patch_comment_body(repo, comment_id, text=None, *, body_path=None):
    """PATCH text via a private temp file, or body_path directly; return the response.
    Never stage beside the caller's file, which may be read-only or in the git tree."""
    staged = None
    if body_path is None:
        if text is None:
            raise ValueError('_patch_comment_body: pass text= or body_path=')
        _check_body_within_limit(_byte_len(text))
        staged = _stage_body_bytes(text)
        body_path = staged
    else:
        # Measure the file `cmd_patch` PATCHes directly (never staged from
        # `text`): checking `text` alone here would let this branch issue an
        # oversize PATCH. st_size is the byte count GitHub receives.
        _check_body_within_limit(Path(body_path).stat().st_size)
    try:
        return _run([
            GH, 'api', '-X', 'PATCH',
            f'/repos/{repo}/issues/comments/{comment_id}',
            '-F', f'body=@{body_path}',
            '--jq', '.body',
        ]).stdout
    finally:
        if staged is not None:
            try:
                staged.unlink()
            except OSError:
                pass


def _read_canonical_body(body_path, cmd):
    """Return (decoded UTF-8, LF-canonical) bytes from a body file; exit 1 on failure.
    Avoid universal-newline reads: they would turn Windows CRCRLF into two newlines."""
    try:
        raw = body_path.read_bytes()
    except OSError as e:
        sys.stderr.write(f"workpad.py {cmd}: body file unreadable: {e}\n")
        sys.exit(1)
    try:
        decoded = _decode_utf8(raw, cmd, str(body_path))
    except _UpdateError as e:
        sys.stderr.write(f"workpad.py {cmd}: {e}\n")
        sys.exit(1)
    return decoded, _canonicalize_body(decoded)


def cmd_patch(args):
    repo = _repo_full()
    body_path = Path(args.body_file)
    if not body_path.is_file():
        sys.stderr.write(
            f"workpad.py patch: body file not found: {body_path}\n"
        )
        sys.exit(1)
    decoded, composed = _read_canonical_body(body_path, 'patch')
    # Missing/non-string body is unestablished, never an empty marker inventory.
    live, live_read_failed = '', None
    try:
        live, established = _comment_body_established(repo, args.comment_id)
        if not established:
            live = ''
            live_read_failed = 'the read returned no body (an error envelope at exit 0?)'
    except (subprocess.CalledProcessError, OSError) as e:
        live_read_failed = getattr(e, 'stderr', None) or e
        if isinstance(live_read_failed, bytes):
            live_read_failed = live_read_failed.decode('utf-8', 'replace')
        if isinstance(live_read_failed, str):
            live_read_failed = live_read_failed.strip()
        live = ''
    if live_read_failed is not None:
        # Whether that unknown costs anything is decidable: a composed body that
        # carries its own leading marker is already safe, so degrade. One that
        # does not would drop a marker the comment may hold, unrecoverably and
        # with nothing downstream able to tell — so refuse instead.
        if _leading_markers(composed)[0]:
            sys.stderr.write(
                'workpad.py patch: could not establish the live body of comment '
                f'{args.comment_id} ({live_read_failed}); patching the composed '
                'body as typed — only the marker(s) it carries are preserved, and '
                'any OTHER leading marker this comment holds is dropped\n'
            )
        else:
            sys.stderr.write(
                'workpad.py patch: could not establish the live body of comment '
                f'{args.comment_id} ({live_read_failed}) and the composed body '
                'carries no leading marker, so a marker this comment may hold '
                'would be dropped unrecoverably; refusing the PATCH. Retry, or '
                're-author the body with its marker as line 1.\n'
            )
            sys.exit(1)
    merged, reinserted = _merge_leading_markers(
        live, composed, drop=set(getattr(args, 'drop_leading_marker', None) or ()))
    if reinserted:
        sys.stderr.write(
            'workpad.py patch: re-inserted leading marker(s) the composed body '
            f'omitted: {", ".join(reinserted)}\n'
        )
    try:
        if reinserted:
            _patch_comment_body(repo, args.comment_id, merged)
        elif decoded == composed:
            # The file is already canonical (canonicalization changed nothing): PATCH
            # it directly with no temp staged, keeping the read-only-directory property
            # (issue #349, #1508).
            _patch_comment_body(repo, args.comment_id, body_path=body_path)
        else:
            _patch_comment_body(repo, args.comment_id, composed)
    except _UpdateError as e:
        # A size refusal is pre-PATCH, not a transport error — so it is handled
        # here rather than by the CalledProcessError/OSError arm below.
        sys.stderr.write(f"workpad.py patch: {e}\n")
        sys.exit(1)
    except (subprocess.CalledProcessError, OSError) as e:
        _fail('patch', e)


def _progress_apply(live: str, tick, append_text) -> str:
    """Return the mutated review-comment body for a boundary update. Raises
    _ProgressStructureError when the Phase 0.5 template did not land, and
    _TickMatchError on a per-row tick miss. Issues no PATCH — every raise here
    precedes cmd_progress's PATCH call, so a structural refusal never writes."""
    if not _LAST_UPDATED_RE.search(live):
        raise _ProgressStructureError(
            'no **Last updated:** line found; the Phase 0.5 template write did not '
            'land — no PATCH was made')
    preamble, sections = _split_sections(live)
    bp_idx = _find_section(sections, _REVIEW_BLUEPRINT_SECTION)
    if bp_idx is None:
        raise _ProgressStructureError(
            'no ## Blueprint section found; the Phase 0.5 template write did not '
            'land — no PATCH was made')
    if tick:
        heading, bp_content = sections[bp_idx]
        # Unlike `update`, an already-ticked row is refused here: a replay must
        # not PATCH a second `Last updated` over a landed boundary.
        bp_content, _ticked_now = _tick_checkbox(
            bp_content, tick, _REVIEW_BLUEPRINT_SECTION)
        if not _ticked_now:
            raise _TickMatchError(
                f"the {_REVIEW_BLUEPRINT_SECTION} checkbox matching {tick!r} is "
                f"already ticked — no PATCH was made")
        sections[bp_idx] = (heading, bp_content)
    if append_text is not None:
        fi_idx = _find_section(sections, _REVIEW_FINDINGS_SECTION)
        if fi_idx is None:
            raise _ProgressStructureError(
                'no ## Findings (live) section found; the Phase 0.5 template write '
                'did not land — no PATCH was made')
        heading, fi_content = sections[fi_idx]
        sections[fi_idx] = (heading, _insert_into_findings(fi_content, append_text))
    body = _join_sections(preamble, sections)
    now = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    body, _ = _LAST_UPDATED_RE.subn(f'**Last updated:** {now}', body, count=1)
    return body


def cmd_progress(args):
    """Boundary-update a review progress comment BY COMMENT ID: tick one
    ## Blueprint row and/or append to ## Findings (live), refresh Last updated,
    PATCH once — no issue lookup and no marker lookup (distinct from cmd_update,
    whose id cache/marker scan/note budget assume the issue-workpad shape)."""
    append_text = args.append
    if args.append_file is not None:
        # Route through the shared read/decode/canonicalize helper (issue #349) so
        # this seam cannot drift from cmd_patch/cmd_create and an invalid-UTF-8 file
        # gets the helper's targeted breadcrumb, not a raw UnicodeDecodeError.
        _, append_text = _read_canonical_body(Path(args.append_file), 'progress')
    repo = _repo_full()
    try:
        live, established = _comment_body_established(repo, args.comment_id)
    except (subprocess.CalledProcessError, OSError) as e:
        _fail('progress', e)
    if not established:
        sys.stderr.write(
            'workpad.py progress: could not establish the live body of comment '
            f'{args.comment_id}; no PATCH was made\n')
        sys.exit(1)
    try:
        content = _progress_apply(live, args.tick, append_text)
    except (_TickMatchError, _ProgressStructureError) as e:
        sys.stderr.write(f"workpad.py progress: {e}\n")
        sys.exit(1)
    try:
        _patch_comment_body(repo, args.comment_id, content)
    except _UpdateError as e:
        sys.stderr.write(f"workpad.py progress: {e}\n")
        sys.exit(1)
    except (subprocess.CalledProcessError, OSError) as e:
        _fail('progress', e)
    sys.stderr.write(f"workpad.py progress: PATCHed comment {args.comment_id}\n")


_COMMENT_URL_RE = re.compile(r'#issuecomment-(\d+)\s*$')


def _post_issue_comment(cmd, issue, composed, api_fail_code=1):
    """Post `composed` as a new comment on `issue` and return gh's raw stdout (which
    carries the new comment's URL). The ONE comment-creation seam: `create` posts the
    workpad through it and `compact` posts the overflow comment (issue #755), so both
    stage their body as BYTES (issue #349 — a text-mode write would re-inflate it with
    CR) and both report a transport failure the same way."""
    staged = _stage_body_bytes(composed)
    try:
        r = _run([
            GH, 'issue', 'comment', str(issue),
            '--body-file', str(staged),
        ])
    except (subprocess.CalledProcessError, OSError) as e:
        _fail(cmd, e, code=api_fail_code)
    finally:
        staged.unlink(missing_ok=True)
    return r.stdout


def cmd_create(args):
    body_path = Path(args.body_file)
    if not body_path.is_file():
        sys.stderr.write(
            f"workpad.py create: body file not found: {body_path}\n"
        )
        sys.exit(1)
    # Bytes, then canonicalize (issue #349): post LF-only bytes so a body file a
    # native-Windows new-body wrote as CRLF is stored canonical, not re-inflated.
    _, composed = _read_canonical_body(body_path, 'create')
    out = _post_issue_comment('create', args.issue, composed)
    m = _COMMENT_URL_RE.search(out)
    if m:
        print(m.group(1))
        return
    # A missing URL may follow a successful post; re-scanning could select another
    # comment and hide the failure. Refuse instead of guessing its identity.
    sys.stderr.write(
        "workpad.py create: gh did not print a comment URL; the workpad "
        "may or may not have been posted. Inspect the issue manually before "
        "retrying. Raw stdout:\n"
    )
    sys.stderr.write(out)
    sys.exit(1)


def cmd_now(_args):
    now = datetime.datetime.now(datetime.timezone.utc)
    print(now.strftime('%Y-%m-%dT%H:%M:%SZ'))


def _render_scope_decision(pr: str, kind: str, text: str, new_text: str | None = None) -> str:
    rec = (f'<!-- prflow:scope-decision pr={pr} kind={kind} '
           f'text={_b64(normalize_criterion(text))}')
    if new_text is not None:
        rec += f' newtext={_b64(normalize_criterion(new_text))}'
    return rec + ' -->'


def _print_unestablished(reason: str, unbound: int = 0, corrupted: int = 0,
                         filed: 'set[str] | None' = None):
    """Print the unestablished count/cause and exit 2.
    Include known filed criteria so retrying an unestablished read cannot re-file them."""
    print(f'unestablished: reason={reason} unbound={unbound} corrupted={corrupted}')
    for text in sorted(filed or ()):
        print(f'filed: {text}')
    sys.exit(2)


def cmd_deferred_presence(args):
    """Report unfiled PR-bound deferrals without printing the workpad.
    Exit 0: outstanding; 1: none outstanding; 2: unestablished, so callers still inspect.
    Print one count/cause line, outstanding criteria, and any known filed criteria;
    unestablished reads must not strand work or re-file known discharged criteria."""
    marker = _workpad_marker(args.marker)
    c = _find_workpad_comment(
        'deferred-presence', _repo_full(api_fail_code=2), args.issue, marker,
        api_fail_code=2,
    )
    if c is None:
        sys.stderr.write(
            f"workpad.py deferred-presence: no workpad comment carrying {marker!r} "
            f"on issue #{args.issue}; whether Phase 2.2.5 deferred any acceptance "
            f"criterion could not be established\n"
        )
        _print_unestablished('workpad-unresolved')
    # Resolve the section ONCE and hand it to both readers: the body runs to tens
    # of thousands of characters at Phase 4, and re-deriving it per reader would
    # re-split the whole thing for an answer that cannot change mid-invocation.
    body = c.get('body') or ''
    content = _progress_content_or_none(body)
    if content is None:
        sys.stderr.write(
            "workpad.py deferred-presence: the workpad does not carry exactly one "
            "'## Progress' section (absent or duplicated); scope-decision records are "
            "written only there, so whether any deferred criterion is outstanding "
            "could not be established\n"
        )
        _print_unestablished('progress-section-unreadable')
    bound, unbound, corrupted = _bound_deferred_records(content, args.pr)
    # The isolated-bullet reader must see every record the whole-body reader does.
    # When it sees fewer, some record is visible to `acs-resolve` and invisible
    # here, and the two readers would disagree in the stranding direction.
    seen = len(bound) + unbound + corrupted
    whole = _whole_body_deferred_count(body)
    if whole > seen:
        sys.stderr.write(
            f"workpad.py deferred-presence: the whole-body scan finds {whole} kind=deferred "
            f"record(s) but only {seen} sit in an isolated '## Progress' bullet; the "
            f"difference is visible to acs-resolve and invisible here, so whether any "
            f"deferred criterion is outstanding could not be established\n"
        )
        _print_unestablished('reader-divergence', unbound, corrupted,
                             _filed_criteria(content))
    if unbound or corrupted:
        # Corrupted is reported first when both are present: a record bound to
        # this PR that cannot be read is the more specific failure, and naming
        # the vaguer one would send a reader to the binding step over a payload
        # problem. Both counts print either way.
        _print_unestablished(
            'corrupted-records' if corrupted else 'unbound-records', unbound, corrupted,
            _filed_criteria(content))
    # A filed marker is keyed on the record's NORMALIZED text, and
    # `normalize_criterion` strips a trailing ` (post-merge)` tag and collapses
    # whitespace — so two genuinely distinct deferred criteria can share one key.
    # Discharging by set membership would then let one marker retire both, filing
    # a follow-up for only one of them. Refuse to answer rather than strand it.
    if len(set(bound)) != len(bound):
        sys.stderr.write(
            "workpad.py deferred-presence: two or more kind=deferred records bound to this "
            "PR share one normalized criterion text, so a filed marker cannot discharge them "
            "individually; whether any deferred criterion is outstanding could not be "
            "established\n"
        )
        _print_unestablished('ambiguous-criteria', unbound, corrupted,
                             _filed_criteria(content))
    filed = _filed_criteria(content)
    outstanding = [t for t in bound if t not in filed]
    if outstanding:
        print(f'outstanding: {len(outstanding)}')
        for text in outstanding:
            print(f'criterion: {text}')
        sys.exit(0)
    print(f'not-outstanding: {len(bound)}')
    sys.exit(1)


def cmd_resume_point(args):
    """Print a navigation hint, never verification evidence.
    Exit 0: decoded hint; 1: absent/malformed; 2: unreadable workpad/Progress section.
    Only the hint reaches stdout; on unreadable state callers re-read the phases."""
    marker = _workpad_marker(args.marker)
    c = _find_workpad_comment(
        'resume-point', _repo_full(api_fail_code=2), args.issue, marker,
        api_fail_code=2,
    )
    if c is None:
        sys.stderr.write(
            f"workpad.py resume-point: no workpad comment carrying {marker!r} on "
            f"issue #{args.issue}; the mid-phase resume point could not be established\n"
        )
        sys.exit(2)
    content = _progress_content_or_none(c.get('body') or '')
    if content is None:
        sys.stderr.write(
            "workpad.py resume-point: the workpad does not carry exactly one "
            "'## Progress' section (absent or duplicated); the mid-phase resume "
            "point could not be established\n"
        )
        sys.exit(2)
    # The producer strips the prior row and appends the new one, so at most one row
    # survives; take the last decodable payload so a replay reads back the later one,
    # and a malformed marker (undecodable) drops to absent rather than raising.
    texts = [t for t in (_decode_resume_point(p)
                         for p in _resume_point_marker_payloads(content)) if t is not None]
    if not texts:
        sys.exit(1)
    print(texts[-1])
    sys.exit(0)


def cmd_deferred_reflection_audit(args):
    """Compare deferred-reflection count with PR-bound scope-decision deferrals.
    Exit 0: backed; 1: excess reflections (print excess and all texts); 2: unestablished
    section/record/read state. This polarity differs from deferred-presence.
    Backing is a count floor, not an identity match: reflections have no join key.
    Fix-loop manifest deferrals use dropped-failed and do not count as backing."""
    marker = _workpad_marker(args.marker)
    c = _find_workpad_comment(
        'deferred-reflection-audit', _repo_full(api_fail_code=2), args.issue, marker,
        api_fail_code=2,
    )
    if c is None:
        sys.stderr.write(
            f"workpad.py deferred-reflection-audit: no workpad comment carrying {marker!r} "
            f"on issue #{args.issue}; whether any deferred reflection is unbacked could not "
            f"be established\n"
        )
        _print_unestablished('workpad-unresolved')
    body = c.get('body') or ''
    # Resolve the body into sections ONCE and read both the reflection section and
    # ## Progress from it, matching cmd_deferred_presence's "resolve the section ONCE"
    # discipline — the body runs to tens of KB at Phase 4, so a per-reader re-split
    # would scan it twice for a result that cannot change mid-invocation.
    _, sections = _split_sections(body)
    reflections = _deferred_reflection_texts(sections)
    if reflections is None:
        sys.stderr.write(
            "workpad.py deferred-reflection-audit: the workpad does not carry exactly one "
            "reflection section (absent or duplicated), so whether any deferred "
            "reflection is unbacked could not be established\n"
        )
        _print_unestablished('reflection-section-unreadable')
    if not reflections:
        print('backed: 0')
        sys.exit(0)
    content = _single_section_content(sections, 'Progress')
    if content is None:
        sys.stderr.write(
            "workpad.py deferred-reflection-audit: the workpad does not carry exactly one "
            "'## Progress' section (absent or duplicated), so the backing scope-decision "
            "records could not be read\n"
        )
        _print_unestablished('progress-section-unreadable')
    bound, unbound, corrupted = _bound_deferred_records(content, args.pr)
    seen = len(bound) + unbound + corrupted
    whole = _whole_body_deferred_count(body)
    if whole > seen:
        sys.stderr.write(
            f"workpad.py deferred-reflection-audit: the whole-body scan finds {whole} "
            f"kind=deferred record(s) but only {seen} sit in an isolated '## Progress' "
            f"bullet, so the backing count could not be established\n"
        )
        _print_unestablished('reader-divergence', unbound, corrupted)
    if unbound or corrupted:
        _print_unestablished(
            'corrupted-records' if corrupted else 'unbound-records', unbound, corrupted)
    if len(reflections) > len(bound):
        print(f'unbacked: {len(reflections) - len(bound)}')
        for text in reflections:
            print(f'text: {text}')
        sys.exit(1)
    print(f'backed: {len(reflections)}')
    sys.exit(0)


def cmd_new_body(args):
    """Print the lean initial workpad skeleton to stdout, for piping into a file
    and `create`. Deliberately minimal — only what's available before the run
    does any work: status, links, friendly timestamp, and the empty ## Progress
    checklist (with the run-started note nested under Setup). The Plan and
    Acceptance Criteria are placeholders the orchestrator fills once it begins
    (Phase 2.2 / Phase 1.2). Used by the `gate` job to post the acknowledgment
    before runtime provisioning, and by the local-tier fresh-issue path."""
    marker = _workpad_marker(args.marker)
    now_dt = datetime.datetime.now(datetime.timezone.utc)
    last_updated = now_dt.strftime('%Y-%m-%d %H:%M UTC')
    seed_ts = now_dt.strftime('%H:%M:%S')
    branch = f'`{args.branch}`' if args.branch else '_(creating…)_'
    run = args.run_link or '_(local run)_'
    # Default to a reproduction row when deterministic classification is unknown.
    # Phase 1's recorded content classification and reconciliation decide the final row.
    repro = (
        ''
        if getattr(args, 'no_reproduction', False)
        else _REPRODUCTION_ROW + '\n'
    )
    sys.stdout.write(f"""{marker}
# PRFlow Workpad

**Status:** 🚀 Setup
**Branch:** {branch}
**Run:** {run}
**PR:** _not yet created_
**Last updated:** {last_updated}

## Progress
- [ ] **Setup**
  - {seed_ts} — /prflow:implement run started
{_extension_rows_block('Setup')}- [ ] **Implement**
{repro}  - [ ] Code + sweeps
- [ ] **Review**
{_review_block_block()}- [ ] **Documentation**
{_extension_rows_block('Documentation')}- [ ] **PR marked ready**

## Plan
- [ ] _(planning in progress)_

## Acceptance Criteria
{_AC_PENDING_PLACEHOLDER}

## PRFlow Reflections
""")


def _read_section_file(path: str, flag: str) -> str:
    """Read a replacement as UTF-8 bytes and normalize LF.
    Read/decode failures raise structural _UpdateError before any PATCH."""
    try:
        raw = Path(path).read_bytes()
    except OSError as e:
        raise _UpdateError(f"{flag}: could not read {path!r}: {e}")
    return _canonicalize_body(_decode_utf8(raw, flag, path))


def _read_file_payload(path: str, flag: str, thing: str) -> str:
    """Read file/stdin bytes as UTF-8/LF without shell interpolation.
    Read/decode failures or blank payloads raise _UpdateError before any PATCH."""
    try:
        if path == '-':
            raw = sys.stdin.buffer.read()
        else:
            raw = Path(path).read_bytes()
    except OSError as e:
        raise _UpdateError(f"{flag}: could not read {path!r}: {e}")
    text = _canonicalize_body(_decode_utf8(raw, flag, path))
    if not text.strip():
        raise _UpdateError(
            f"{flag}: payload is empty or whitespace-only; a "
            f"{thing} bullet must carry text")
    return text


def _multi_file_payloads(args, attr, cache_attr, flag, thing) -> list:
    """Read repeated file payloads in argument order, caching only a successful list.
    Mutation and buffering share the cache; reject repeated stdin before consuming it."""
    paths = getattr(args, attr, None)
    if not paths:
        return []
    cached = getattr(args, cache_attr, None)
    if cached is None:
        stdin_count = paths.count('-')
        if stdin_count > 1:
            raise _UpdateError(
                f"{flag}: the stdin form '-' may be passed at most once per flag "
                f"(stdin can only be read once); it was passed {stdin_count} times")
        cached = [_read_file_payload(p, flag, thing) for p in paths]
        setattr(args, cache_attr, cached)
    return cached


def _reflection_file_payloads(args) -> list:
    """`--reflection-file`'s payloads, one per path (issue #2076). See
    `_multi_file_payloads` for the memoization and single-use-`-` contract."""
    return _multi_file_payloads(
        args, 'reflection_file', '_reflection_file_payload_cache',
        '--reflection-file', 'reflection')


def _note_file_payloads(args) -> list:
    """`--note-file`'s payloads, one per path (issue #2076) — the note twin of
    `_reflection_file_payloads`. See `_multi_file_payloads` for the contract."""
    return _multi_file_payloads(
        args, 'note_file', '_note_file_payload_cache', '--note-file', 'note')


def _deferred_filed_file_values(args) -> list:
    """Read literal filed-marker values from a file/stdin, one stripped nonblank line
    each. Memoize so replay/buffering can reuse stdin without shell interpolation."""
    path = getattr(args, 'mark_deferred_filed_file', None)
    if not path:
        return []
    cached = getattr(args, '_deferred_filed_file_cache', None)
    if cached is None:
        payload = _read_file_payload(
            path, '--mark-deferred-filed-file', 'deferred-filed marker')
        cached = [ln.strip() for ln in payload.splitlines() if ln.strip()]
        args._deferred_filed_file_cache = cached
    return cached


# Buffer failed writes' append-only notes/reflections under ignored .prflow/tmp.
# Replay on the next update; do not buffer transient Status or tick mutations.

_WORKPAD_BUFFER_DIRNAME = 'workpad-buffer'


def _workpad_buffer_path(comment_id) -> Path:
    """Local buffer file for one workpad comment's failed-write records.

    Anchored under the repo-root `.prflow/tmp/` (gitignored in this repo and in
    every install.sh-scaffolded consumer), so a buffered record never lands as a
    tracked file. Keyed by comment id so two issues' buffers never collide.
    """
    root = _repo_root() or str(Path.cwd())
    return (Path(root) / '.prflow' / 'tmp' / _WORKPAD_BUFFER_DIRNAME
            / f'{comment_id}.json')


def _read_workpad_buffer(comment_id) -> list:
    """Return the list of buffered records for a comment (empty when the file is
    absent, malformed or not a list). Any other `OSError` is raised: the file may
    hold records, so a caller must not replace it."""
    try:
        data = json.loads(
            _workpad_buffer_path(comment_id).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return []
    except (ValueError, RecursionError) as e:
        # Loud, not silent: the caller goes on to append to an empty list and
        # overwrite this file, so an undiagnosed malformed buffer is buffered
        # content discarded without a trace. `_write_workpad_buffer` writes
        # atomically, so this shape is not one this helper can produce itself.
        sys.stderr.write(
            f"workpad.py: the workpad buffer for comment {comment_id} could not be "
            f"parsed as JSON ({e}); treating it as empty — any records it held are not "
            f"replayable and the next buffered write replaces it.\n")
        return []
    if not isinstance(data, list):
        sys.stderr.write(
            f"workpad.py: the workpad buffer for comment {comment_id} is a "
            f"{type(data).__name__}, not a list of records; treating it as empty.\n")
        return []
    return data


def _write_workpad_buffer(path: Path, records: list) -> None:
    """Write the buffer file atomically: a temp file in the same directory, then an
    `os.replace`. A plain `write_text` can be interrupted mid-write during the very
    outage this buffer exists for, leaving partial JSON that the next read cannot
    parse — so the durability guarantee would fail exactly when it is needed. The
    rename is atomic on POSIX and on Windows (`os.replace` overwrites), so a reader
    observes the prior contents or the new contents, not a half-written state.
    Raises `OSError`, or `ValueError` for text UTF-8 cannot encode, for the caller's
    existing best-effort handling."""
    tmp = path.with_name(f'{path.name}.tmp')
    tmp.write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, path)


def _buffer_failed_change(comment_id, notes, reflections, kind) -> "Path | None":
    """Persist the append-only content of a FAILED update so it is not lost (AC7).

    Records only `--note` and `--reflection` bullets (with their kind); status and
    tick mutations are transient and not buffered. Best-effort: returns the buffer
    path on a successful write, or None when there was nothing to buffer, the write
    failed, or an existing buffer could not be read, which is then left in place. A
    buffering failure never changes the caller's own fail-loud outcome."""
    notes = [n for n in (notes or []) if n]
    reflections = [r for r in (reflections or []) if r]
    if not notes and not reflections:
        return None
    record = {
        'notes': notes,
        'reflections': reflections,
        'reflection_kind': kind or _DEFAULT_REFLECTION_KIND,
    }
    path = _workpad_buffer_path(comment_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = _read_workpad_buffer(comment_id)
        existing.append(record)
        _write_workpad_buffer(path, existing)
    except (OSError, ValueError) as e:
        sys.stderr.write(
            f"workpad.py update: could not buffer the failed change: {e}\n")
        return None
    return path


def _plan_buffer_replay(comment_id, body, args,
                        pending_notes=None, pending_reflections=None) -> bool:
    """Fold buffered content into args, deduplicating against exact live bullets,
    this call's inline content, and earlier buffered items in the same pass.
    Fold only into existing target sections. Return True only when every item is
    accounted for; otherwise retain the buffer for a later healthy body. A malformed
    record is skipped with a message that quotes it, and does not retain the buffer.
    A reflection replays under its earliest record's stored kind, or the current
    call's kind when that is not a `_REFLECTION_KINDS` key."""
    try:
        records = _read_workpad_buffer(comment_id)
    except OSError as e:
        sys.stderr.write(
            f"workpad.py update: could not read the workpad buffer ({e}); keeping the "
            f"file, so any records it holds are not replayed by this call.\n")
        return False
    if not records:
        return False
    call_kind = args.reflection_kind or _DEFAULT_REFLECTION_KIND
    add_notes = []
    add_reflections = {}
    # This call's own inline content. Deduping against it is what keeps the
    # retry-the-same-update shape from rendering the item twice — once from the
    # buffer, once from the flag. Only the BUFFERED copy is ever skipped; a caller
    # that deliberately passes the same `--note` twice in one call still gets both.
    _pending_notes = list(pending_notes or [])
    _pending_reflections = list(pending_reflections or [])
    # Resolve both target sections once, and read "already applied" out of the
    # rendered bullets they hold rather than out of the raw body text.
    _, _sections = _split_sections(body)
    _progress = _single_section_content(_sections, 'Progress')
    _reflections = _single_reflection_content(_sections)
    for rec in records:
        if not (isinstance(rec, dict)
                and isinstance(rec.get('notes', []), list)
                and isinstance(rec.get('reflections', []), list)):
            # Say what is skipped: the caller may delete the file after this call.
            sys.stderr.write(
                f"workpad.py update: skipping a malformed record in the workpad "
                f"buffer for comment {comment_id}: {rec!r}\n")
            continue
        rec_kind = rec.get('reflection_kind')
        if not (isinstance(rec_kind, str) and rec_kind in _REFLECTION_KINDS):
            rec_kind = call_kind
        for n in rec.get('notes', []):
            if (isinstance(n, str) and n
                    and not _note_already_rendered(_progress, n)
                    and n not in _pending_notes and n not in add_notes):
                add_notes.append(n)
        for rfl in rec.get('reflections', []):
            if (isinstance(rfl, str) and rfl
                    and not _reflection_already_rendered(_reflections, rfl)
                    and rfl not in _pending_reflections
                    and rfl not in add_reflections):
                add_reflections[rfl] = rec_kind
    notes_replayable = '## Progress' in body
    reflections_replayable = f'## {_REFLECTION_HEADING}' in body
    if add_notes and notes_replayable:
        args.note = list(args.note or []) + add_notes
    if add_reflections and reflections_replayable:
        # The texts stay in args.reflection: the no-op replay checks read it, and a
        # call they classed as a no-op would clear the buffer without writing them.
        args.reflection = list(args.reflection or []) + list(add_reflections)
        args.replayed_reflection_kinds = add_reflections
    # Safe to clear only when nothing was left un-replayed: any not-yet-present
    # item whose target section is absent stays buffered (return False).
    fully_replayed = (
        (not add_notes or notes_replayable)
        and (not add_reflections or reflections_replayable)
    )
    return fully_replayed


def _clear_workpad_buffer(comment_id) -> None:
    """Remove a comment's buffer file after its records have been replayed."""
    try:
        _workpad_buffer_path(comment_id).unlink(missing_ok=True)
    except OSError:
        pass


_WORKPAD_ID_CACHE_DIRNAME = 'workpad-id-cache'


def _workpad_id_cache_path(issue, marker) -> Path:
    """Return the ignored repo-root cache path keyed by issue and effective marker."""
    root = _repo_root() or str(Path.cwd())
    key = f'{issue}-{hashlib.sha1(marker.encode("utf-8")).hexdigest()[:16]}'
    return (Path(root) / '.prflow' / 'tmp' / _WORKPAD_ID_CACHE_DIRNAME
            / f'{key}.json')


def _read_workpad_id_cache(issue, marker):
    """Return the cached comment id for (issue, marker), or None on any degraded
    shape — absent/empty/truncated/non-JSON/wrong-typed. Best-effort: a read
    failure never raises and never changes the update's outcome (AC: cache trouble
    never changes an update's outcome), so the caller falls back to a full scan."""
    # ValueError covers invalid UTF-8 and malformed JSON; RecursionError covers deep
    # nesting. Without them a corrupted cache crashes `update` instead of missing to a scan.
    try:
        data = json.loads(
            _workpad_id_cache_path(issue, marker).read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    cid = data.get('comment_id')
    # Accept only an int (or an int-valued string) comment id; anything else is a
    # wrong-typed cache and misses to a scan.
    if isinstance(cid, bool):
        return None
    if isinstance(cid, int):
        return cid
    if isinstance(cid, str) and cid.strip().isdigit():
        try:
            return int(cid.strip())
        except ValueError:  # over the integer digit limit, or a digit int() rejects
            return None
    return None


def _write_workpad_id_cache(issue, marker, comment_id, repo) -> None:
    """Record the resolved comment id for (issue, marker), atomically. Best-effort:
    a write failure is swallowed and never changes the update's exit code — the id
    is re-derived by scanning next time. `repo` (from the resolved comment's
    issue_url) is stored for diagnostics only; read-side scoping is done by the
    verification fetch, never by this value."""
    path = _workpad_id_cache_path(issue, marker)
    record = {'comment_id': comment_id, 'issue': issue,
              'marker': marker, 'repo': repo}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f'{path.name}.tmp')
        tmp.write_text(json.dumps(record, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, path)
    except OSError:
        pass


def _comment_body_channel(comment) -> str:
    """Read the exact stored body through one scan/cache seam.
    Avoid --jq .body's appended newline so repeated PATCHes cannot grow the body."""
    return comment.get('body') or ''


def _issue_url_names_issue(issue_url, issue) -> bool:
    """True when `issue_url`'s trailing path segment is exactly `issue`. Fails
    closed on a non-string / absent / null / wrong-typed value, so only a real
    match trusts a cached id."""
    if not isinstance(issue_url, str):
        return False
    return issue_url.rstrip('/').rsplit('/', 1)[-1] == str(issue)


def _verify_cached_comment(comment_id, issue, marker):
    """Return a direct-fetch object only when its marker and issue_url match.
    Any failed read or invalid shape is a cache miss; the caller then scans.
    Use gh's repository placeholders without a separate repo lookup."""
    try:
        r = _run([
            GH, 'api',
            f'repos/{{owner}}/{{repo}}/issues/comments/{comment_id}',
        ])
    except (subprocess.CalledProcessError, OSError):
        return None
    try:
        comment = json.loads(r.stdout)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(comment, dict):
        return None
    # Canonicalize before the marker test AND before returning, so the caller reads
    # an LF-only body (issue #349).
    comment['body'] = _canonicalize_body(comment.get('body') or '')
    if not comment['body'].startswith(marker):
        return None
    if not _issue_url_names_issue(comment.get('issue_url'), issue):
        return None
    return comment


def _repo_from_issue_url(issue_url):
    """The `owner/repo` slug parsed from a comment's issue_url, for cache
    diagnostics only; None when it cannot be parsed."""
    if not isinstance(issue_url, str):
        return None
    m = re.search(r'/repos/([^/]+/[^/]+)/issues/', issue_url)
    return m.group(1) if m else None


# Stopped-run note block markers (issue #2060) — a pinned COUPLED copy of scripts/pr-note-block.py's
# markers+transform: workpad.py must NOT import that helper (its import edges are locked to
# section_parse.py for the Stop-hook closure, #458/#583), and lib/test/run.sh pins these byte-identical.
_STOPPED_NOTE_START = "<!-- prflow:stopped-run-note-start -->"
_STOPPED_NOTE_END = "<!-- prflow:stopped-run-note-end -->"


def _strip_stopped_note_block(body):
    """Return *body* with every stopped-run note block removed (twin of pr-note-block.py's)."""
    lines = body.split("\n")
    out = []
    i = 0
    n = len(lines)
    while i < n:
        if lines[i] == _STOPPED_NOTE_START:
            j = i + 1
            while j < n and lines[j] != _STOPPED_NOTE_END:
                j += 1
            if j < n:
                i = j + 1
                if i < n and lines[i] == "":
                    i += 1
                continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def _add_stopped_note_block(body, note):
    """Prepend a fresh stopped-run note block carrying *note*, replacing any already present."""
    stripped = _strip_stopped_note_block(body)
    safe = note.replace("-->", "--&gt;")
    block = f"{_STOPPED_NOTE_START}\n{safe}\n{_STOPPED_NOTE_END}"
    return block + "\n\n" + stripped if stripped else block


def _resolve_open_pr_for_issue(issue):
    """Return the newest OPEN PR number closing *issue*, or None (issue #2060).

    A pinned parallel copy of scripts/resolve-issue-pr.py's selection (which workpad.py cannot
    import, per the note above); both pick the newest open PR whose closingIssuesReferences
    contains the issue, never a workpad Branch-line parse."""
    try:
        r = _run([GH, 'pr', 'list', '--search', f'{issue} in:body', '--state', 'open',
                  '--limit', '100', '--json', 'number,closingIssuesReferences,createdAt'])
    except (subprocess.CalledProcessError, OSError):
        return None
    try:
        prs = json.loads(r.stdout or "[]")
    except json.JSONDecodeError:
        return None
    if not isinstance(prs, list):
        return None
    try:
        want = int(issue)
    except (TypeError, ValueError):
        return None
    closing = [p for p in prs if isinstance(p, dict)
               and any(isinstance(c, dict) and c.get("number") == want
                       for c in (p.get("closingIssuesReferences") or []))]
    if not closing:
        return None
    closing.sort(key=lambda p: p.get("createdAt") or "")
    return closing[-1].get("number")


_PR_LINK_URL_RE = re.compile(r'/pull/(\d+)')
_PR_LINK_HASH_RE = re.compile(r'#(\d+)')


def _pr_number_from_link(value):
    """Return the PR number a `--pr-link` value names, or None (issue #252).

    The `/pull/<digits>` URL segment is the PR's own identity, so it wins over a
    `#<digits>` in the link text; None (neither present) makes the caller fall
    back to `_resolve_open_pr_for_issue`."""
    if not value:
        return None
    m = _PR_LINK_URL_RE.search(value)
    if m is None:
        m = _PR_LINK_HASH_RE.search(value)
    return int(m.group(1)) if m else None


# ── The workpad `**PR:**` line fallback (issue #626) ─────────────────────────
# A pinned parallel copy of scripts/resolve-issue-pr.py's same-named pieces (this module
# cannot import it, per `_resolve_open_pr_for_issue`'s note); both read the PR line the
# same way and both accept its number only after a REST read shows the PR open.
_PR_LINE_VALUE_RE = re.compile(r'^\*\*PR:\*\*[^\S\n]*(.*)$', re.MULTILINE)


def _pr_number_from_workpad_body(body):
    """Return (number, cause) for the PR the workpad's `**PR:**` line names."""
    m = _PR_LINE_VALUE_RE.search(body or '')
    if m is None:
        return None, 'the workpad carries no **PR:** line'
    num = _pr_number_from_link(m.group(1))
    if num is None:
        return None, 'the workpad **PR:** line names no PR number'
    return num, ''


def _resolve_pr_for_mirror(issue, body):
    """Prefer a PR closing the issue, else the open PR named by the workpad.
    Return (number, cause), with one miss cause for the caller's breadcrumb."""
    pr = _resolve_open_pr_for_issue(issue)
    if pr:
        return pr, ''
    pr, cause = _pr_number_from_workpad_body(body)
    if pr is None:
        return None, cause
    try:
        r = _run([GH, 'api', f'repos/{{owner}}/{{repo}}/pulls/{pr}', '--jq', '.state'])
    except (subprocess.CalledProcessError, OSError):
        return None, f'the workpad-line PR #{pr} could not be read'
    state = (r.stdout or '').strip().lower()
    # An unreadable state is a failed read, never a not-open claim this code did not observe.
    if not state:
        return None, f'the workpad-line PR #{pr} could not be read'
    if state != 'open':
        return None, f'the workpad-line PR #{pr} is not open'
    return pr, ''


def _mirror_stopped_note_to_pr(issue, note_text, body=None):
    """Best-effort: add a stopped-run note block to the issue's open PR body (issue #2060).

    A deliberate best-effort absorber: it runs AFTER the workpad PATCH has landed and must
    never change that update's own outcome, so every failure — no PR resolved, a gh read/
    PATCH error — is swallowed with a specific breadcrumb rather than propagated. `body` is
    the patched workpad body the caller already holds; it feeds the `**PR:**` line fallback
    (issue #626) and costs no extra read."""
    try:
        pr, _cause = _resolve_pr_for_mirror(issue, body)
        if not pr:
            sys.stderr.write(
                f"workpad.py update: no open PR resolved for issue #{issue} "
                f"({_cause}); stopped-run note not mirrored to a PR\n")
            return
        read = _run([GH, 'api', f'repos/{{owner}}/{{repo}}/pulls/{pr}', '--jq', '.body'])
        body = read.stdout
        if not body:
            sys.stderr.write(
                f"workpad.py update: PR #{pr} body empty/unreadable; "
                f"stopped-run note not mirrored\n")
            return
        new_body = _add_stopped_note_block(body, note_text)
        tmp = _stage_body_bytes(new_body)
        try:
            _run([GH, 'api', '-X', 'PATCH',
                  f'repos/{{owner}}/{{repo}}/pulls/{pr}',
                  '-F', f'body=@{tmp}', '--jq', '.number'])
        finally:
            Path(tmp).unlink(missing_ok=True)
    except Exception as exc:  # intentional best-effort absorber (see docstring)
        sys.stderr.write(
            f"workpad.py update: best-effort stopped-run note mirror to the PR failed "
            f"({exc.__class__.__name__}); the workpad update itself is unaffected\n")


def _stopped_note_text_for_mirror(args, own_notes, own_reflections):
    """Return the note text to mirror onto the PR for a terminal stop, else None (issue #2060).

    Exactly three terminal-stop signals write the block: a ``--status Failed`` and a ``--status
    Cancelled`` update (the stall backstop's run-died ``--note``), and a ``--reflection-kind
    blocked`` write (the Blocked reflection text — a reflection kind, not a status). A
    ``Complete`` terminal — and every other status/kind, or an empty payload — writes none."""
    if args.status and _strip_status_glyph(args.status).strip().lower() in ("failed", "cancelled"):
        text = "\n".join(n for n in own_notes if n).strip()
        return text or None
    if (args.reflection_kind or "").strip().lower() == "blocked":
        text = "\n".join(r for r in own_reflections if r).strip()
        return text or None
    return None


def _status_labels_enabled():
    """Read the in-process config: only boolean false or string "false" disables.
    Missing, unreadable or other-shaped values preserve the enabled default."""
    _root = _repo_root()
    base = _root if _root is not None else str(Path.cwd())
    config_file = Path(_resolve_state_dir(base)) / 'config.json'
    try:
        with config_file.open(encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return True
    except (OSError, ValueError, RecursionError):
        # Unreadable/malformed config is indistinguishable from "not configured";
        # both leave the feature enabled (the documented default direction).
        return True
    section = data.get('status_labels') if isinstance(data, dict) else None
    if not isinstance(section, dict):
        return True
    value = section.get('enabled', True)
    # `value is False` matches only the actual JSON boolean false — never a
    # number 0 (0 is not False), so a `0` correctly leaves the feature enabled.
    return not (value is False or value == 'false')


def _list_issue_labels(number):
    """Return the label-name strings currently on issue/PR `number` (issue #2117).

    Parses the labels-endpoint response in Python so a malformed shape degrades
    to an empty list rather than a bad managed-label decision: a non-array
    response, an entry with no string `name`, all resolve to "" contributing
    nothing. Raises on a gh/JSON failure — the caller absorbs it best-effort."""
    r = _run([GH, 'api', f'repos/{{owner}}/{{repo}}/issues/{number}/labels'])
    data = json.loads(r.stdout or '[]')
    if not isinstance(data, list):
        return []
    names = []
    for item in data:
        if isinstance(item, dict):
            name = item.get('name')
            if isinstance(name, str) and name:
                names.append(name)
    return names


def _add_managed_label(number, target, label_defined):
    """Add `target` to issue/PR `number`, creating its repo definition first when
    the add is refused because the label is undefined (issue #2117).

    Returns the updated `label_defined` flag so a caller reconciling both the
    issue and its PR makes at most ONE creation request across them. Each request
    is isolated: a failure breadcrumbs and returns rather than propagating."""
    def _post_add():
        _run([GH, 'api', '-X', 'POST',
              f'repos/{{owner}}/{{repo}}/issues/{number}/labels',
              '-f', f'labels[]={target}'])
    try:
        _post_add()
        return label_defined
    except Exception:
        # Adding a label the repo does not define is refused. Create the label
        # definition (once per run) and retry the add exactly once. A repo that
        # already defines the label never reaches here — the add above succeeds.
        if not label_defined:
            try:
                create_cmd = [GH, 'api', '-X', 'POST', 'repos/{owner}/{repo}/labels',
                              '-f', f'name={target}',
                              '-f', 'description=PRFlow run status (issue #2117)']
                color = _MANAGED_LABEL_COLORS.get(target)
                if color:
                    create_cmd += ['-f', f'color={color}']
                _run(create_cmd)
            except Exception as exc:
                # An "already exists" race or a genuine create failure: retry the
                # add regardless — the definition may now exist.
                sys.stderr.write(
                    f"workpad.py update: could not create managed label "
                    f"{target!r} ({exc.__class__.__name__}); retrying the add\n")
            label_defined = True
        try:
            _post_add()
        except Exception as exc:
            sys.stderr.write(
                f"workpad.py update: could not add managed label {target!r} to "
                f"#{number} ({exc.__class__.__name__}); status label not applied\n")
        return label_defined


def _reconcile_managed_label(number, target, label_defined):
    """Reconcile issue/PR `number`'s managed labels to exactly `target` (issue
    #2117). Removes every managed label that is not the target, then adds the
    target when missing. Best-effort PER REQUEST — a 404 removing a label that is
    not applied (the ordinary case for two of the three managed labels) must not
    abort the add that follows, so each call is caught on its own, never one
    catch around the whole reconciliation. Returns the updated `label_defined`."""
    try:
        current = _list_issue_labels(number)
    except Exception as exc:
        sys.stderr.write(
            f"workpad.py update: could not list labels on #{number} "
            f"({exc.__class__.__name__}); status label not reconciled there\n")
        return label_defined
    managed = [n for n in current if n in _MANAGED_STATUS_LABELS]
    # Already correct — the target present and nothing else managed: no write.
    if managed == [target]:
        return label_defined
    for lbl in managed:
        if lbl != target:
            try:
                _run([GH, 'api', '-X', 'DELETE',
                      f'repos/{{owner}}/{{repo}}/issues/{number}/labels/{lbl}'])
            except Exception as exc:
                # Per-request isolation: a removal failure (a 404 when the label
                # is not applied, or any transient error) must NOT abort the add
                # that follows. Breadcrumb it — a stale managed label left behind
                # is the only degradation, never a changed update outcome.
                sys.stderr.write(
                    f"workpad.py update: could not remove managed label {lbl!r} "
                    f"from #{number} ({exc.__class__.__name__}); continuing\n")
    if target not in current:
        label_defined = _add_managed_label(number, target, label_defined)
    return label_defined


def _mirror_status_labels(issue, status, *, pr_link=None, body=None):
    """Best-effort mirror after PATCH; failures never change the update outcome.
    No API requests when disabled. Status writes use the operand; PR-link-only
    writes read patched Status. Resolve PR from link, closing refs, then body."""
    try:
        if not _status_labels_enabled():
            return
        # An empty word (a --pr-link write on a body with no Status line) must NOT
        # reach the class map, which defaults an unknown word to 'interim' and
        # would mislabel the PR: skip and breadcrumb instead.
        word = status or _status_word_from_body(body or '')
        if not word:
            sys.stderr.write(
                f"workpad.py update: no Status word read from the workpad body "
                f"for issue #{issue}; status label not mirrored\n")
            return
        # Every class `_status_class` produces is a key here (it defaults to
        # 'interim'), so this subscript never misses in practice; a future
        # unmapped class raises KeyError into the absorber below rather than
        # silently mirroring no label.
        target = _STATUS_CLASS_TO_LABEL[_status_class(_status_glyph(word))]
        label_defined = _reconcile_managed_label(issue, target, False)
        # A link-named PR wins over the lookup: GitHub's closing-issue data can lag
        # right after PR creation, so `_resolve_open_pr_for_issue` can miss the PR
        # this write just linked.
        pr = _pr_number_from_link(pr_link)
        cause = ''
        if pr is None:
            pr, cause = _resolve_pr_for_mirror(issue, body)
        if not pr:
            sys.stderr.write(
                f"workpad.py update: no open PR resolved for issue #{issue} "
                f"({cause}); status label not mirrored to a PR\n")
            return
        _reconcile_managed_label(pr, target, label_defined)
    except Exception as exc:  # intentional best-effort absorber (see docstring)
        sys.stderr.write(
            f"workpad.py update: best-effort status-label mirror failed "
            f"({exc.__class__.__name__}); the workpad update itself is unaffected\n")


def _cmd_update_inner(args):
    # Resolve the workpad comment id AND its live body together. A cached id is
    # trusted only after a direct fetch verifies it; every miss falls back to the
    # shared paginated scan. Repository resolution rides `gh api`'s {owner}/{repo}
    # placeholders (gh fills them from the checkout at no API cost), so no
    # `gh repo view` call is made — and the scan reuses `_find_workpad_comment`,
    # which returns the whole comment object, so the id and body arrive in one
    # request and carry that helper's not-a-JSON-array guard.
    marker = _workpad_marker(args.marker)
    comment = None
    cached_id = _read_workpad_id_cache(args.issue, marker)
    if cached_id is not None:
        comment = _verify_cached_comment(cached_id, args.issue, marker)
    if comment is None:
        comment = _find_workpad_comment(
            'update id-lookup', '{owner}/{repo}', args.issue, marker)
    if comment is None:
        # Deliberately exit 1 (not cmd_id's exit-2 "scanned-clean-absent"): unlike
        # `id`, `update` has no create-fallback to disambiguate toward, so "absent"
        # here is a caller error (update before create), not a benign first-run
        # signal. Callers resolve create-vs-resume via `id` (which DOES split 2/1);
        # `update` only ever runs against an already-resolved workpad, so it does
        # not carry the exit-2 contract.
        sys.stderr.write(
            f"workpad.py update: no workpad found for issue #{args.issue}; "
            f"call `workpad.py create` first\n"
        )
        sys.exit(1)
    comment_id = comment['id']
    body = _comment_body_channel(comment)
    # Record the resolved id so the next call for this (issue, marker) can fetch it
    # directly. Best-effort: a cache-write failure never changes this call's outcome.
    # Skip the write on a verified cache hit (the id is unchanged) so this hot path —
    # called dozens of times per run — does not re-mkdir/re-write a byte-identical file.
    if cached_id is None or comment_id != cached_id:
        _write_workpad_id_cache(
            args.issue, marker, comment_id, _repo_from_issue_url(comment.get('issue_url')))

    # Compare live identity/Status with the hydration snapshot before mutation.
    # Exit 4 on mismatch; stale resets must not overwrite concurrent changes.
    if args.expect_comment_id is not None and str(comment_id) != str(args.expect_comment_id):
        sys.stderr.write(
            f"workpad.py update: precondition mismatch — expected comment id "
            f"{args.expect_comment_id} but the live workpad is comment "
            f"{comment_id} (concurrent delete/recreate). No mutation/PATCH made.\n"
        )
        sys.exit(4)
    if args.expect_status is not None:
        _live_word = _status_word_from_body(body)
        if _live_word.lower() != args.expect_status.strip().lower():
            sys.stderr.write(
                f"workpad.py update: precondition mismatch — expected Status "
                f"{args.expect_status!r} but the live workpad Status is "
                f"{_live_word!r} (concurrent status change / terminal backstop "
                f"transition). No mutation/PATCH made.\n"
            )
            sys.exit(4)

    # Failed-write buffering/replay (issue #1214). Capture THIS call's own
    # append-only content first, so a PATCH failure buffers exactly it — never the
    # replayed content `_plan_buffer_replay` is about to fold in. Then fold any
    # previously-buffered content for this comment into `args` so it replays on
    # this (successful) PATCH, idempotently.
    # Kept as raw lists symmetric with `_own_reflections`; `_buffer_failed_change`
    # applies the single empty-string filter for both.
    _own_notes = list(args.note or [])
    _own_reflections = list(args.reflection or [])
    _own_kind = args.reflection_kind or _DEFAULT_REFLECTION_KIND
    if args.reflection_file:
        # Capture every file payload for failure buffering, including file-only calls.
        # Memoized reads let mutation reuse stdin; invalid payloads still prevent PATCH.
        try:
            _own_reflections.extend(_reflection_file_payloads(args))
        except _UpdateError as e:
            sys.stderr.write(f"workpad.py update: {e}\n")
            sys.exit(1)
    if getattr(args, 'note_file', None):
        # A file-sourced note is buffered like an inline --note, and a repeated flag
        # preserves its payloads through a PATCH failure (issue #2076) — the twin of
        # the --reflection-file rescue above (issue #1813 mirrors #1214). The reads
        # are memoized, so `_apply_mutations` renders from the same text without
        # re-reading, which also keeps the `-`/stdin arm single-read.
        try:
            _own_notes.extend(_note_file_payloads(args))
        except _UpdateError as e:
            sys.stderr.write(f"workpad.py update: {e}\n")
            sys.exit(1)
    # Per-note budget (issue #2024): measured before the replay fold below, so a
    # buffer-replayed note is never re-measured (see _check_note_within_budget) —
    # re-measuring one would wedge the workpad permanently.
    try:
        for _n in _own_notes:
            _check_note_within_budget(_n)
    except _UpdateError as e:
        sys.stderr.write(f"workpad.py update: {e}\n")
        sys.exit(1)
    _buffer_safe_to_clear = _plan_buffer_replay(
        comment_id, body, args, _own_notes, _own_reflections)

    # `failed_ticks` collects *volatile* per-row tick misses (see _TickMatchError):
    # the call still applies and PATCHes every other mutation, then exits non-zero
    # naming the ticks that did not land. A *structural* _UpdateError still aborts
    # before any PATCH.
    failed_ticks = []
    try:
        body = _apply_mutations(body, args, failed_ticks)
    except _NoOpReplay as replay:
        # Pure replay: preserve the live body, skip PATCH, and emit the replay-specific
        # breadcrumb. Combined mutations never reach this arm; the class contract owns
        # the shared no-op semantics.
        if replay.kind == 'satisfied-ticks':
            sys.stderr.write(
                "workpad.py update: tick replay — every requested row is "
                "already ticked; no Last updated refresh, no PATCH.\n"
            )
        else:
            sys.stderr.write(
                "workpad.py update: checkpoint replay — all requested checkpoint "
                "key(s) already present; no Last updated refresh, no PATCH.\n"
            )
        # Reclaim the buffer on this arm too. Reaching here means the call carried no
        # effective mutation beyond a supported replay. If the replay above had folded
        # any note or reflection, this arm would not have been taken. A True flag here
        # therefore means every buffered item was already present in the live body:
        # reclaimable, and nothing is being dropped by clearing. Without this the
        # buffer file survives repeated replay calls until a later update collects it.
        if _buffer_safe_to_clear:
            _clear_workpad_buffer(comment_id)
        if args.print_body:
            sys.stdout.write(body)
        _emit_update_outcome('replay')
        return
    except _UpdateError as e:
        sys.stderr.write(f"workpad.py update: {e}\n")
        # A structural failure aborts before any PATCH — but volatile tick misses
        # collected before the abort would otherwise be dropped from this call's
        # output entirely. Echo them too so a combined call (a tick miss + a later
        # structural fault) reports BOTH faults, not just the structural one.
        if failed_ticks:
            _report_failed_ticks(
                failed_ticks,
                f"additionally, {len(failed_ticks)} tick(s) did not resolve before "
                f"the abort (no PATCH was made — re-send the whole call)",
            )
        sys.exit(1)

    # Write to a temp file and PATCH. The body always carries at least the
    # refreshed `Last updated`, so the PATCH is never a no-op even when every
    # requested tick was volatile. This path needs no leading-marker merge (the
    # one `cmd_patch` applies via `_merge_leading_markers`): `body` is mutated
    # from the live body re-fetched above, so a marker line it carries survives.
    tmp_path = _stage_body_bytes(body)
    global _UPDATE_PATCH_LANDED
    try:
        r = _run([
            GH, 'api', '-X', 'PATCH',
            f'repos/{{owner}}/{{repo}}/issues/comments/{comment_id}',
            '-F', f'body=@{tmp_path}',
            '--jq', '.body',
        ])
        # Mark the write observed on the statement after the PATCH returns, with
        # no cleanup between: the `finally` unlink below can raise EACCES/EIO,
        # and a flag set after it reports a landed PATCH as not-persisted.
        _UPDATE_PATCH_LANDED = True
    except (subprocess.CalledProcessError, OSError) as e:
        # The PATCH itself failed, so NO workpad change was persisted. Report any
        # volatile tick misses collected before the failure too — otherwise this
        # third exit path silently drops them (the very no-silent-loss invariant
        # this command establishes), leaving the operator unable to tell a clean
        # PATCH failure from one that also had unresolvable ticks.
        if failed_ticks:
            _report_failed_ticks(
                failed_ticks,
                f"the PATCH itself failed, so NO workpad change was persisted; "
                f"these {len(failed_ticks)} tick(s) had also not resolved",
            )
        # Buffer this call's OWN append-only content before failing (issue #1214),
        # so the note/reflection the PATCH dropped survives to be replayed by the
        # next successful call. Any previously-buffered records stay buffered (the
        # buffer is only cleared on a successful PATCH), so no content is lost.
        # `acs-remirror` sets `unbuffered_notes`: its note claims the criteria
        # replacement, which is not buffered, so a replay would claim it.
        _buf_path = _buffer_failed_change(
            comment_id, [] if getattr(args, 'unbuffered_notes', False) else _own_notes,
            _own_reflections, _own_kind)
        if _buf_path is not None:
            sys.stderr.write(
                f"workpad.py update: buffered this call's note/reflection content "
                f"to {_buf_path} for replay on the next successful update "
                f"(issue #1214).\n"
            )
        _fail('update patch', e)
    finally:
        tmp_path.unlink(missing_ok=True)
    # Headroom reading for the body this call PATCHed (issue #755). Written here —
    # after the `finally`, before anything else — so it reports on EVERY landed
    # PATCH including the volatile-tick-miss exit, and so a stderr write can never
    # raise inside the try above and mislabel a landed PATCH as a failed one. A call
    # that issued no PATCH (a replay, a refusal) reaches no line at all, so the line's
    # presence means a write landed.
    sys.stderr.write(_update_headroom_line(_byte_len(body)))
    # The PATCH succeeded: drop the buffer file ONLY when `_plan_buffer_replay`
    # reported that every buffered item is now accounted for (folded into this
    # body or already present). When a buffered item could not be folded — its
    # target section was absent from this (truncated/malformed) body — the buffer
    # is left intact so a later healthy body replays it, never dropping content
    # along with the file. Idempotency is guaranteed by the presence check, so a
    # retained-and-later-replayed item is replay-and-skip, never a duplicate.
    if _buffer_safe_to_clear:
        _clear_workpad_buffer(comment_id)
    # Best-effort mirror of a terminal stop to the issue's open PR (issue #2060). Placed
    # after the workpad PATCH has landed so a mirror failure cannot change this update's
    # own outcome; the helper swallows every failure internally.
    _mirror_text = _stopped_note_text_for_mirror(args, _own_notes, _own_reflections)
    if _mirror_text:
        _mirror_stopped_note_to_pr(args.issue, _mirror_text, body=body)
    # Mirror Status onto managed labels after the PATCH (issue #2117; --pr-link
    # trigger #252) so a label failure can't alter this update's outcome. Every
    # trigger passes the patched body: a --status-only write needs it for the
    # workpad `**PR:**` line fallback (issue #626), which is the only way the mirror
    # reaches a PR whose closing references do not list the issue.
    if args.status or args.pr_link:
        _mirror_status_labels(
            args.issue, args.status, pr_link=args.pr_link, body=body)
    # Issue #814: the patched body is echoed only under `--print-body`, or on the
    # volatile-tick-miss path below. This one statement is reached by BOTH the clean
    # return and the miss exit (the `failed_ticks` branch is evaluated after it), so
    # a flag-only condition here would also silence the miss path — which keeps its
    # echo deliberately, because the failure-isolation contract requires the caller
    # to re-resolve a section-scoped checkbox index before re-ticking and the body is
    # the row inventory that resolution reads.
    if args.print_body or failed_ticks:
        sys.stdout.write(r.stdout)

    # On successful PATCH, read Status from the response through the shared reader.
    # Distinguish empty response, missing Status and resolved value. Only exit-0
    # paths emit a success breadcrumb; tick-miss paths still need the read-back.
    _status_clause = ''
    _live = ''
    _read_back = ''
    if args.status:
        if not r.stdout:
            _read_back = '(empty response)'
        else:
            _live = _status_value_from_body(r.stdout)
            _read_back = _live or '(not found)'
        _status_clause = f"; Status: {_read_back}"
    if not failed_ticks:
        sys.stderr.write(
            f"workpad.py update: PATCHed comment {comment_id}{_status_clause}\n"
        )
    # Compare the read-back once for both outcome paths. Warn on mismatch even
    # when ticks missed; the caller owns remediation after a successful PATCH.
    _status_unverified = False
    if args.status:
        _want = _strip_status_glyph(args.status).strip().lower()
        _got = _strip_status_glyph(_live).strip().lower()
        if _want != _got:
            _status_unverified = True
            sys.stderr.write(
                f"workpad.py update: WARNING: the PATCH response reads Status "
                f"{_got or _read_back!r}, not the requested {_want!r} — the write "
                f"may not have landed; follow up with a --status-only update.\n"
            )

    # Volatile tick failures: the PATCH landed (other mutations applied), but
    # report each unresolved tick to stderr and exit non-zero so the orchestrator
    # sees exactly which tick(s) failed. The body PATCHed, so the caller must
    # re-tick ONLY the named row(s) — NOT re-send the whole call (its --status/
    # --note/--reflection already landed; re-sending would double-write notes).
    if failed_ticks:
        _report_failed_ticks(
            failed_ticks,
            f"PATCHed, but {len(failed_ticks)} tick(s) did not resolve (the call's "
            f"other mutations were applied — re-tick only these row(s), do not "
            f"re-send the call)",
        )
        _emit_update_outcome(
            'landed-partial-ticks-status-unverified' if _status_unverified
            else 'landed-partial-ticks'
        )
        sys.exit(1)

    _emit_update_outcome(
        'landed-status-unverified' if _status_unverified else 'landed'
    )


def cmd_compact(args):
    """Move oldest unprotected bullets to the newest usable overflow, else a new comment.
    Write overflow before PATCH so failures duplicate text rather than lose it.
    Exit 0: compacted or already low; 1: structural refusal; 2: clean absence;
    3: API/read/PATCH failure; 5: unreachable compaction. A post-overflow failure
    names the comment retaining the moved text."""
    marker = _workpad_marker(args.marker)
    repo = _repo_full(api_fail_code=3)
    c = _find_workpad_comment('compact', repo, args.issue, marker, api_fail_code=3)
    if c is None:
        sys.stderr.write(
            f"workpad.py compact: no workpad comment on issue #{args.issue} "
            f"(marker scan clean-absent); nothing to compact\n")
        sys.exit(2)
    if 'id' not in c:
        _fail('compact',
              f"workpad comment on issue #{args.issue} carries no id field "
              f"(malformed comments response); cannot compact", code=3)
    body = _comment_body_channel(c)
    nbytes = _byte_len(body)
    if nbytes <= _COMPACT_LOW_WATER_BYTES:
        sys.stdout.write(
            f"workpad-bytes: {nbytes}/{_COMMENT_BYTE_LIMIT}; at or below the "
            f"{_COMPACT_LOW_WATER_BYTES}-byte compaction low watermark — no comment "
            f"posted, no PATCH made\n")
        return
    # Everything that can refuse is decided BEFORE the comment is written, so a
    # refusal costs no comment and a written comment is always followed by a PATCH
    # attempt.
    status_line = _compact_status_line(body)
    if status_line is None:
        sys.stderr.write(
            "workpad.py compact: the workpad carries no `**Status:**` line to copy "
            "onto the overflow comment, which is what keeps a mis-selected read "
            "parseable; refusing. No comment posted, no PATCH made.\n")
        sys.exit(1)
    lines = body.split('\n')
    if _compact_progress_region(lines) is None:
        sys.stderr.write(
            "workpad.py compact: the workpad does not present exactly one "
            "`## Progress` section, so the accounting row has no home; refusing. "
            "No comment posted, no PATCH made.\n")
        sys.exit(1)
    selected, projected = _compact_plan(body)
    if selected == []:
        sys.stderr.write(
            f"workpad.py compact: cannot compact the {nbytes}-byte workpad — no "
            f"bullet is movable: every bullet carries a marker, is a checkbox row, "
            f"or sits outside `## Progress` and `{_SUBSECTION_HEADINGS['notes']}`. "
            f"No comment posted, no PATCH made.\n")
        sys.exit(5)
    if selected is None:
        sys.stderr.write(
            f"workpad.py compact: cannot compact — moving every movable bullet "
            f"still leaves {projected} bytes, over the "
            f"{_compact_ceiling(nbytes)}-byte ceiling (the smaller of the body's "
            f"{nbytes} bytes and {_COMPACT_TARGET_BYTES}, less the "
            f"{_COMPACT_ACCOUNTING_RESERVE}-byte accounting reserve). No comment "
            f"posted, no PATCH made.\n")
        sys.exit(5)
    overflow = _compose_overflow_comment(marker, status_line, selected)
    if _byte_len(overflow) > _COMMENT_BYTE_LIMIT:
        sys.stderr.write(
            f"workpad.py compact: cannot compact — the assembled overflow comment "
            f"would be {_byte_len(overflow)} "
            f"bytes, over GitHub's {_COMMENT_BYTE_LIMIT}-byte limit, and one "
            f"compaction posts one comment. No comment posted, no PATCH made.\n")
        sys.exit(5)
    dropped = {i for first, stop, _ in selected for i in range(first, stop)}
    kept = [ln for i, ln in enumerate(lines) if i not in dropped]
    kept_region = _compact_progress_region(kept)
    if kept_region is None:  # defensive: removing bullets cannot remove a heading
        sys.stderr.write(
            "workpad.py compact: the post-removal body no longer presents one "
            "`## Progress` section; refusing. No comment posted, no PATCH made.\n")
        sys.exit(1)
    moved_bytes = sum(_byte_len(text) for _, _, text in selected)

    reuse = _compose_overflow_append(
        _find_workpad_comment('compact', repo, args.issue, _COMPACT_OVERFLOW_MARKER,
                              api_fail_code=3, collect_all=True),
        marker, status_line, selected)
    url = None
    if reuse is not None:
        try:
            _patch_comment_body(repo, reuse[0]['id'], reuse[1])
            url = reuse[0]['html_url']
        except (_UpdateError, subprocess.CalledProcessError, OSError) as e:
            sys.stderr.write(
                f"workpad.py compact: appending to the overflow comment "
                f"{reuse[0]['html_url']} failed or may not have landed "
                f"({_gh_error_detail(e)}); posting a new overflow comment instead. "
                f"Check that comment for duplicated bullets.\n")
    if url is None:
        posted = _post_issue_comment('compact', args.issue, overflow, api_fail_code=3)
        url = next((ln.strip() for ln in reversed(posted.split('\n'))
                    if _COMMENT_URL_RE.search(ln.strip())), None)
        if url is None:
            # `gh issue comment` is documented to print the new comment's URL. Without
            # it the comment may already exist on the issue, so the workpad is left
            # byte-identical rather than PATCHed against a comment we cannot cite.
            sys.stderr.write(
                "workpad.py compact: gh printed no comment URL, so the overflow comment "
                "may or may not have been posted; the workpad is left byte-identical. "
                "Inspect the issue before retrying. Raw stdout:\n")
            sys.stderr.write(posted)
            sys.exit(3)

    first, stop = kept_region
    content = _append_progress_note(
        '\n'.join(kept[first:stop]),
        _compact_accounting_note(len(selected), moved_bytes, url),
        datetime.datetime.now(datetime.timezone.utc).strftime('%H:%M:%S'),
        None)
    new_body = '\n'.join(kept[:first] + content.split('\n') + kept[stop:])
    try:
        _patch_comment_body(repo, c['id'], new_body)
    except (_UpdateError, subprocess.CalledProcessError, OSError) as e:
        sys.stderr.write(
            f"workpad.py compact: the overflow comment WAS written at {url}, but the "
            f"workpad PATCH failed or may not have landed ({_gh_error_detail(e)}); "
            f"every moved bullet is in that comment, so nothing is lost. Inspect the "
            f"workpad: if it is unchanged, re-run compact once the failure is "
            f"resolved, or remove the moved bullets from that comment.\n")
        sys.exit(3)
    sys.stdout.write(json.dumps({
        "issue": args.issue,
        "comment_id": c['id'],
        "overflow_comment": url,
        "moved_bullets": len(selected),
        "moved_bytes": moved_bytes,
        "bytes_before": nbytes,
        "bytes_after": _byte_len(new_body),
        "target": _COMPACT_LOW_WATER_BYTES,
    }) + "\n")
_COMPLETION_VALIDATOR_CACHE = None


def _load_completion_validator():
    """Lazily cache the sibling validator import; return None for standalone copies."""
    global _COMPLETION_VALIDATOR_CACHE
    if _COMPLETION_VALIDATOR_CACHE is not None:
        return _COMPLETION_VALIDATOR_CACHE
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'check-completion-evidence.py')
    if not os.path.exists(path):
        return None
    try:
        spec = importlib.util.spec_from_file_location(
            '_devflow_completion_evidence', path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception:
        return None
    _COMPLETION_VALIDATOR_CACHE = mod
    return mod


def _devflow_repo_root(args=None) -> str:
    """The repository root the completion-evidence gate anchors on: an explicit
    `--repo-root`, else the git top-level, else cwd. Reuses the module's #295
    `_repo_root()` helper (the Windows-safe native-git resolver) rather than
    re-spawning `git rev-parse`."""
    explicit = getattr(args, 'repo_root', None) if args is not None else None
    return explicit or _repo_root() or os.getcwd()


def _git_head_or_unestablished(root: str) -> str:
    """The full 40-lowercase-hex HEAD via `git rev-parse HEAD` in `root`, or the
    literal `unestablished` when git cannot answer (not a git tree, git absent, or a
    branch with no commit). Never raises: the record stamps the head as unestablished
    rather than aborting."""
    try:
        r = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=root,
                            capture_output=True, encoding='utf-8')
    except Exception as e:
        # Not only OSError: a non-UTF-8 git output raises UnicodeDecodeError, and the
        # docstring promises this never raises (parity with _git_root_error_suffix).
        sys.stderr.write(
            "workpad.py: verification-evidence head unestablished — git gave no "
            f"usable answer ({e!r}); recording head=unestablished\n")
        return _VERIFICATION_EVIDENCE_HEAD_UNESTABLISHED
    sha = (r.stdout or '').strip()
    if r.returncode != 0 or not re.fullmatch(r'[0-9a-f]{40}', sha):
        # Distinct from the could-not-run arm above: git ran but answered nothing usable
        # (no commit yet, not a git tree, malformed output).
        sys.stderr.write(
            "workpad.py: verification-evidence head unestablished — `git rev-parse "
            f"HEAD` in {root!r} gave rc={r.returncode} (no commit / not a git tree); "
            "recording head=unestablished\n")
        return _VERIFICATION_EVIDENCE_HEAD_UNESTABLISHED
    return sha


def _reset_resume_status_inner(args, marker: str) -> str:
    """The shared resume reset's core, wrapped best-effort by cmd_reset_resume_status.

    Idempotent: only a TERMINAL live Status is reset. On a terminal Status it records
    the prior word into the prior-status marker (never overwriting an existing one),
    rewrites Status to `Setup`, PATCHes the body, then fires the existing
    status→label mirror. Returns an outcome token; a resolve/read/write fault raises
    into the caller's absorber."""
    repo = _repo_full(api_fail_code=3)
    c = _find_workpad_comment(
        'reset-resume-status', repo, args.issue, marker, api_fail_code=3)
    if c is None:
        return 'NO_WORKPAD'
    comment_id = c['id']
    body = c.get('body') or ''
    word = _status_word_from_body(body)
    glyph = _status_glyph(word) if word else ''
    # Idempotence: an interim word (or no Status line) is already the live state, so
    # a second invocation after a first reset writes nothing and leaves the recorded
    # marker untouched — it never reaches the terminal path below.
    if glyph not in _TERMINAL_STATUS_CLASS_BY_GLYPH:
        return f'NOOP {word or "(none)"}'
    now_dt = datetime.datetime.now(datetime.timezone.utc)
    # Rewrite the Status and Last-updated lines (both in the front matter) first.
    new_body, n = _STATUS_RE.subn(
        f'**Status:** {_status_glyph("Setup")} Setup', body, count=1)
    if n == 0:
        # A terminal glyph was read from a Status line, so this cannot miss in
        # practice; fail closed into the absorber rather than PATCH an unchanged body.
        raise RuntimeError('Status line not found while resetting')
    new_body, _ = _LAST_UPDATED_RE.subn(
        f"**Last updated:** {now_dt.strftime('%Y-%m-%d %H:%M UTC')}", new_body, count=1)
    preamble, sections = _split_sections(new_body)
    idx = _find_section(sections, 'Progress')
    # Without a ## Progress section the prior word cannot be carried forward, so
    # resetting Status now would make Phase 1.3 misclassify the terminal re-trigger
    # as mid-flight. Leave the workpad untouched (no PATCH) rather than reset unsafely.
    if idx is None:
        sys.stderr.write(
            "workpad.py reset-resume-status: workpad carries no '## Progress' section, "
            "so the prior status cannot be recorded; status not reset (run unaffected)\n")
        return 'UNAVAILABLE no-progress-section'
    heading, content = sections[idx]
    if not _prior_status_marker_payloads(content):
        note = (f'resume reset: prior status {word} '
                f'{_checkpoint_marker(_PRIOR_STATUS_MARKER_KEY_PREFIX + word)}')
        # The tool composes this prior-status marker itself, so it is admitted by the
        # explicit opt-in rather than refused by the widened note-text guard (issue #321).
        content = _append_progress_note(
            content, note, now_dt.strftime('%H:%M:%S'), 'Setup',
            reserved_marker_ok=True)
        sections[idx] = (heading, content)
    new_body = _join_sections(preamble, sections)
    # gh api -X PATCH can return success over an unchanged body, so verify the reset
    # landed from the echoed response before claiming RESET or firing the mirror —
    # else the label could read Implementing while the body still reads terminal.
    resp = _patch_comment_body(repo, comment_id, new_body)
    reset_word = _status_word_from_body(resp or '')
    if not reset_word or _status_glyph(reset_word) in _TERMINAL_STATUS_CLASS_BY_GLYPH:
        sys.stderr.write(
            "workpad.py reset-resume-status: the reset PATCH did not land (response "
            "still reads terminal or was empty); status not reset and label mirror not "
            "fired (run unaffected)\n")
        return 'UNAVAILABLE patch-unverified'
    # Mirror the label only after the reset is confirmed; the Status word is reset
    # above even when the status_labels feature is disabled and the mirror no-ops.
    _mirror_status_labels(args.issue, 'Setup', body=new_body)
    return f'RESET {word}'


def cmd_reset_resume_status(args):
    """Best-effort terminal-to-interim reset with prior-status record and label mirror.
    Print RESET <word>, NOOP <word>, NO_WORKPAD, or UNAVAILABLE <reason>; always exit 0."""
    marker = _workpad_marker(args.marker)
    try:
        outcome = _reset_resume_status_inner(args, marker)
    except SystemExit as e:
        # _repo_full / _find_workpad_comment exit via _fail on a transport/auth
        # failure; convert that to the best-effort warn-and-continue contract.
        if e.code in (None, 0):
            raise
        sys.stderr.write(
            "workpad.py reset-resume-status: best-effort workpad resolve/read failed "
            f"(exit {e.code}); the workpad status was not reset (run unaffected)\n")
        print('UNAVAILABLE resolve-or-read-failed')
        return
    except Exception as exc:  # intentional best-effort absorber (see docstring)
        sys.stderr.write(
            "workpad.py reset-resume-status: best-effort reset failed "
            f"({exc.__class__.__name__}); the workpad status was not reset "
            "(run unaffected)\n")
        print(f'UNAVAILABLE {exc.__class__.__name__}')
        return
    print(outcome)


def cmd_prior_status(args):
    """Print one prior terminal word without the body.
    Exit 0: one valid marker; 1: absent/garbled/duplicated marker;
    2: missing workpad or sole Progress section; 3: transient read/repo failure.
    Keep transient failure distinct so callers do not misclassify a reset run."""
    marker = _workpad_marker(args.marker)
    c = _find_workpad_comment(
        'prior-status', _repo_full(api_fail_code=3), args.issue, marker,
        api_fail_code=3,
    )
    if c is None:
        sys.stderr.write(
            f"workpad.py prior-status: no workpad comment carrying {marker!r} on "
            f"issue #{args.issue}; the prior status could not be established\n"
        )
        sys.exit(2)
    content = _progress_content_or_none(c.get('body') or '')
    if content is None:
        sys.stderr.write(
            "workpad.py prior-status: the workpad does not carry exactly one "
            "'## Progress' section (absent or duplicated); the prior status could "
            "not be established\n"
        )
        sys.exit(2)
    # A duplicated or garbled marker set (len != 1) reads as absent, so a resume
    # classification falls back to the live Status rather than trusting a bad marker.
    words = _prior_status_marker_payloads(content)
    if len(words) != 1:
        sys.stderr.write(
            f"workpad.py prior-status: found {len(words)} prior-status markers "
            f"(expected exactly 1); the caller falls back to the live Status\n"
        )
        sys.exit(1)
    print(words[0])
    sys.exit(0)


def _validate_ci_evidence(args, payload: str) -> None:
    """Validate a specific CI-derived completion-evidence marker payload.

    Raises a structural `_UpdateError` (no PATCH) on an absent validator sibling, an
    internal validator failure, or a non-pass verdict. Returns None on a clean pass.
    Mirrors `_validate_flight_key`'s failure shape."""
    validator = _load_completion_validator()
    if validator is None or not hasattr(validator, 'validate_implement_completion_ci'):
        # The standalone-copy arm (or an older sibling without the CI entry point):
        # fail closed BEFORE any PATCH with the missing-evidence token.
        raise _UpdateError(
            "completion evidence [missing-evidence]: the completion-evidence "
            "validator module (check-completion-evidence.py) with a CI-derived "
            "entry point is not available beside this workpad.py copy, so a "
            "--status Complete write cannot be backed by CI-derived evidence. "
            "No PATCH was made."
        )
    record = _decode_ci_payload(payload)
    root = _devflow_repo_root(args)
    try:
        token, detail = validator.validate_implement_completion_ci(record, root)
    except Exception as e:
        raise _UpdateError(
            f"completion evidence: the CI validator raised an internal error "
            f"({e.__class__.__name__}); treating as unestablished. No PATCH was made."
        )
    if token != 'pass':
        raise _UpdateError(
            f"completion evidence rejected [{token}]: {detail}. No PATCH was made."
        )


def _validate_cloud_ci_evidence(args, payload: str) -> None:
    """Validate a specific cloud-CI completion-evidence marker payload (issue #403).

    Raises a structural `_UpdateError` (no PATCH) on an absent validator sibling (or one
    without the cloud-CI entry point), an internal validator failure, or a non-pass
    verdict. Returns None on a clean pass. Mirrors `_validate_ci_evidence`'s shape."""
    validator = _load_completion_validator()
    if validator is None or not hasattr(
            validator, 'validate_implement_completion_cloud_ci'):
        raise _UpdateError(
            "completion evidence [missing-evidence]: the completion-evidence "
            "validator module (check-completion-evidence.py) with a cloud-CI entry "
            "point is not available beside this workpad.py copy, so a --status "
            "Complete write cannot be backed by cloud-CI evidence. No PATCH was made."
        )
    record = _decode_ci_payload(payload)
    root = _devflow_repo_root(args)
    try:
        token, detail = validator.validate_implement_completion_cloud_ci(record, root)
    except Exception as e:
        raise _UpdateError(
            f"completion evidence: the cloud-CI validator raised an internal error "
            f"({e.__class__.__name__}); treating as unestablished. No PATCH was made."
        )
    if token != 'pass':
        raise _UpdateError(
            f"completion evidence rejected [{token}]: {detail}. No PATCH was made."
        )


def _utc_now_compact() -> str:
    """The current UTC instant in colon-free basic-ISO form (`YYYYMMDDTHHMMSSZ`).

    The review-coverage anchor's write-time (issue #1510) rides the colon-joined
    payload, so it takes this spelling rather than the `:`-bearing ISO form `cmd_now`
    renders."""
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')


def _recompute_diff_facts(anchor_head, base_ref, repo_root):
    """Measure the anchored head against base_ref (else origin/HEAD) using git.
    Return resolved/reason/lines/files/paths. Missing head/base, shallow/unrelated
    history, failed git calls or malformed rows make the result unestablished."""
    def _unresolved(reason):
        return {'resolved': False, 'reason': reason,
                'lines': 0, 'files': 0, 'paths': []}

    if not anchor_head or anchor_head == _REVIEW_COVERAGE_ANCHOR_UNESTABLISHED:
        return _unresolved(
            'the reviewed head is unestablished, so the diff it was recorded over '
            'cannot be measured')

    def _git(argv):
        return subprocess.run(
            ['git', *argv], cwd=repo_root, check=True,
            capture_output=True, encoding='utf-8').stdout

    try:
        # A SHALLOW repository has no trustworthy merge base (issue #802): a graft makes
        # the base tip look parentless, so `git merge-base` does not fail — it answers
        # with a far older ancestor reached around the boundary, and the diff below then
        # counts every commit merged into the base since. Refuse to measure rather than
        # publish that number; anything but a literal `false` (an unparseable answer, an
        # older git without the flag exits non-zero into the handler) is not a proof of
        # full history.
        if _git(['rev-parse', '--is-shallow-repository']).strip() != 'false':
            return _unresolved(
                'the repository is a shallow clone, so the merge base with the '
                'reviewed head cannot be trusted (deepen it with git fetch '
                '--unshallow, or check out with fetch-depth: 0)')
        # `_git` runs check=True, so an unreadable base (origin/HEAD unset) or an
        # unresolvable merge base (unrelated histories on a depth-limited checkout)
        # raises here and is caught below as unresolved — no separate empty-value guard
        # is reachable after it.
        base = base_ref or _git(
            ['symbolic-ref', '--short', 'refs/remotes/origin/HEAD']).strip()
        merge_base = _git(['merge-base', anchor_head, base]).strip()
        files, lines = _parse_numstat_counts(
            _git(['diff', '--numstat', merge_base, anchor_head]))
        paths = [p for p in _git(
            ['diff', '--name-only', '-z', merge_base, anchor_head]).split('\0') if p]
    except (subprocess.CalledProcessError, OSError, ValueError) as e:
        return _unresolved(f'the diff measurement did not resolve ({e})')
    return {'resolved': True, 'reason': '',
            'lines': lines, 'files': files, 'paths': paths}


def _review_coverage_base_ref(repo_root):
    """Return (origin/configured-base, None) or (None, diagnostic).
    Read config in-process at repo_root. Missing/null/empty base defaults to main;
    wrong types, non-object config and unreadable content remain unestablished."""
    base = repo_root if repo_root is not None else str(Path.cwd())
    config_file = Path(_resolve_state_dir(base)) / 'config.json'
    try:
        with config_file.open(encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return 'origin/main', None
    except (OSError, ValueError, RecursionError) as e:
        # ValueError covers json.JSONDecodeError AND the UTF-16LE-BOM
        # UnicodeDecodeError (the PowerShell 5.x `>` redirection shape).
        return None, f"could not read {str(config_file)!r} ({e})"
    if not isinstance(data, dict):
        return None, (
            f"the top level of {str(config_file)!r} is not a JSON object")
    if 'base_branch' not in data:
        return 'origin/main', None
    value = data['base_branch']
    if value is None or value == '':
        return 'origin/main', None
    if not isinstance(value, str):
        return None, (
            f"base_branch in {str(config_file)!r} is "
            f"{type(value).__name__}, not a string")
    return f'origin/{value}', None


def _reuse_issue_digest(issue):
    """(sha256-hex, None) of the live issue body, or (None, reason).

    Line endings are canonicalized and trailing newlines dropped, so a Windows
    runner and gh's `-q` trailing newline cannot turn one body into two digests."""
    try:
        r = _run([GH, 'issue', 'view', str(issue), '--json', 'body', '-q', '.body'])
    except (subprocess.CalledProcessError, OSError) as e:
        return None, f'the issue body could not be read ({e})'
    text = (r.stdout or '').replace('\r\n', '\n').rstrip('\n')
    return hashlib.sha256(text.encode('utf-8')).hexdigest(), None


def _reuse_candidate(head, repo_root):
    """({'head', 'merge_base'}, None) for `head` against the configured base, or
    (None, reason). Both SHAs are full 40-hex values resolved by git."""
    base_ref, err = _review_coverage_base_ref(repo_root)
    if err is not None:
        return None, f'the base branch could not be resolved ({err})'

    def _git(argv):
        return subprocess.run(
            ['git', *argv], cwd=repo_root, check=True,
            capture_output=True, encoding='utf-8').stdout.strip()

    try:
        full_head = _git(['rev-parse', '--verify', f'{head}^{{commit}}'])
        merge_base = _git(['merge-base', full_head, base_ref])
    except (subprocess.CalledProcessError, OSError) as e:
        return None, f'the reviewed head or its merge-base did not resolve ({e})'
    if not (_SHA40_RE.match(full_head) and _SHA40_RE.match(merge_base)):
        return None, 'git printed a head or merge-base that is not a 40-hex SHA'
    return {'head': full_head, 'merge_base': merge_base}, None


def _reuse_evaluate(progress_content: str, kind: str, issue, repo_root):
    """Return (result, detail, record) for current-input reuse.
    Results distinguish match, absent, duplicate, malformed, incomplete, mismatch
    and unestablished; an unreadable input is no match."""
    state, record = _reuse_record(progress_content, kind)
    if state != 'ok':
        return state, '', None
    if kind == 'review':
        unticked = _unticked_review_rows(progress_content)
        if unticked:
            return 'incomplete', ','.join(unticked), None
    digest, err = _reuse_issue_digest(issue)
    if err is not None:
        return 'unestablished', err, None
    if kind == 'review':
        candidate, err = _reuse_candidate('HEAD', repo_root)
        if err is not None:
            return 'unestablished', err, None
        if candidate['head'] != record['head']:
            return 'mismatch', 'head', record
        if candidate['merge_base'] != record['merge_base']:
            return 'mismatch', 'merge-base', record
    if digest != record['digest']:
        return 'mismatch', 'issue-body', record
    return 'match', '', record


def cmd_reuse_check(args):
    """Answer whether a recorded plan or review is reusable now (issue #616).

    Exit 0 on a match, 1 when there is nothing reusable (absent, duplicate,
    malformed, incomplete, mismatch), 2 when the answer is unestablished: the workpad or
    issue body is unreadable, or, for `review`, the base-branch config or git is.
    Prints one `reuse-check:` line, except that a failed GitHub repository or
    comment lookup exits 2 with only a stderr error; never prints the body."""
    marker = _workpad_marker(args.marker)
    c = _find_workpad_comment(
        'reuse-check', _repo_full(api_fail_code=2), args.issue, marker,
        api_fail_code=2,
    )
    content = _progress_content_or_none(c.get('body') or '') if c else None
    if content is None:
        print(f'reuse-check: kind={args.kind} result=unestablished '
              'reason=workpad-unreadable')
        sys.exit(2)
    result, detail, record = _reuse_evaluate(
        content, args.kind, args.issue, _repo_root())
    line = f'reuse-check: kind={args.kind} result={result}'
    if result == 'mismatch':
        line += f' field={detail}'
    elif result == 'incomplete':
        line += f' unticked={detail.replace(" ", "-")}'
    elif result == 'unestablished':
        line += ' reason=input-unresolved'
        sys.stderr.write(f'workpad.py reuse-check: {detail}\n')
    elif result == 'match' and args.kind == 'review':
        line += (f" verdict={record['verdict']} checklist={record['checklist']}"
                 f" head={record['head']}")
    print(line)
    sys.exit(0 if result == 'match' else 2 if result == 'unestablished' else 1)


def _validate_flight_key(args, flight_key: str) -> None:
    """Validate a specific completion flight key against its canonical record.

    Raises a structural `_UpdateError` (no PATCH) on a malformed key, an absent
    validator sibling, an internal validator failure, or a non-pass verdict.
    Returns None on a clean pass."""
    if not isinstance(flight_key, str) or not _COMPLETION_FLIGHT_KEY_RE.match(flight_key):
        raise _UpdateError(
            f"completion evidence: flight key {flight_key!r} is malformed "
            f"(expected a hex verification-flight key). No PATCH was made."
        )
    validator = _load_completion_validator()
    if validator is None:
        # The standalone-copy arm: fail closed BEFORE any PATCH with the validator's
        # own missing-evidence token and a detail naming the absent sibling module.
        raise _UpdateError(
            "completion evidence [missing-evidence]: the completion-evidence "
            "validator module (check-completion-evidence.py) is not available beside "
            "this workpad.py copy, so a --status Complete write cannot be backed by "
            "verification evidence. No PATCH was made."
        )
    root = _devflow_repo_root(args)
    record_path = os.path.join(root, _VERIFICATION_FLIGHT_DIRNAME, flight_key + '.json')
    claim_identity = getattr(args, 'claim_identity', None)
    try:
        token, detail = validator.validate_implement_completion(
            record_path, root, claim_identity)
    except Exception as e:
        raise _UpdateError(
            f"completion evidence: the validator raised an internal error "
            f"({e.__class__.__name__}); treating as unestablished. No PATCH was made."
        )
    if token != 'pass':
        raise _UpdateError(
            f"completion evidence rejected [{token}]: {detail}. No PATCH was made."
        )


def _completion_evidence_verdict(args, progress_content: str) -> None:
    """Validate exactly one marker across flight, local-CI and cloud-CI families.
    Re-derive current candidate identity unless claim-identity explicitly pins it.
    Dispatch to the family validator; missing/duplicate/stale/nonpassing evidence
    raises structural _UpdateError before PATCH."""
    keys = _completion_marker_keys(progress_content)
    ci_payloads = _completion_ci_marker_payloads(progress_content)
    cloud_ci_payloads = _completion_cloud_ci_marker_payloads(progress_content)
    total = len(keys) + len(ci_payloads) + len(cloud_ci_payloads)
    if total == 0:
        raise _UpdateError(
            "refusing to finalize Status: Complete — no completion-evidence marker "
            "of any family present [missing-evidence]. Record an in-env "
            "verification flight with `workpad.py update <issue> "
            "--record-completion-evidence <flight-key>`, or (local/interactive tier, "
            "issue #1611) a CI reading with `workpad.py update <issue> "
            "--record-completion-evidence-ci <head-sha> <tier> <run-url> "
            "--completion-ci-check <name> <conclusion> ...`, or (cloud CI mode, issue "
            "#403) `workpad.py update <issue> --record-completion-evidence-cloud-ci "
            "<record.json>`, after the run's verification is established. If no final "
            "verification command is configured, name one in "
            "`.prflow/skill-extensions/implement.md`; if a verification flight ran, check "
            "that `.prflow/tmp/` is git-ignored and that the command writes nothing into "
            "the checkout. No PATCH was made."
        )
    if total > 1:
        raise _UpdateError(
            "refusing to finalize Status: Complete — "
            f"{total} completion-evidence markers present (counted across the "
            "verification-flight, CI-derived, and cloud-CI families); exactly one is "
            "required [missing-evidence]. No PATCH was made."
        )
    if keys:
        _validate_flight_key(args, keys[0])
    elif ci_payloads:
        _validate_ci_evidence(args, ci_payloads[0])
    else:
        _validate_cloud_ci_evidence(args, cloud_ci_payloads[0])


def _terminal_complete_gate(sections, args) -> list[str]:
    """Validate the post-mutation self-record before a Complete PATCH; never modify rows.
    Unticked non-post-merge ACs fail. Pending AC mirroring and unticked Plan rows warn.
    Require current completion evidence, required artifacts, extension records,
    and review coverage unless explicitly human-waived. Absent AC/Plan sections
    contribute nothing; each delegated gate owns its other missing-state rules."""
    # Completion-evidence gate first: it is the strictest precondition and its
    # failure is the one issue #1087 exists to enforce. `args` is REQUIRED (never
    # defaulted) so the gate can never be silently skipped by an argument omission —
    # a Complete write without the evidence check would fail open on exactly the
    # guarantee this change adds.
    prog_idx = _find_section(sections, 'Progress')
    prog_content = sections[prog_idx][1] if prog_idx is not None else ''
    _completion_evidence_verdict(args, prog_content)
    _required_artifact_verdict(prog_content)
    if getattr(args, 'review_waived_by', None) is None:
        _review_coverage_verdict(prog_content)
    _extension_row_verdict(prog_content)
    ac_idx = _find_section(sections, 'Acceptance Criteria')
    if ac_idx is not None:
        ac_content = sections[ac_idx][1]
        non_pm, _pm = _unticked_rows(ac_content)
        if non_pm:
            rows = '\n'.join(f'    - [ ] {t}' for t in non_pm)
            raise _UpdateError(
                "refusing to finalize Status: Complete — "
                f"{len(non_pm)} non-post-merge Acceptance Criteria row(s) still "
                "unticked (tick each once its work is real, or route the run to "
                f"Blocked, before finalizing):\n{rows}"
            )
        # Fail-open guard: no unticked rows can mean the section was never mirrored
        # (still the `new-body` placeholder), not that every AC is satisfied. Warn
        # (non-blocking) so a Complete finalize over an un-mirrored self-record is
        # surfaced rather than passing silently. A genuinely AC-less issue carries
        # the DISTINCT `_(none provided in issue body)_` sentinel, so it is unaffected.
        if _AC_PENDING_PLACEHOLDER in ac_content:
            sys.stderr.write(
                "workpad.py update: warning: finalizing Status: Complete but the "
                "## Acceptance Criteria section still holds the un-mirrored placeholder "
                "— the self-record was never populated from the issue; verify the "
                "acceptance criteria were mirrored before relying on this Complete.\n"
            )
    plan_idx = _find_section(sections, 'Plan')
    if plan_idx is None:
        return []
    non_pm, pm = _unticked_rows(sections[plan_idx][1])
    return non_pm + pm  # Plan has no post-merge concept; warn on every unticked row


_HANDOFF_ORIGINS = ('created-current-run', 'adopted-existing', 'unknown')


def _handoff_unknown(reason: str):
    """Print `unknown`, write a targeted stderr breadcrumb, and exit 0.

    The single degradation chokepoint for `cmd_handoff_state` — every malformed,
    mismatched, or unreadable record routes here, so provenance always degrades
    VISIBLY to neutral (`unknown`) rather than blocking the run or guessing."""
    sys.stderr.write(
        f"workpad.py handoff-state: {reason}; resolving origin=unknown\n"
    )
    print('unknown')
    sys.exit(0)


def cmd_handoff_state(args):
    """Validate the offline five-field handoff against schema and issue/run identity.
    Always exit 0 with created-current-run, adopted-existing or unknown.
    Invalid/unreadable state prints a diagnostic; explicit valid unknown does not."""
    p = Path(args.file)
    try:
        raw = p.read_text(encoding='utf-8')
    except FileNotFoundError:
        _handoff_unknown(f"record file not found: {p}")
    except (OSError, UnicodeDecodeError) as e:
        _handoff_unknown(f"record file unreadable/undecodable ({p}): {e}")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as e:
        _handoff_unknown(f"record could not be parsed as JSON ({p}): {e}")
    if not isinstance(data, dict):
        _handoff_unknown(
            f"record is not a JSON object (got {type(data).__name__})"
        )
    # schema_version — reject bools (isinstance(True, int) is True in Python) and
    # any non-1 / non-int value as an unsupported/wrong-type version.
    sv = data.get('schema_version')
    if isinstance(sv, bool) or not isinstance(sv, int):
        _handoff_unknown(f"schema_version must be integer 1 (got {sv!r})")
    if sv != 1:
        _handoff_unknown(f"unsupported schema_version {sv!r} (expected 1)")
    # issue — int, matching the run's resolved issue.
    iss = data.get('issue')
    if isinstance(iss, bool) or not isinstance(iss, int):
        _handoff_unknown(f"issue must be an integer (got {iss!r})")
    if iss != args.issue:
        _handoff_unknown(
            f"issue mismatch: record {iss!r} != expected {args.issue!r}"
        )
    # run_id / run_attempt — digit strings, matching the current GitHub contexts.
    rid = data.get('run_id')
    if not isinstance(rid, str) or not rid.isdigit():
        _handoff_unknown(f"run_id must be a digit string (got {rid!r})")
    if rid != str(args.run_id):
        _handoff_unknown(
            f"run_id mismatch: record {rid!r} != expected {str(args.run_id)!r}"
        )
    rat = data.get('run_attempt')
    if not isinstance(rat, str) or not rat.isdigit():
        _handoff_unknown(f"run_attempt must be a digit string (got {rat!r})")
    if rat != str(args.run_attempt):
        _handoff_unknown(
            f"run_attempt mismatch: record {rat!r} != "
            f"expected {str(args.run_attempt)!r}"
        )
    # origin — must be one of the three tokens. An unrecognized value degrades to
    # `unknown` (AC4); a valid `unknown` prints through cleanly below (AC11).
    origin = data.get('origin')
    if origin not in _HANDOFF_ORIGINS:
        _handoff_unknown(f"origin {origin!r} not one of {_HANDOFF_ORIGINS}")
    print(origin)
    sys.exit(0)


def _normalize_handoff_origin(gate: str) -> str:
    """Normalize a gate-provided handoff token to exactly one of `_HANDOFF_ORIGINS`.

    Any unrecognized value degrades to `unknown` — including the empty string a
    partially-upgraded consumer emits (its gate job predates the `handoff` job output),
    and any token the gate never wrote. The write-side counterpart to
    `cmd_handoff_state`'s read-side `origin not in _HANDOFF_ORIGINS` degradation, sharing
    the SAME `_HANDOFF_ORIGINS` vocabulary so producer and consumer cannot drift."""
    return gate if gate in _HANDOFF_ORIGINS else 'unknown'


def cmd_write_handoff_record(args):
    """Write the five-field advisory handoff, normalizing unknown origin tokens.
    Print nothing. Write/issue-conversion errors raise for the workflow to warn;
    the reader then degrades absent or invalid provenance to unknown."""
    origin = _normalize_handoff_origin(args.gate)
    # Resolve the int BEFORE opening (truncating) the target, so a non-integer issue
    # raises and the `if !` wrapper warns without leaving a zero-byte record behind.
    issue = int(args.issue)
    with open(args.file, 'w', encoding='utf-8') as fh:
        json.dump({'schema_version': 1, 'issue': issue,
                   'run_id': args.run_id, 'run_attempt': args.run_attempt,
                   'origin': origin}, fh)


def _validate_scope_decision_text(raw: str, flag: str, label: str) -> str:
    """Reject an empty/whitespace-only criterion text.

    A record whose text normalizes to nothing matches every criterion or none
    depending on the comparison, so it is never a usable comparand — fail closed
    here instead of writing a record that silently covers the wrong row.
    """
    if not normalize_criterion(raw):
        raise _UpdateError(
            f"{flag}: {label} text is empty or whitespace-only; a scope-decision "
            f"record must name the criterion it covers. No PATCH was made."
        )
    return raw


def _render_scope_decisions(args) -> list[str]:
    """Validate and render every `--scope-decision-*` request to a record line."""
    notes: list[str] = []
    if getattr(args, 'scope_decision_deferred', None) or getattr(
            args, 'scope_decision_rewritten', None):
        # Normalizing the criterion text is what makes a record comparable to
        # the review engine's normalized sets, so a record written without it
        # would be silently uncomparable rather than merely unformatted.
        _require_section_parse('update --scope-decision-*')
    for _elem in getattr(args, 'scope_decision_deferred', None) or []:
        flag = '--scope-decision-deferred'
        _require_arity(flag, _elem, 2, ('PR', 'TEXT'))  # issue #1501
        pr, text = _elem
        notes.append(_render_scope_decision(
            _validate_scope_decision_pr(pr, flag),
            'deferred',
            _validate_scope_decision_text(text, flag, 'criterion'),
        ))
    for _elem in getattr(args, 'scope_decision_rewritten', None) or []:
        flag = '--scope-decision-rewritten'
        _require_arity(flag, _elem, 3, ('PR', 'OLD', 'NEW'))  # issue #1501
        pr, old, new = _elem
        notes.append(_render_scope_decision(
            _validate_scope_decision_pr(pr, flag),
            'rewritten',
            _validate_scope_decision_text(old, flag, 'OLD criterion'),
            _validate_scope_decision_text(new, flag, 'NEW criterion'),
        ))
    return notes


def _check_rewrites_match_records(rows, records) -> None:
    """When records accompany rewrites, require a one-to-one normalized OLD/NEW match
    with actual before/after row text. Without records retain the ordinary behavior.
    Refuse before PATCH so a partial replacement cannot claim a full-text rewrite."""
    if not records:
        return
    pool = {}
    for _pr, o, n in records:
        pool.setdefault((normalize_criterion(o), normalize_criterion(n)), []).append((o, n))
    for before, after in rows:
        key = (normalize_criterion(before), normalize_criterion(after))
        if pool.get(key):
            pool[key].pop()
            continue
        # State both sides rather than guess which operand is wrong: the fragment
        # may have picked the wrong row, or either record text may be the error.
        unused = [pair for pairs in pool.values() for pair in pairs]
        raise _UpdateError(
            f"--rewrite-ac rewrote the Acceptance Criteria row reading {before!r} to "
            f"{after!r}, and no unmatched --scope-decision-rewritten record in this "
            f"call reads OLD {before!r} and NEW {after!r} (unmatched records: "
            f"{', '.join(f'{o!r} -> {n!r}' for o, n in unused) or 'none'}). "
            f"--rewrite-ac replaces the whole row: correct its OLD fragment, its NEW "
            f"(the complete new criterion) or the record, one record per rewritten "
            f"row. No PATCH was made."
        )
    leftover = next((pair for pairs in pool.values() for pair in pairs), None)
    if leftover:
        raise _UpdateError(
            f"--scope-decision-rewritten record {leftover[0]!r} -> {leftover[1]!r} "
            f"matches no row this call's --rewrite-ac rewrites; each record must "
            f"describe one rewrite in the same call. No PATCH was made."
        )


def _resolve_head_branch() -> str:
    """The current checkout's branch name via `git branch --show-current`, for
    `--branch-from-head`. Resolved in-process so the caller emits no command
    substitution the cloud matcher refuses (issue #38; denied on runs 33289765650,
    33289731060). Fails closed: a non-zero git exit, a subprocess failure (git absent
    via OSError, or the 5s timeout via subprocess.SubprocessError), and a detached HEAD
    (empty output) raise `_UpdateError` with a named breadcrumb; the caller then makes
    no PATCH, leaving the Branch line unchanged."""
    try:
        proc = subprocess.run(
            ['git', 'branch', '--show-current'],
            capture_output=True, text=True, encoding="utf-8", timeout=5,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise _UpdateError(
            f'--branch-from-head: could not run git branch --show-current ({exc})'
        )
    if proc.returncode != 0:
        raise _UpdateError(
            '--branch-from-head: git branch --show-current exited '
            f'{proc.returncode}: {(proc.stderr or "").strip()}'
        )
    name = proc.stdout.strip()
    if not name:
        raise _UpdateError(
            '--branch-from-head: git branch --show-current returned no branch name '
            '(detached HEAD) — refusing to write an empty Branch line'
        )
    return name


class _CompletionEvidencePlan(NamedTuple):
    progress_rows: tuple[str, ...]
    strip_all: bool
    verification_row: str | None


def _plan_completion_evidence(args, recorded_at: datetime.datetime) -> _CompletionEvidencePlan:
    """Validate completion recording and compose its rows without inspecting the workpad."""
    rows: list[str] = []
    verification_row = None
    flight_key = getattr(args, 'record_completion_evidence', None)
    if flight_key:
        _validate_flight_key(args, flight_key)
        marker = _checkpoint_marker(_COMPLETION_MARKER_KEY_PREFIX + flight_key)
        rows.append(
            f'Completion verification recorded (flight {flight_key[:12]}…, '
            f'validated) {marker}')

    record_ci = getattr(args, 'record_completion_evidence_ci', None)
    if record_ci:
        _require_arity('--record-completion-evidence-ci', record_ci, 3,
                       ('HEAD_SHA', 'TIER', 'RUN_URL'))
        head, tier, url = record_ci
        owner = _reserved_checkpoint_marker_owner(url)
        if owner:
            raise _reserved_marker_error('the --record-completion-evidence-ci run URL', owner)
        checks = []
        for pair in getattr(args, 'completion_ci_check', None) or []:
            _require_arity('--completion-ci-check', pair, 2, ('NAME', 'CONCLUSION'))
            checks.append({'name': pair[0], 'conclusion': pair[1]})
        payload = _encode_ci_payload({
            'head_sha': head, 'tier': tier, 'run_url': url, 'checks': checks,
        })
        _validate_ci_evidence(args, payload)
        verification_row = _verification_evidence_row(
            command='gh pr checks',
            outcome=', '.join(f"{c['name']}={c['conclusion']}" for c in checks),
            run_roots=[url], tallies=None, elapsed=None, started_at=None,
            recorded_at=recorded_at.strftime('%Y-%m-%dT%H:%M:%SZ'), head=head)
        marker = _checkpoint_marker(_COMPLETION_CI_MARKER_KEY_PREFIX + payload)
        rows.append(
            f'completion evidence recorded from CI reading '
            f'(head {head[:12]}…, {url}, validated) {marker}')

    cloud_file = getattr(args, 'record_completion_evidence_cloud_ci', None)
    if cloud_file:
        try:
            with open(cloud_file, encoding='utf-8') as stream:
                record = json.load(stream)
        except (OSError, ValueError, RecursionError) as error:
            raise _UpdateError(
                f"--record-completion-evidence-cloud-ci: could not read a JSON record "
                f"from {cloud_file!r} ({error.__class__.__name__}). No PATCH was made."
            )
        payload = _encode_ci_payload(record, compress=True)
        _validate_cloud_ci_evidence(args, payload)
        # Validation establishes the record shape before any field is read.
        url = str(record.get('run_url', ''))
        owner = _reserved_checkpoint_marker_owner(url)
        if owner:
            raise _reserved_marker_error('the --record-completion-evidence-cloud-ci run_url', owner)
        head = str(record.get('head_sha', ''))[:12]
        marker = _checkpoint_marker(_COMPLETION_CLOUD_CI_MARKER_KEY_PREFIX + payload)
        rows.append(
            f'completion evidence recorded from cloud CI '
            f'(head {head}…, {url}, validated) {marker}')

    return _CompletionEvidencePlan(
        tuple(rows), bool(rows or getattr(args, 'invalidate_completion_evidence', False)),
        verification_row)


def _apply_mutations(body: str, args, failed_ticks) -> str:
    return apply_mutations(body, args, failed_ticks, types.SimpleNamespace(**globals()))


def main():
    _force_utf8_streams()
    args = _build_parser().parse_args()
    args.func(args)


def _build_parser():
    return build_parser(**{name: handler for name, handler in globals().items()
                           if name.startswith('cmd_')})


if __name__ == '__main__':
    main()
