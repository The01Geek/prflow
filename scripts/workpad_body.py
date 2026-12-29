#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Daniel Radman
# SPDX-License-Identifier: MIT
"""The offline workpad body model behind scripts/workpad.py.

Parses and renders the workpad Markdown: header, sections, checkbox rows, progress
notes, reflections, checkpoint records, compaction planning and gate verdicts.

workpad.py re-exports every name here. Nothing here calls gh, git or a subprocess, or
calls a helper that tests replace on the workpad module: those calls stay in workpad.py
or go through workpad_update's `wp`, so a replacement reaches every caller."""

import base64
import json
import os
import re
import sys
import zlib

_DEFAULT_WORKPAD_MARKER = '<!-- prflow:workpad -->'

_MARKER_NS_CURRENT = '<!-- prflow:'
# The regex-source form of the same prefix, for the record grammars below.
_MARKER_NS_RE = r'<!-- prflow:'


_CRLF_RUN_RE = re.compile(r'\r+\n')


def _canonicalize_body(text):
    """Collapse every run of one or more '\\r' immediately before a '\\n' to that
    '\\n' — the one canonical form of a workpad body (issue #349). A lone '\\r' not
    before a '\\n' is left unchanged. Applied at every inbound seam so an accumulated
    native-Windows CR run never reaches a parser or re-enters the next write."""
    return _CRLF_RUN_RE.sub('\n', text)


# Whole-value match only: a text that merely begins with either iteration form must stay unrecognized.
_REVIEW_FIX_ITERATION_RE = re.compile(r'review & fix \(iteration [0-9]+/[0-9]+\)|re-review [0-9]+/[0-9]+')


def _status_key(word: str) -> str:
    """Lower-case a status word for the vocabulary maps, folding the loop's iteration forms onto `review & fix`."""
    s = word.strip().lower()
    return 'review & fix' if _REVIEW_FIX_ITERATION_RE.fullmatch(s) else s


def _is_recognized_status_word(word: str) -> bool:
    """Recognize exact phase/terminal words after _status_key's fold, not _status_glyph's write-time prefixes."""
    s = _status_key(word)
    return s in _STATUS_TO_PROGRESS_PHASE or s in ('blocked', 'failed', 'cancelled')


def _recognized_status_vocabulary() -> str:
    """Name every recognized status, for the read and write refusals."""
    return ('/'.join([w.title().replace(' Due', ' due') for w in _STATUS_TO_PROGRESS_PHASE] + ['Blocked', 'Failed', 'Cancelled'])
            + ', Review & Fix (iteration <N>/<M>), or Re-review <N>/<M>')


# Preserve the leading run key and verdict stamp; deeper markers are prose.
_LEADING_MARKER_SCAN = 2
# Match the readers' column-zero anchor; tolerate and trim trailing whitespace.
_LEADING_MARKER_RE = re.compile(
    r'^' + _MARKER_NS_RE + r'([A-Za-z0-9_.:-]+)[^\n]*-->[ \t\r]*$')


def _leading_markers(body):
    """Return ([(kind, trimmed_line)], remaining_lines) for the leading marker window."""
    lines = body.split('\n')
    found = []
    for line in lines[:_LEADING_MARKER_SCAN]:
        m = _LEADING_MARKER_RE.match(line)
        if not m:
            break
        found.append((m.group(1), line.rstrip(' \t\r')))
    return found, lines[len(found):]


def _merge_leading_markers(live_body, new_body, drop=()):
    """Restore missing leading markers; return (body, reinserted_kinds).
    On restoration, live order wins and the caller's first line wins per kind.
    If none are missing, return the caller's body untouched. Removal requires drop;
    mispositioned same-kind caller markers are discarded instead of duplicated.
    Keep run-key/verdict positions aligned with post-review-verdict.sh."""
    live = [(k, l) for k, l in _leading_markers(live_body)[0] if k not in drop]
    if not live:
        return new_body, []
    supplied, tail = _leading_markers(new_body)
    # Reversed, so the FIRST supplied line of a repeated kind is the one that
    # survives: a plain `dict(supplied)` would let a line-2 copy displace the
    # line-1 one the caller placed at the contracted position.
    by_kind = {kind: line for kind, line in reversed(supplied)}
    reinserted = [kind for kind, _ in live if kind not in by_kind]
    if not reinserted:
        return new_body, []
    live_kinds = {kind for kind, _ in live}
    merged = [by_kind.get(kind, line) for kind, line in live]
    # `by_kind` resolves the first-wins rule only for kinds the LIVE body also
    # carries; a supplied-only kind is appended from `supplied` directly, so
    # filtering on the kind alone would append a caller's duplicate twice.
    # Emitting each supplied-only kind once keeps the rule uniform across both.
    seen_supplied = set()
    for kind, line in supplied:
        if kind in live_kinds or kind in seen_supplied:
            continue
        seen_supplied.add(kind)
        merged.append(line)
    merged_kinds = {kind for kind, _ in live} | {kind for kind, _ in supplied}
    # A composed body whose marker does not begin at line 1 — a blank line or a
    # heading ahead of it — leaves `supplied` empty, so its own copies would ride
    # along in the tail beside the ones just prepended. Drop a marker line of an
    # already-merged kind from the tail's leading run, stopping at the first line
    # that is neither blank nor such a marker so no ordinary content is touched.
    kept_tail, dropping = [], True
    for line in tail:
        if dropping:
            m = _LEADING_MARKER_RE.match(line)
            if m and m.group(1) in merged_kinds:
                continue
            if line.strip() == '':
                kept_tail.append(line)
                continue
            dropping = False
        kept_tail.append(line)
    # A live body carrying two markers of one kind re-inserts that kind twice;
    # the breadcrumb names each kind once.
    return '\n'.join(merged + kept_tail), sorted(set(reinserted))


class _ProgressStructureError(Exception):
    """The fetched review progress-comment body lacks structure a boundary write
    requires (no ## Blueprint, no **Last updated:**, or — for an append — no
    ## Findings (live) section). Distinct from
    _TickMatchError (a per-row tick miss) and _UpdateError (the size refusal)."""


_REVIEW_FINDINGS_PLACEHOLDER = '_(Phase-3 findings appear here as each agent returns.)_'
_REVIEW_FINDINGS_SECTION = 'Findings (live)'
_REVIEW_BLUEPRINT_SECTION = 'Blueprint'


def _insert_into_findings(section_content: str, payload: str) -> str:
    """Append `payload` as the last line(s) of the ## Findings (live) section body,
    replacing the placeholder on the first insert and demoting a payload `##` heading
    line to `### ` so an inserted block never opens a new section."""
    # Demote any line `_SECTION_RE` could treat as a section opener: `##` + ANY
    # whitespace. A `startswith('## ')` check misses `##\t` and a bare `##`, whose
    # following newline is the whitespace that makes the next line its heading text.
    demoted = [
        ('### ' + ln[3:]) if re.match(r'##(\s|$)', ln) else ln
        for ln in payload.split('\n')
    ]
    existing = section_content.split('\n')
    while existing and existing[-1].strip() == '':
        existing.pop()
    if all(ln.strip() in ('', _REVIEW_FINDINGS_PLACEHOLDER) for ln in existing):
        existing = []
    return '\n'.join(existing + demoted) + '\n'


# Share the pending AC sentinel between skeleton and terminal gate.
# It means mirroring did not run, unlike parse-acs.py's mirrored-empty sentinel.
_AC_PENDING_PLACEHOLDER = '_(pending — mirrored from the issue when the run begins)_'

# Scope decisions explain criterion membership/text changes to the reviewer.
# They live in Progress, before Reflections. Base64 protects criterion delimiters.
# Pre-PR records use pending, which covers nothing until bind-scope-decisions.
_SCOPE_DECISION_KINDS = ('deferred', 'rewritten')
# The one kind whose work was punted rather than reworded — the only kind the
# issue-#815 deferred-presence predicate counts. Named from the tuple rather than
# re-spelled so it cannot survive a rename of the value it selects.
_SCOPE_DECISION_DEFERRED_KIND = _SCOPE_DECISION_KINDS[0]
_SCOPE_DECISION_PENDING_PR = 'pending'
# The kind alternation is BUILT from `_SCOPE_DECISION_KINDS` rather than
# re-spelled, so the constant is the single place a new kind is added — a
# re-spelled alternation would silently keep matching only the old two.
_SCOPE_DECISION_RE = re.compile(
    _MARKER_NS_RE + r'scope-decision pr=(\d+|' + _SCOPE_DECISION_PENDING_PR + r') '
    r'kind=(' + '|'.join(_SCOPE_DECISION_KINDS) + r') '
    r'text=([A-Za-z0-9+/=]*)(?: newtext=([A-Za-z0-9+/=]*))? -->'
)


def _b64(text: str) -> str:
    return base64.b64encode(text.encode('utf-8')).decode('ascii')


def _unb64(blob: str, record: str = 'scope-decision') -> str | None:
    """Decode UTF-8 or return None; unreadable payloads cannot cover a criterion."""
    try:
        return base64.b64decode(blob.encode('ascii'), validate=True).decode('utf-8')
    except (ValueError, UnicodeDecodeError) as e:
        # Breadcrumb naming the specific payload that failed, so a corrupted
        # record reads as a corrupted record rather than as an audited decision
        # that silently stopped covering its criterion.
        sys.stderr.write(
            f"workpad.py: ignoring a {record} record whose payload is not "
            f"decodable UTF-8 base64 ({e}); it covers no criterion\n"
        )
        return None


def _warn_empty_scope_payload(field: str, record: str = 'scope-decision') -> None:
    # Same breadcrumb discipline as `_unb64`'s undecodable path: an empty payload
    # is a corrupted record, and it must read as one rather than as an audited
    # decision that silently stopped covering its criterion.
    sys.stderr.write(
        f"workpad.py: ignoring a {record} record whose {field}= payload is "
        f"empty; it covers no criterion\n"
    )


def _decode_scope_payload(blob: str, field: str, record: str = 'scope-decision') -> str | None:
    """Decode a nonempty criterion or return None with a cause-specific breadcrumb."""
    text = _unb64(blob, record)
    if text is None:
        return None
    if not text:
        _warn_empty_scope_payload(field, record)
        return None
    return text


def _parse_scope_decisions(body: str, pr: int | None) -> list[dict]:
    """Return decoded nonempty records bound to pr.
    Exclude pending/foreign/unreadable records; pr=None establishes no ownership."""
    out = []
    if pr is None:
        return out
    for m in _SCOPE_DECISION_RE.finditer(body):
        rec_pr, kind, blob, new_blob = m.group(1), m.group(2), m.group(3), m.group(4)
        if rec_pr == _SCOPE_DECISION_PENDING_PR or int(rec_pr) != pr:
            continue
        text = _decode_scope_payload(blob, 'text')
        if text is None:
            continue
        new_text = None
        if new_blob is not None:
            new_text = _decode_scope_payload(new_blob, 'newtext')
            if new_text is None:
                continue
        out.append({'kind': kind, 'text': text, 'new_text': new_text})
    return out


def _bind_scope_decisions(body: str, pr: int) -> tuple[str, int]:
    """Bind all pending records to pr, leaving numeric bindings unchanged; return the
    body and the bound count.
    Residual: records have no run stamp, so a later run also binds an earlier run's
    abandoned pending records. _announce_scope_binding makes that visible."""
    return re.subn(
        r'(' + _MARKER_NS_RE + r'scope-decision pr=)pending( kind=)',
        rf'\g<1>{pr}\g<2>',
        body,
    )


def _announce_scope_binding(bound: int, pr: int) -> None:
    """Report a nonzero bound count, with _announce_progress_repair's timing."""
    if bound:
        sys.stderr.write(
            f"workpad.py: bound {bound} pending scope-decision record(s) to pr={pr}; "
            f"a count higher than this run recorded means records left by an "
            f"earlier run on this issue were adopted\n"
        )


# Deferred presence uses bounded Python reads, never a body dump or PATH parser.
# Filed markers have their own grammar; extending the closed scope-decision
# grammar would also change the merge gate's acs-resolve reader.
_DEFERRED_FILED_RE = re.compile(
    _MARKER_NS_RE + r'deferred-filed text=([A-Za-z0-9+/=]*) -->')

# Progress bullet wire format shared by readers. Keep timestamp/separator
# changes aligned with _append_progress_note's independent f-string writer.
_PROGRESS_BULLET_PREFIX_RE = r'^[ \t]*[-*][ \t]+\d{2}:\d{2}:\d{2}[ \t]+—[ \t]+'
_PROGRESS_BULLET_RE = re.compile(_PROGRESS_BULLET_PREFIX_RE + r'(.*)$')


def _render_deferred_filed(normalized_text: str) -> str:
    """Render a filed marker from deferred-presence's exact normalized criterion.
    Do not normalize again or retype it: the marker must match the stored record key."""
    return f'<!-- prflow:deferred-filed text={_b64(normalized_text)} -->'


def _single_section_content(
    sections: list[tuple[str, str]], name: str
) -> str | None:
    """Return the sole case-insensitive section's content, or None if absent/duplicated."""
    target = f'## {name}'.lower()
    hits = [c for h, c in sections if h.strip().lower() == target]
    return hits[0] if len(hits) == 1 else None


_REFLECTION_HEADING = 'PRFlow Reflections'


def _find_reflection_section(sections: list[tuple[str, str]]) -> int | None:
    """Find the reflection section."""
    return _find_section(sections, _REFLECTION_HEADING)


def _single_reflection_content(sections: list[tuple[str, str]]) -> str | None:
    """Content of the one reflection section."""
    return _single_section_content(sections, _REFLECTION_HEADING)


def _progress_content_or_none(body: str) -> str | None:
    """Return the sole Progress section; absence/duplication is unknown, not empty."""
    _, sections = _split_sections(body)
    return _single_section_content(sections, 'Progress')


def _isolated_progress_markers(content: str, pattern: 're.Pattern[str]'):
    """Yield full-marker matches from isolated bullets in the resolved Progress content.
    Other sections and markers embedded in prose are excluded. This is narrower than
    _parse_scope_decisions's whole-body scan. A free-text note consisting solely of
    a valid marker remains indistinguishable from a writer-produced record."""
    for line in content.split('\n'):
        bullet = _PROGRESS_BULLET_RE.match(line)
        if bullet is None:
            continue
        m = pattern.fullmatch(bullet.group(1).strip())
        if m is not None:
            yield m


def _whole_body_deferred_count(body: str) -> int:
    """Count deferred records visible to the merge gate's whole-body reader.
    Compare with isolated Progress records so reader disagreement cannot look empty."""
    return sum(1 for m in _SCOPE_DECISION_RE.finditer(body)
               if m.group(2) == _SCOPE_DECISION_DEFERRED_KIND)


def _bound_deferred_records(content: str, pr: int) -> tuple[list[str], int, int]:
    """Return (normalized_bound_texts, unbound_count, corrupted_count).
    Count pending/foreign deferrals as unbound and bad bound payloads as corrupted;
    neither can establish zero outstanding work. Rewritten records enter no bucket."""
    bound_texts: list[str] = []
    unbound_count = 0
    corrupted_count = 0
    pr_str = str(pr)
    for m in _isolated_progress_markers(content, _SCOPE_DECISION_RE):
        rec_pr, kind, blob = m.group(1), m.group(2), m.group(3)
        if kind != _SCOPE_DECISION_DEFERRED_KIND:
            continue
        if rec_pr == _SCOPE_DECISION_PENDING_PR or rec_pr != pr_str:
            unbound_count += 1
            continue
        text = _decode_scope_payload(blob, 'text')
        if text is None:
            corrupted_count += 1
            continue
        bound_texts.append(text)
    return bound_texts, unbound_count, corrupted_count


def _filed_criteria(content: str) -> set[str]:
    """Read filed criterion keys from isolated Progress bullets, like deferred records."""
    filed: set[str] = set()
    for m in _isolated_progress_markers(content, _DEFERRED_FILED_RE):
        text = _decode_scope_payload(m.group(1), 'text', 'deferred-filed')
        if text is not None:
            filed.add(text)
    return filed


# Issue #1513 — the deferred-REFLECTION backing audit: a `--reflection-kind
# deferred` bullet reads as a tracked deferral but files nothing, so this reader
# and cmd_deferred_reflection_audit make an unbacked one detectable at Phase 4.
# The backing contract and the two-channel rationale are in the function
# docstrings below.
def _deferred_reflection_texts(sections: "list[tuple[str, str]]") -> "list[str] | None":
    """Read exact-prefix deferred reflection texts from already-split sections.
    Return None for an absent/duplicated reflection section, never a confident empty set."""
    content = _single_reflection_content(sections)
    if content is None:
        return None
    glyph, label, _sub = _REFLECTION_KINDS['deferred']
    prefix = f'- {glyph} **{label}:** '
    texts: list[str] = []
    for line in content.split('\n'):
        stripped = line.strip()
        if stripped.startswith(prefix):
            texts.append(stripped[len(prefix):])
    return texts


# Share the reproduction row between skeleton and reconciliation.
# Detect by the stable substring so wording/tick/marker changes do not hide it.
_REPRODUCTION_ROW_TEXT = 'Reproduction captured (bug issues only)'
_REPRODUCTION_ROW = f'  - [ ] {_REPRODUCTION_ROW_TEXT}'
_REPRODUCTION_ROW_SUBSTR = 'Reproduction captured'


# Extension rows: (phase, text, stable substring), shared by skeleton and repair.
# Avoid substrings used by other tick-progress calls: ambiguous matches raise.
# The backticked review-and-fix row keeps its reach separate from extension names.
_EXTENSION_ROWS = (
    ('Setup', 'Skill extension resolved: implement.md',
     'extension resolved: implement.md'),
    ('Review', 'Skill extension resolved: review-and-fix.md',
     'extension resolved: review-and-fix.md'),
    ('Review', 'Skill extension resolved: fix.md',
     'extension resolved: fix.md'),
)


# Review-engine phase boundaries that an implement-driven fix loop records in
# the issue workpad instead of a second live PR comment (issue #1657). The first
# value is rendered text; the second is the stable, unique tick operand.
_REVIEW_PROGRESS_ROWS = (
    ('Classify diff (Phase 0.5)', 'Classify diff'),
    ('Generate verification checklist (Phase 1)',
     'Generate verification checklist'),
    ('Verify checklist (Phase 2)', 'Verify checklist'),
    ('Review agents (Phase 3)', 'Review agents'),
    ('Aggregate & verdict (Phase 4)', 'Aggregate & verdict'),
    ('Run complete — everything this run owed', 'Run complete'),
)


# Rendered Review rows pair with live tick operands; keep their wording coupled.
# The loop suffix distinguishes the fix-loop row from its extension row.
_REVIEW_AND_FIX_ROW = ('Review-and-fix loop', 'Review-and-fix loop')
_AC_GATE_ROW = ('Acceptance-criteria gate', 'Acceptance-criteria gate')

# The whole **Review** block declared ONCE in tick order — SINGLE SOURCE for both the
# skeleton and the repair. Built by REFERENCE only: this ordered view must never become
# `_REVIEW_PROGRESS_ROWS`' or `_EXTENSION_ROWS`' definition (each stays authoritative).
_REVIEW_BLOCK_ROWS = (
    *_REVIEW_PROGRESS_ROWS,
    _REVIEW_AND_FIX_ROW,
    *((text, substr) for phase, text, substr in _EXTENSION_ROWS
      if phase == 'Review'),
    _AC_GATE_ROW,
)


def _managed_progress_rows():
    """Rows the Phase 1.3 reconciliation pass repairs into a workpad created
    before they existed, in the order the run ticks them: the non-Review extension
    rows (the Setup `implement` row) followed by the whole **Review** block
    declared in `_REVIEW_BLOCK_ROWS` (its literal rows, the engine rows and the
    Review extension rows)."""
    for phase, text, substr in _EXTENSION_ROWS:
        if phase != 'Review':
            yield phase, text, substr
    for text, substr in _REVIEW_BLOCK_ROWS:
        yield 'Review', text, substr


def _extension_rows_block(phase: str) -> str:
    """The rendered nested rows for one phase, newline-terminated (empty when the
    phase owns none), for splicing into the `cmd_new_body` template."""
    return ''.join(
        f'  - [ ] {text}\n' for row_phase, text, _ in _EXTENSION_ROWS
        if row_phase == phase
    )


def _review_block_block() -> str:
    """The whole rendered **Review** block for the `cmd_new_body` skeleton, in
    `_REVIEW_BLOCK_ROWS` (tick) order, newline-terminated for splicing."""
    return ''.join(f'  - [ ] {text}\n' for text, _ in _REVIEW_BLOCK_ROWS)


# Update edits live structured Markdown: metadata header plus ordered ## sections.

_STATUS_RE = re.compile(r'^\*\*Status:\*\*\s+.*$', re.MULTILINE)
_STATUS_VALUE_RE = re.compile(r'^\*\*Status:\*\*\s+(.*?)\s*$', re.MULTILINE)
_BRANCH_RE = re.compile(r'^\*\*Branch:\*\*\s+.*$', re.MULTILINE)
_RUN_RE = re.compile(r'^\*\*Run:\*\*\s+.*$', re.MULTILINE)
_PR_RE = re.compile(r'^\*\*PR:\*\*\s+.*$', re.MULTILINE)
_LAST_UPDATED_RE = re.compile(r'^\*\*Last updated:\*\*\s+.*$', re.MULTILINE)
_SECTION_RE = re.compile(r'^(##\s+.+)$', re.MULTILINE)
# Single source for the checkbox-row grammar shared by `_rewrite_checkbox` and
# its tick/carry-forward writers (4 groups: 1=indent+bullet, 2=`[ xX]` state
# cell, 3=gap, 4=text). `_rewrite_checkbox` *preserves* group 2 and the tick
# writers *overwrite* it with `[x]`, so keep the group order stable if you edit it.
# `_tick_checkbox` reads the same grammar: since issue #635 it must see ticked rows
# too, to tell a satisfied replay from a miss. Hoisted to a constant so the row
# grammar can't drift between call sites.
_CHECKBOX_ROW_RE = re.compile(r'^(\s*[-*]\s+)(\[[ xX]\])(\s+)(.*)$')

# Canonical status glyphs; Failed and Cancelled have no triggering-comment reaction.
_STATUS_GLYPHS = ('🚀', '🎉', '👎', '💥', '🛑')


def _strip_status_glyph(status: str) -> str:
    """Drop a leading canonical glyph (and following spaces) from a status value,
    so re-applying `--status` is idempotent and the note sub-heading uses the
    bare phase word, not '🚀 Implementing'."""
    s = status.lstrip()
    for g in _STATUS_GLYPHS:
        if s.startswith(g):
            return s[len(g):].lstrip()
    return s


def _status_value_from_body(body: str) -> str:
    """Return the trimmed Status value, glyph intact, or empty if no line exists.
    Readers needing line presence rather than its value use _STATUS_VALUE_RE."""
    m = _STATUS_VALUE_RE.search(body)
    return m.group(1).strip() if m else ''


def _status_word_from_body(body: str) -> str:
    """Return the live Status word (glyph-stripped, trimmed) from a workpad body,
    or '' when there is no Status line. The single source of the "what is the live
    Status word in this body" rule — `cmd_status`, `_apply_mutations`'s note-phase
    resolution, and `cmd_update`'s `--expect-status` precondition all read it here
    so glyph/whitespace handling can never drift between the reader and the checker."""
    return _strip_status_glyph(_status_value_from_body(body)).strip()


def _status_glyph(status: str) -> str:
    s = _strip_status_glyph(status).strip().lower()
    if s.startswith('complete'):
        return '🎉'
    if s.startswith('blocked'):
        return '👎'
    if s.startswith('failed'):
        return '💥'
    if s.startswith('cancelled'):
        return '🛑'
    return '🚀'


# Status class tokens distinguish terminal outcomes for stall-backstop-decide.sh.
# Running and unknown glyphs default to interim.
_TERMINAL_STATUS_CLASS_BY_GLYPH = {
    '🎉': 'complete',
    '👎': 'blocked',
    '💥': 'failed',
    '🛑': 'cancelled',
}


def _status_class(glyph: str) -> str:
    """Map a Status glyph to its `workpad.py status` class token (issue #1025)."""
    return _TERMINAL_STATUS_CLASS_BY_GLYPH.get(glyph, 'interim')


# Managed status-mirror labels (issue #2117). Match by EXACT membership, never
# the `PRFlow` prefix (lib/scan.sh's provenance label, a prefix of all three) —
# a prefix match strips it and breaks the retrospective's candidate selection.
_STATUS_LABEL_IMPLEMENTING = 'PRFlow:Implementing'
_STATUS_LABEL_STUCK = 'PRFlow:Stuck'
_STATUS_LABEL_COMPLETE = 'PRFlow:Complete'
# Status CLASS → managed label. `interim` covers every recognized in-progress
# status (via `_status_class`'s default arm) — not visible from the map below.
_STATUS_CLASS_TO_LABEL = {
    'interim': _STATUS_LABEL_IMPLEMENTING,
    'blocked': _STATUS_LABEL_STUCK,
    'failed': _STATUS_LABEL_STUCK,
    'cancelled': _STATUS_LABEL_STUCK,
    'complete': _STATUS_LABEL_COMPLETE,
}
_MANAGED_STATUS_LABELS = frozenset(_STATUS_CLASS_TO_LABEL.values())
# Fixed brand color per managed status label, added to the create POST (issue
# #72), keyed on the exact hardcoded name — create-only, so never add a
# PATCH/recolor path.
_MANAGED_LABEL_COLORS = {
    _STATUS_LABEL_IMPLEMENTING: '211108',
    _STATUS_LABEL_STUCK: 'c8201c',
    _STATUS_LABEL_COMPLETE: '0e8c31',
}


# The canonical ## Progress top-level phase labels, in order — the single
# source of truth that `_STATUS_TO_PROGRESS_PHASE` (below) and the `new-body`
# checklist (cmd_new_body) must both agree with. A note is nested under one of
# these rows by substring match, so renaming a phase here, in the map, or in
# the template without updating the others would misfile notes silently; the
# import-time assert below and the `new-body`-template test guard against that.
_PROGRESS_PHASES = ('Setup', 'Implement', 'Review', 'Documentation', 'PR marked ready')

# The `_PROGRESS_PHASES` rows the terminal-Complete backstop never ticks (issue
# #635). `PR marked ready` records an OUTCOME the Complete write cannot vouch for:
# a run whose `implement_pr_state` is `draft`, or whose publish failed, ends
# Complete with the PR still a draft, and Phase 4.3 ticks the row only on the
# published outcome. The row stays in `_PROGRESS_PHASES` — the note-filing map and
# `derive-run-profile.py` still read it there.
_BACKSTOP_EXCLUDED_PHASES = ('PR marked ready',)
_BACKSTOP_PROGRESS_PHASES = tuple(
    ph for ph in _PROGRESS_PHASES if ph not in _BACKSTOP_EXCLUDED_PHASES
)

# Fail loudly at import if the exclusion ever names a row the canonical list does
# not carry — a rename there would otherwise silently restore the backstop tick.
# An explicit raise, not a bare `assert`, which `python3 -O` strips.
if not set(_BACKSTOP_EXCLUDED_PHASES) <= set(_PROGRESS_PHASES):
    raise AssertionError(
        'workpad: _BACKSTOP_EXCLUDED_PHASES names a phase not in _PROGRESS_PHASES: '
        f'{set(_BACKSTOP_EXCLUDED_PHASES) - set(_PROGRESS_PHASES)}')

# Maps a workpad Status word (glyph-stripped, through `_status_key`) to the ## Progress
# top-level phase its notes nest under. Several in-progress statuses share one
# phase (Discovering/Reproducing/Planning/Implementing → Implement). A status
# absent from this map (Blocked) nests under the most recent *ticked* phase —
# see `_progress_phase_for_status`. The lookup degrades gracefully: if the
# mapped phase label isn't present in the checklist (a template rename), it
# falls back the same way, so a note is never dropped.
_STATUS_TO_PROGRESS_PHASE = {
    'setup': 'Setup',
    'discovering': 'Implement',
    'reproducing': 'Implement',
    'planning': 'Implement',
    'implementing': 'Implement',
    'reviewing': 'Review',
    'review & fix': 'Review',
    'evaluating': 'Review',
    'review due': 'Review',
    'documenting': 'Documentation',
    'complete': 'PR marked ready',
}

# Fail loudly at import if the map ever names a phase the canonical list doesn't
# — a rename that would otherwise misfile notes with no signal.
assert set(_STATUS_TO_PROGRESS_PHASE.values()) <= set(_PROGRESS_PHASES), (
    'workpad: _STATUS_TO_PROGRESS_PHASE names a phase not in _PROGRESS_PHASES: '
    f'{set(_STATUS_TO_PROGRESS_PHASE.values()) - set(_PROGRESS_PHASES)}'
)

# Guard the managed nested-row declarations: a phase spelling the canonical list
# does not carry would make rendering/reconciliation silently omit that surface.
assert {phase for phase, _text, _substr in _managed_progress_rows()} <= set(_PROGRESS_PHASES), (
    'workpad: managed Progress rows name a phase not in _PROGRESS_PHASES: '
    f'{ {phase for phase, _t, _s in _managed_progress_rows()} - set(_PROGRESS_PHASES)}'
)

# A top-level (column-0, no leading whitespace) ## Progress checkbox — one row
# per lifecycle phase. Nested sub-items (`  - [ ] code + sweeps`) and nested
# note bullets carry leading whitespace and are deliberately not matched.
_TOP_LEVEL_CHECKBOX_RE = re.compile(r'^[-*] \[([ xX])\]\s+(.*)$')


def _progress_phase_for_status(progress_content: str, status: str | None) -> str | None:
    """Return the label text of the ## Progress top-level phase a note for
    `status` nests under, or None when the section has no top-level phases (the
    caller then appends the note flat).

    Mapped statuses nest under their phase; an unmapped status (Blocked/Failed)
    or a mapped phase that isn't present nests under the most recent *ticked*
    (completed) top-level row, else the first phase."""
    rows = []  # (label_text, ticked)
    for line in progress_content.split('\n'):
        m = _TOP_LEVEL_CHECKBOX_RE.match(line)
        if m:
            rows.append((m.group(2), m.group(1).lower() == 'x'))
    if not rows:
        return None
    mapped = _STATUS_TO_PROGRESS_PHASE.get(_status_key(_strip_status_glyph(status or '')))
    if mapped:
        for text, _ in rows:
            if mapped.lower() in text.lower():
                return text
    ticked = [text for text, t in rows if t]
    return ticked[-1] if ticked else rows[0][0]


def _set_or_insert_header(
    body: str, regex: re.Pattern, label: str, value: str, anchors: list[re.Pattern]
) -> str:
    """Set a header literally, or insert after the first available priority anchor.
    Anchor order preserves canonical header order when hydrating legacy workpads."""
    new_line = f'**{label}:** {value}'
    body, n = regex.subn(lambda _m: new_line, body, count=1)
    if n:
        return body
    for anchor in anchors:
        body, n = anchor.subn(lambda m: m.group(0) + '\n' + new_line, body, count=1)
        if n:
            return body
    raise _UpdateError(
        f'{label} line absent and no anchor line ({", ".join(a.pattern for a in anchors)}) '
        f'to insert it after'
    )


def _split_sections(body: str) -> tuple[str, list[tuple[str, str]]]:
    """Return (preamble, [(heading_line, content), ...]).

    `preamble` is everything before the first `## ` heading. Each section's
    content includes the trailing blank lines up to (but not including) the
    next heading line.
    """
    matches = list(_SECTION_RE.finditer(body))
    if not matches:
        return body, []
    preamble = body[: matches[0].start()]
    sections = []
    for i, m in enumerate(matches):
        heading = m.group(1)
        start = m.end() + 1  # skip the newline after the heading
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        content = body[start:end]
        sections.append((heading, content))
    return preamble, sections


def _join_sections(preamble: str, sections: list[tuple[str, str]]) -> str:
    out = [preamble.rstrip('\n')] if preamble.strip() else []
    for heading, content in sections:
        block = heading.rstrip() + '\n' + content
        out.append(block.rstrip('\n'))
    return '\n\n'.join(out) + '\n'


def _find_section(sections: list[tuple[str, str]], name: str) -> int | None:
    """Return index of a section by its heading text (case-insensitive), or None."""
    target = f'## {name}'.lower()
    for i, (heading, _) in enumerate(sections):
        if heading.strip().lower() == target:
            return i
    return None


def _tick_top_level_progress_phases(sections: list[tuple[str, str]]) -> None:
    """Tick canonical top-level backstop phases in place, excluding outcome-only rows.
    Leave nested rows unchanged; missing/noncanonical Progress is a no-op."""
    idx = _find_section(sections, 'Progress')
    if idx is None:
        return
    heading, content = sections[idx]
    out = []
    for line in content.split('\n'):
        m = _TOP_LEVEL_CHECKBOX_RE.match(line)
        if m and m.group(1) == ' ' and any(
            ph.lower() in m.group(2).lower() for ph in _BACKSTOP_PROGRESS_PHASES
        ):
            line = line.replace('[ ]', '[x]', 1)
        out.append(line)
    sections[idx] = (heading, '\n'.join(out))


def _set_section_content(
    sections: list[tuple[str, str]], name: str, new_content: str
) -> list[tuple[str, str]]:
    """Replace the content of an existing section."""
    idx = _find_section(sections, name)
    if idx is None:
        raise _UpdateError(f"section '## {name}' not found in workpad body")
    heading, _ = sections[idx]
    new_sections = list(sections)
    new_sections[idx] = (heading, new_content.rstrip('\n') + '\n')
    return new_sections


def _insert_section_after(
    sections: list[tuple[str, str]], after_name: str, new_heading: str,
    new_content: str,
) -> list[tuple[str, str]]:
    """Insert a new section immediately after the named one."""
    idx = _find_section(sections, after_name)
    if idx is None:
        raise _UpdateError(f"cannot insert after '## {after_name}' (not found)")
    new_sections = list(sections)
    block = (new_heading, new_content.rstrip('\n') + '\n')
    new_sections.insert(idx + 1, block)
    return new_sections


def _insert_section_at_head(
    sections: list[tuple[str, str]], new_heading: str, new_content: str,
) -> list[tuple[str, str]]:
    """Insert a new section BEFORE every existing one.

    The sibling of `_insert_section_after` for a section that has no anchor to
    follow: `## Progress` is the first section in the canonical skeleton
    (Progress -> Plan -> Acceptance Criteria -> PRFlow Reflections), so a repair
    that re-creates it cannot express its position as "after" anything.
    """
    return [(new_heading, new_content.rstrip('\n') + '\n')] + list(sections)


def _join_preserving_newline(new_lines, content: str) -> str:
    """Re-join section lines, preserving whether the original `content` ended in a
    newline. The shared tail of every in-place line-rewrite helper in this file."""
    return '\n'.join(new_lines) + ('\n' if content.endswith('\n') else '')


def _tick_checkbox(
    content: str, text_substr: str, section_label: str
) -> tuple[str, bool]:
    """Return (content, ticked_now) for a unique matching row.
    Prefer one unticked match, else accept one ticked match as an unchanged replay.
    No match or ambiguity in either set raises volatile _TickMatchError; other
    mutations may still land, unlike a missing section's structural _UpdateError."""
    candidates = []  # unticked matches: (line_idx, match)
    ticked = 0       # already-ticked matches
    new_lines = []
    for line in content.splitlines():
        m = _CHECKBOX_ROW_RE.match(line)
        if m and text_substr.lower() in m.group(4).lower():
            if m.group(2) == '[ ]':
                candidates.append((len(new_lines), m))
            else:
                ticked += 1
        new_lines.append(line)
    if len(candidates) > 1:
        raise _TickMatchError(
            f"{len(candidates)} {section_label} checkboxes match {text_substr!r} "
            f"(ambiguous match); be more specific"
        )
    if not candidates:
        if ticked == 1:
            return content, False
        if ticked > 1:
            raise _TickMatchError(
                f"{ticked} already-ticked {section_label} checkboxes match "
                f"{text_substr!r} (ambiguous match); be more specific"
            )
        raise _TickMatchError(
            f"no {section_label} checkbox matched substring "
            f"{text_substr!r} (no match)"
        )
    line_idx, m = candidates[0]
    new_lines[line_idx] = f"{m.group(1)}[x]{m.group(3)}{m.group(4)}"
    return _join_preserving_newline(new_lines, content), True


def _tick_checkbox_by_index(
    content: str, n: int, section_label: str
) -> tuple[str, bool]:
    """Tick the 1-based checkbox position across all tick states.
    Return (content, ticked_now); an already-ticked target is satisfied.
    Only an out-of-range index raises volatile _TickMatchError."""
    rows = []  # (line_idx, match) for every checkbox row, ticked or not
    new_lines = []
    for line in content.splitlines():
        m = _CHECKBOX_ROW_RE.match(line)
        if m:
            rows.append((len(new_lines), m))
        new_lines.append(line)
    if n < 1 or n > len(rows):
        raise _TickMatchError(
            f"index {n} out of range for {section_label} (section has "
            f"{len(rows)} checkbox row(s), valid 1..{len(rows)})"
        )
    line_idx, m = rows[n - 1]
    if m.group(2) != '[ ]':
        return content, False
    new_lines[line_idx] = f"{m.group(1)}[x]{m.group(3)}{m.group(4)}"
    return _join_preserving_newline(new_lines, content), True


def _carried_tick_key(text: str) -> str:
    """The identity a `--replace-plan-file` tick is carried forward by: the row's
    text with every run of whitespace collapsed to one space and the ends
    stripped. Case-SENSITIVE — a reworded or re-cased step is a different step, so
    only a pure whitespace/indentation change keeps its tick (issue #635)."""
    return ' '.join(text.split())


def _carry_forward_ticks(old_content: str, new_content: str) -> str:
    """Carry old ticks to matching new row text, one-for-one.
    Ignore indentation; already-ticked new rows consume no carry budget."""
    budget: dict[str, int] = {}
    for line in old_content.splitlines():
        m = _CHECKBOX_ROW_RE.match(line)
        if m and m.group(2) != '[ ]':
            key = _carried_tick_key(m.group(4))
            budget[key] = budget.get(key, 0) + 1
    if not budget:
        return new_content
    out = []
    for line in new_content.splitlines():
        m = _CHECKBOX_ROW_RE.match(line)
        if m and m.group(2) == '[ ]':
            key = _carried_tick_key(m.group(4))
            if budget.get(key, 0) > 0:
                budget[key] -= 1
                line = f"{m.group(1)}[x]{m.group(3)}{m.group(4)}"
        out.append(line)
    return _join_preserving_newline(out, new_content)


def _find_checkbox_row(content: str, old_substr: str, section_label: str):
    """Resolve exactly one substring-matched checkbox or raise _UpdateError.
    The rewrite and rationale guard share this resolution of the current row text."""
    matched = []
    lines = content.splitlines()
    for i, line in enumerate(lines):
        m = _CHECKBOX_ROW_RE.match(line)
        if m and old_substr.lower() in m.group(4).lower():
            matched.append((i, m))
    if not matched:
        raise _UpdateError(
            f"no {section_label} checkbox matched {old_substr!r} for rewrite"
        )
    if len(matched) > 1:
        raise _UpdateError(
            f"{len(matched)} {section_label} checkboxes match {old_substr!r}; "
            f"be more specific"
        )
    line_idx, m = matched[0]
    return lines, line_idx, m


def _rewrite_checkbox(
    content: str, old_substr: str, new_text: str, section_label: str
) -> str:
    """Find one checkbox matching old_substr; replace its label text with new_text.
    Preserves checkbox state (`[ ]` vs `[x]`) and indentation."""
    new_lines, line_idx, m = _find_checkbox_row(content, old_substr, section_label)
    new_lines[line_idx] = f"{m.group(1)}{m.group(2)}{m.group(3)}{new_text}"
    return _join_preserving_newline(new_lines, content)


def _split_details(content: str) -> tuple[str | None, str, str | None]:
    """Split a legacy details wrapper into (head, inner, tail).
    Without a wrapper return (None, content, None); append inside legacy wrappers."""
    lines = content.split('\n')
    try:
        o = next(i for i, line in enumerate(lines) if line.strip().startswith('<details'))
        c = next(i for i in range(len(lines) - 1, -1, -1) if lines[i].strip() == '</details>')
    except StopIteration:
        return None, content, None
    if c <= o:
        return None, content, None
    head_end = o + 1
    if head_end < len(lines) and lines[head_end].strip().startswith('<summary'):
        head_end += 1
    if head_end < len(lines) and lines[head_end].strip() == '':
        head_end += 1
    head = '\n'.join(lines[:head_end])
    inner = '\n'.join(lines[head_end:c]).strip('\n')
    tail = '\n'.join(lines[c:])
    return head, inner, tail


def _rewrap_details(head: str, new_inner: str, tail: str) -> str:
    """Reassemble a `<details>` section from its head, freshly-mutated inner
    body, and tail (a blank line after `<summary>` is preserved for markdown)."""
    return head.rstrip('\n') + '\n\n' + new_inner.strip('\n') + '\n' + tail + '\n'


def _render_note(note: str, leading_ws: str) -> tuple[str, list[str]]:
    """Return bullet text and content-column continuations, dropping blank lines.
    Rendering and replay matching share this form."""
    parts = [ln for ln in note.splitlines() if ln.strip()]
    if not parts:
        parts = ['']
    return parts[0], [f"{leading_ws}  {ln}" for ln in parts[1:]]


def _append_progress_note(
    content: str, note: str, timestamp: str, phase_label: str | None,
    reserved_marker_ok: bool = False,
) -> str:
    """Append a timestamped note at the end of its Progress phase block.
    Use a flat trailing bullet if the phase is missing; _render_note handles continuations.
    The template's Setup seed is separate and precedes its extension checkbox.
    Screen all caller text for reserved markers. Only validated producer rows opt out;
    embedded caller operands must be screened before those rows are composed."""
    if not reserved_marker_ok:
        _owner = _reserved_checkpoint_marker_owner(note)
        if _owner:
            raise _reserved_marker_error("the note text", _owner)
    lines = content.split('\n')
    start = None
    if phase_label:
        for i, line in enumerate(lines):
            m = _TOP_LEVEL_CHECKBOX_RE.match(line)
            if m and phase_label.lower() in m.group(2).lower():
                start = i
                break
    if start is None:
        # No resolvable phase row → flat (un-nested) append at section end.
        stripped = content.rstrip('\n')
        prefix = stripped + '\n' if stripped.strip() else ''
        bullet_text, cont = _render_note(note, '')
        body = [f"- {timestamp} — {bullet_text}"] + cont
        return prefix + '\n'.join(body) + '\n'
    # Block end: the next top-level phase row, else end of section. Indented
    # sub-items and indented note continuation lines never match, so a column-0
    # checkbox-shaped note line no longer splits the block.
    end = next(
        (j for j in range(start + 1, len(lines))
         if _TOP_LEVEL_CHECKBOX_RE.match(lines[j])),
        len(lines),
    )
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    bullet_text, cont = _render_note(note, '  ')
    new_lines = (
        lines[:end] + [f"  - {timestamp} — {bullet_text}"] + cont + lines[end:]
    )
    return _join_preserving_newline(new_lines, content)


# Reproduction follows recorded content classification, not the initial bug label.
# Reconcile its row and supersede its classification note before Phase 2.
_CLASSIFICATION_VALUES = ('bug-report', 'non-bug')
# The fixed, greppable note prefix. Phase 1.1's two exact forms are
# `classification: bug-report — <rationale>` / `classification: non-bug — <rationale>`.
_CLASSIFICATION_NOTE_PREFIX = 'classification: '
# Matches an existing classification note bullet — the `  - HH:MM:SS — ` prefix
# `_append_progress_note` writes (em-dash separator), then the note prefix — so a
# fresh record can supersede it. Anchored at line start; tick-state-irrelevant
# (notes are plain bullets, not checkboxes).
_CLASSIFICATION_NOTE_RE = re.compile(
    _PROGRESS_BULLET_PREFIX_RE + re.escape(_CLASSIFICATION_NOTE_PREFIX)
)


def _reconcile_reproduction_row(content: str, classification: str) -> str:
    """Reconcile the bug-only row without duplicating or deleting ticked evidence.
    For bugs, insert under Implement or raise if its anchor is missing.
    For non-bugs, remove only an unticked row; no anchor is needed."""
    lines = content.split('\n')
    matches = [
        (i, m) for i, ln in enumerate(lines)
        if (m := _CHECKBOX_ROW_RE.match(ln))
        and _REPRODUCTION_ROW_SUBSTR.lower() in m.group(4).lower()
    ]
    if classification == 'bug-report':
        if matches:
            return content  # already present (ticked or not) → idempotent no-op
        for i, ln in enumerate(lines):
            m = _TOP_LEVEL_CHECKBOX_RE.match(ln)
            if m and 'implement' in m.group(2).lower():
                new_lines = lines[:i + 1] + [_REPRODUCTION_ROW] + lines[i + 1:]
                return _join_preserving_newline(new_lines, content)
        # No **Implement** phase row to anchor under — a malformed/legacy skeleton.
        # Fail structurally (loud) rather than silently drop the row into the wrong
        # place: a bug-classified run must not lose its reproduce-first gate row.
        raise _UpdateError(
            "cannot reconcile reproduction row: no '**Implement**' phase row in "
            "## Progress to anchor it under"
        )
    # non-bug: drop only unticked repro rows; keep ticked ones and no-op when absent.
    drop = {i for i, m in matches if m.group(2) == '[ ]'}
    if not drop:
        return content
    new_lines = [ln for i, ln in enumerate(lines) if i not in drop]
    return _join_preserving_newline(new_lines, content)


def _reconcile_extension_rows(content: str) -> str:
    """Insert missing managed rows after their nearest declared predecessor in-phase,
    or directly under the phase anchor. Existing rows never move or duplicate;
    warn when one is outside its phase. Notes cannot anchor inserts.
    Repair a missing Review anchor; warn/skip other absent phase anchors."""
    lines = content.split('\n')
    managed = tuple(_managed_progress_rows())
    for idx, (phase, text, substr) in enumerate(managed):
        anchor = next(
            (
                i for i, ln in enumerate(lines)
                if (m := _TOP_LEVEL_CHECKBOX_RE.match(ln))
                and phase.lower() in m.group(2).lower()
            ),
            None,
        )
        # The phase block spans from just after the anchor to the next top-level row.
        block_end = next(
            (j for j in range(anchor + 1, len(lines))
             if _TOP_LEVEL_CHECKBOX_RE.match(lines[j])),
            len(lines),
        ) if anchor is not None else None
        row_matches = [
            li for li, ln in enumerate(lines)
            if (m := _CHECKBOX_ROW_RE.match(ln)) and substr.lower() in m.group(4).lower()
        ]
        if anchor is not None and any(anchor < li < block_end for li in row_matches):
            continue  # present in its own block, any tick state → idempotent no-op
        if row_matches:
            # The row is present but stranded outside its phase block (issue #22's
            # no-move contract leaves it there); surface it, or a maintainer cannot
            # tell the deliberate no-move from a repair that silently failed.
            sys.stderr.write(
                f"workpad.py update: NOTE: managed '{substr}' row found outside its "
                f"'**{phase}**' block — left in place (no-move contract), not "
                f"repaired into **{phase}**.\n")
            continue
        if anchor is None:
            if phase == 'Review':
                # Review is now a required progress surface. Recreate its top-level
                # row at the canonical phase boundary: immediately before the first
                # later lifecycle phase, or at the section tail when none survives.
                review_pos = _PROGRESS_PHASES.index('Review')
                later_phases = tuple(_PROGRESS_PHASES[review_pos + 1:])
                insert_at = next(
                    (
                        i for i, ln in enumerate(lines)
                        if (m := _TOP_LEVEL_CHECKBOX_RE.match(ln))
                        and any(p.lower() in m.group(2).lower()
                                for p in later_phases)
                    ),
                    len(lines) - 1 if lines and lines[-1] == '' else len(lines),
                )
                lines = lines[:insert_at] + ['- [ ] **Review**'] + lines[insert_at:]
                anchor = insert_at
                sys.stderr.write(
                    "workpad.py update: re-creating missing '**Review**' phase row "
                    "in ## Progress before reconciling managed review rows.\n"
                )
            else:
                # Legible fail-open for optional extension-only phases: a skip that
                # emitted nothing would be indistinguishable from a surface that was
                # never in scope.
                sys.stderr.write(
                    f"workpad.py update: WARNING: no '**{phase}**' phase row in "
                    f"## Progress — the '{substr}' managed row was NOT repaired; "
                    f"a later --tick-progress for it will miss.\n"
                )
                continue
        # The phase block spans from just after the anchor to the next top-level
        # row, so a predecessor search never reaches another phase's rows.
        block_end = next(
            (j for j in range(anchor + 1, len(lines))
             if _TOP_LEVEL_CHECKBOX_RE.match(lines[j])),
            len(lines),
        )
        # Land after the nearest present declared predecessor inside this block
        # (first occurrence in section order), else directly under the anchor.
        # Scan predecessors nearest-declared first, so the first present one wins.
        insert_at = anchor + 1
        for pphase, _ptext, psubstr in reversed(managed[:idx]):
            if pphase != phase:
                continue
            pos = next(
                (li for li in range(anchor + 1, block_end)
                 if (m := _CHECKBOX_ROW_RE.match(lines[li]))
                 and psubstr.lower() in m.group(4).lower()),
                None,
            )
            if pos is not None:
                insert_at = pos + 1
                break
        lines = lines[:insert_at] + [f'  - [ ] {text}'] + lines[insert_at:]
    return _join_preserving_newline(lines, content)


def _remove_classification_notes(content: str) -> str:
    """Drop every existing `classification: ` note bullet from ## Progress content,
    so a fresh record supersedes it — the workpad carries exactly one at all times
    (issue #449). Read-only otherwise; preserves the section's trailing newline."""
    kept = [ln for ln in content.split('\n')
            if not _CLASSIFICATION_NOTE_RE.match(ln)]
    return _join_preserving_newline(kept, content)


# Reflection kind -> (glyph, label, subsection). The helper owns rendering.
# Empty labels avoid repeating a heading that already identifies the kind.
_REFLECTION_KINDS = {
    'blocked':        ('⛔', 'Blocked',        'action'),
    'deferred':       ('⏭️', 'Deferred',       'action'),
    'dropped-failed': ('❗', 'Dropped/Failed', 'action'),
    'improvement':    ('💡', '',              'improvements'),
    'issue-accuracy': ('📝', 'Issue accuracy', 'notes'),
    'note':           ('ℹ️', '',              'notes'),
}
_DEFAULT_REFLECTION_KIND = 'note'

# Sub-section headings in canonical render order (Action required → Improvements
# → Notes). Level-3 (`### `) is mandatory: lib/fetch-pr-context.sh terminates the
# reflection parse at the first `## ` heading, so a level-2 sub-heading would
# truncate it — keep these `### `.
_REFLECTION_SUBSECTIONS = (
    ('action',       '### ⚠️ Action required'),
    ('improvements', '### 💡 Improvements'),
    ('notes',        '### ℹ️ Notes'),
)
_SUBSECTION_HEADINGS = dict(_REFLECTION_SUBSECTIONS)            # sub-key -> heading
_SUBSECTION_HEADING_ORDER = [h for _, h in _REFLECTION_SUBSECTIONS]  # canonical order
_SUBSECTION_HEADING_RE = re.compile(r'^###\s')


def _parse_reflection_blocks(inner: str) -> list[list]:
    """Split the reflection-section body into ordered blocks (the `<details>` inner
    body on a legacy workpad, the un-wrapped section body on a new one).

    Each block is `[heading_line_or_None, [content_lines...]]`. A leading block
    with heading None holds any pre-heading content (normally empty); every
    `### ` line starts a new block. An empty preamble block is dropped."""
    blocks = []
    current = [None, []]

    def _flush():
        if current[0] is not None or any(ln.strip() for ln in current[1]):
            blocks.append(current)

    for line in inner.split('\n'):
        if _SUBSECTION_HEADING_RE.match(line):
            _flush()
            current = [line.rstrip(), []]
        else:
            current[1].append(line)
    _flush()
    return blocks


def _render_reflection_blocks(blocks: list[list]) -> str:
    """Reassemble blocks into the reflection inner body: each `### ` sub-section
    is its heading followed by its bullets (surrounding blank lines trimmed),
    sub-sections separated by one blank line. A leading heading-None block (legacy
    un-kinded preamble bullets) renders first, before the first `### ` sub-section,
    separated by the same blank line."""
    parts = []
    for heading, lines in blocks:
        body = list(lines)
        while body and not body[-1].strip():
            body.pop()
        if heading is not None:
            while body and not body[0].strip():
                body.pop(0)
            parts.append(heading + ('\n' + '\n'.join(body) if body else ''))
        elif body:
            parts.append('\n'.join(body))
    return '\n\n'.join(parts)


def _place_bullet_in_blocks(blocks: list[list], target_heading: str,
                            bullet: str) -> None:
    """Append `bullet` (a fully-rendered `- …` line) under the `target_heading`
    sub-section of `blocks`, mutating `blocks` in place. Reuses the existing
    sub-section when present; otherwise inserts a new one in canonical order (a
    None-heading preamble always stays first; an unknown `### ` heading sorts last,
    so it is never reordered above a known one)."""
    for blk in blocks:
        if blk[0] == target_heading:
            while blk[1] and not blk[1][-1].strip():
                blk[1].pop()
            blk[1].append(bullet)
            return

    def _rank(heading):
        return (_SUBSECTION_HEADING_ORDER.index(heading)
                if heading in _SUBSECTION_HEADING_ORDER
                else len(_SUBSECTION_HEADING_ORDER))

    new_rank = _rank(target_heading)
    pos = len(blocks)
    for i, blk in enumerate(blocks):
        if blk[0] is not None and _rank(blk[0]) > new_rank:
            pos = i
            break
    blocks.insert(pos, [target_heading, [bullet]])


def _insert_reflection_bullet(inner: str, kind: str, text: str) -> str:
    """Append under the kind's canonical heading, creating it in declared order.
    Preserve legacy unkinded bullets as an untouched leading preamble."""
    try:
        glyph, label, sub_key = _REFLECTION_KINDS[kind]
    except KeyError:
        # The argparse `choices=list(_REFLECTION_KINDS)` prevents a bad kind on
        # the CLI path, but a programmatic caller (e.g. a test driving
        # _apply_mutations directly) could pass one — convert it to the file's
        # clean _UpdateError contract (targeted message, no partial PATCH)
        # instead of letting a bare KeyError traceback escape.
        raise _UpdateError(
            f"unknown reflection kind {kind!r}; expected one of "
            f"{', '.join(_REFLECTION_KINDS)}"
        ) from None
    # Reflection bullets are single-line. Collapse any embedded line breaks
    # (`str.splitlines()` handles \n, \r, \v, …) to spaces — e.g. a multi-line
    # gh/jq error captured into a `dropped-failed` breadcrumb — so the whole
    # message stays on one bullet line. The line-based parser in
    # lib/fetch-pr-context.sh captures only a bullet's first line, so a multi-line
    # bullet would silently drop its continuation from reflections[]. (Single-line
    # text round-trips unchanged through splitlines+join.)
    one_line = ' '.join(text.splitlines())
    # Glyph-only render when the kind carries no label (its sub-heading already
    # names it — see _REFLECTION_KINDS); labeled render otherwise. Isolate the one
    # varying segment so the bullet skeleton lives in a single f-string.
    label_part = f'**{label}:** ' if label else ''
    bullet = f'- {glyph} {label_part}{one_line}'
    target_heading = _SUBSECTION_HEADINGS[sub_key]
    blocks = _parse_reflection_blocks(inner)
    _place_bullet_in_blocks(blocks, target_heading, bullet)
    return _render_reflection_blocks(blocks)


def _append_reflection(content: str, kind: str, text: str) -> str:
    """Insert a grouped reflection bullet into the section, inside its `<details>`
    block (before `</details>`) when the section carries one."""
    head, inner, tail = _split_details(content)
    new_inner = _insert_reflection_bullet(inner, kind, text)
    if head is None:
        return new_inner
    return _rewrap_details(head, new_inner, tail)


def _decode_utf8(raw: bytes, flag: str, path: str) -> str:
    """Decode bytes as UTF-8, converting a `UnicodeDecodeError` (a `ValueError`
    the plain `except OSError` shape would let escape as a raw traceback) into
    the flag's clean `_UpdateError` contract. Single-sourced so workpad.py's two
    file readers (`_read_section_file`, `_read_file_payload`) cannot drift
    the decode-failure message shape apart."""
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError as e:
        raise _UpdateError(f"{flag}: {path!r} is not valid UTF-8: {e}")


class _UpdateError(Exception):
    """Raised by mutation helpers in `_apply_mutations` to signal a *structural*
    failure — a missing target section, a missing `Status`/`Last updated` line, an
    unreadable `--*-file`. Caught only in `cmd_update`, where it prints the message
    and exits 1 *before* the PATCH call, so a structural failure guarantees no
    partial workpad update. Contrast `_TickMatchError`, a per-row tick miss that is
    collected and reported without aborting the call's other mutations."""


class _TickMatchError(Exception):
    """A volatile row-resolution miss inside a present section.
    Separate from _UpdateError: collect misses, persist other mutations, then fail."""


def _report_failed_ticks(failed_ticks, preamble):
    """Report all tick misses with a persistence-specific preamble.
    Callers must distinguish whole-call retries from reticking after a landed PATCH."""
    sys.stderr.write(f"workpad.py update: {preamble}:\n")
    for ft in failed_ticks:
        sys.stderr.write(f"  - {ft}\n")


# Replay identity is exact rendered-bullet equality in the writer's section.
# Containment would falsely authorize buffer deletion and lose the sole copy.
# Notes include their rendered continuations; reflections use taxonomy renderings.
# Unknown/legacy shapes favor re-append: a visible duplicate is recoverable.


def _note_already_rendered(progress_content: "str | None", note: str) -> bool:
    """True when `note` is already present in the resolved `## Progress` content
    as a rendered note bullet — `_PROGRESS_BULLET_RE`'s captured text equal to the
    note's first non-blank line, with a multi-line note's continuation lines
    matching the rendered form (`_render_note`) under the matched bullet's own
    leading whitespace, whether the bullet sits nested under a phase or flat at
    the section end. None content (section absent or duplicated) reads as
    not-present."""
    if progress_content is None:
        return False
    lines = progress_content.split('\n')
    for i, line in enumerate(lines):
        m = _PROGRESS_BULLET_RE.match(line)
        if m is None:
            continue
        leading_ws = line[:len(line) - len(line.lstrip())]
        bullet_text, cont = _render_note(note, leading_ws)
        if m.group(1) != bullet_text:
            continue
        if lines[i + 1:i + 1 + len(cont)] == cont:
            return True
    return False


def _reflection_already_rendered(
    reflection_content: "str | None", text: str
) -> bool:
    """True when `text` is already present in the resolved reflection-section
    content as a bullet `_insert_reflection_bullet` could have written for it.

    The comparison is whole-line equality against the candidate renderings for
    every kind, because the text may already sit under another kind, for example
    from an older helper's replay — so all of them must count as the same item."""
    if reflection_content is None:
        return False
    one_line = ' '.join(text.splitlines())
    candidates = {
        f'- {glyph} ' + (f'**{label}:** ' if label else '') + one_line
        for glyph, label, _ in _REFLECTION_KINDS.values()
    }
    return any(ln.strip() in candidates for ln in reflection_content.split('\n'))


def _apply_section_ticks(
    sections, section_name, flag_base, substr_texts, index_ns, failed_ticks,
):
    """Apply substring ticks before 1-based index ticks across all tick states.
    Absent requested sections raise _UpdateError; row misses accumulate in failed_ticks
    while remaining ticks apply. Reticking the same row is a satisfied replay."""
    if not substr_texts and not index_ns:
        return
    idx = _find_section(sections, section_name)
    if idx is None:
        raise _UpdateError(f"section '## {section_name}' not found")
    heading, content = sections[idx]
    for text in substr_texts:
        try:
            content, _ticked_now = _tick_checkbox(content, text, section_name)
        except _TickMatchError as e:
            failed_ticks.append(f"--tick-{flag_base} {text!r} — {e}")
    for n in index_ns:
        try:
            content, _ticked_now = _tick_checkbox_by_index(content, n, section_name)
        except _TickMatchError as e:
            failed_ticks.append(f"--tick-{flag_base}-n {n} — {e}")
    sections[idx] = (heading, content)


# The marker parse-acs.py appends to a post-merge criterion, and the byte-for-byte
# token the Phase 3.4 AC gate excludes ("a criterion whose checkbox line ends in
# `(post-merge)`"). The terminal Complete gate reuses the same exclusion so its
# hard-fail set matches the gate's blocking set exactly.
_POST_MERGE_MARKER = '(post-merge)'


def _is_single_line(text: str) -> bool:
    """Accept exactly text with no str.splitlines boundary, including trailing ones.
    Use the row parser's operation: checking only CR/LF misses other Unicode separators."""
    return ''.join(text.splitlines()) == text


# Workpad size limits (issue #2024). GitHub's comment cap is 65,536 CHARACTERS;
# enforcing it over UTF-8 BYTES is conservative (byte length >= character count).
_NOTE_BYTE_BUDGET = 2048
_COMMENT_BYTE_LIMIT = 65536


def _byte_len(text: str) -> int:
    """UTF-8 byte length of `text` (issue #2024)."""
    return len(text.encode('utf-8'))


def _check_note_within_budget(note: str) -> None:
    """Refuse a single caller-supplied Progress note over `_NOTE_BYTE_BUDGET`
    UTF-8 bytes, raising `_UpdateError` before any PATCH (issue #2024). Applied
    only to `--note`/`--note-file` text — never a tool-composed Progress row or a
    buffer-replayed note, which the caller cannot shorten — because the caller
    checks it against the pre-replay caller-note list, not at the shared
    renderer."""
    n = _byte_len(note)
    if n > _NOTE_BYTE_BUDGET:
        raise _UpdateError(
            f"a --note/--note-file Progress note is {n} bytes, over the "
            f"{_NOTE_BYTE_BUDGET}-byte per-note budget (measured as UTF-8 bytes); "
            f"shorten it or split it across notes. No PATCH was made."
        )


def _check_body_within_limit(nbytes: int) -> None:
    """Refuse a workpad body over `_COMMENT_BYTE_LIMIT` UTF-8 bytes, raising
    `_UpdateError` before any PATCH (issue #2024). `nbytes` is measured by the
    caller so both PATCH routes — the in-memory update body and the file `cmd_patch`
    hands `_patch_comment_body` — check the SAME limit and neither can issue an
    oversize PATCH."""
    if nbytes > _COMMENT_BYTE_LIMIT:
        raise _UpdateError(
            f"the resulting comment body is {nbytes} bytes, over GitHub's "
            f"{_COMMENT_BYTE_LIMIT}-byte comment limit (the reported count is a "
            f"byte count, measured as UTF-8 bytes); shorten the workpad, or run "
            f"`workpad.py compact <issue>` to move its oldest unprotected bullets "
            f"into an overflow comment. No PATCH was made."
        )


# ── Compaction (issue #755) ──────────────────────────────────────────────────
# A workpad at the cap has no recovery inside `update`: the write is refused and
# its content is not buffered, so the run improvises — and the one run that did
# cut the tails off over-length bullets, unregistering the review-coverage record
# that lives in a bullet TAIL and blocking its own terminal gate. `compact` is
# that recovery. It is EXPLICIT, never automatic, and it moves WHOLE bullets: a
# partial line is precisely the failure being fixed.
_COMPACT_TARGET_BYTES = _COMMENT_BYTE_LIMIT - 8192

# What one compaction moves bullets down to; raising it toward the target makes every
# later write compact again.
_COMPACT_LOW_WATER_BYTES = _COMMENT_BYTE_LIMIT - 24576

# Held back from both the low watermark and the target for the accounting row
# appended AFTER the selection is fixed (its URL is unknown until the comment is
# written). The row is fixed prose, two integers and one comment URL, so no moved
# content can spend the reserve; it only makes the selection — and so the refusal —
# marginally conservative.
_COMPACT_ACCOUNTING_RESERVE = 512

# Overflow line 1 identifies overflow; line 2's workpad marker prevents triggers
# without matching the starts-with workpad reader. Line 3 copies live Status for
# fetch-pr-context's substring reader, which may select an old overflow after
# workpad recreation. Omit Reflections headings to avoid misattributed friction.
_COMPACT_OVERFLOW_MARKER = '<!-- prflow:workpad-overflow -->'

# A `### ℹ️ Notes` reflection bullet: any list item, since the reflection writer
# renders a kind glyph rather than the Progress timestamp prefix.
_COMPACT_BULLET_RE = re.compile(r'^[ \t]*[-*][ \t]+')
# A checkbox row (a Plan row, an acceptance-criteria row, a phase row). Never a
# candidate, and never absorbed into one as a continuation line.
_COMPACT_CHECKBOX_RE = re.compile(r'^[ \t]*[-*][ \t]+\[[ xX]\]')


def _compact_indent(line: str) -> int:
    """Leading-whitespace width of `line`, a tab counting as one column. Only ever
    compared against another line's, never rendered."""
    return len(line) - len(line.lstrip(' \t'))


def _compact_section_bounds(lines, start):
    """`(start, stop)` — `start` through the line before the next `## ` heading."""
    for j in range(start, len(lines)):
        if lines[j].startswith('## '):
            return start, j
    return start, len(lines)


def _compact_heading_hits(lines, name):
    """Indices of the `## {name}` headings, matched exactly as `_find_section`
    matches (case-insensitively over the stripped heading line)."""
    target = f'## {name}'.lower()
    return [i for i, ln in enumerate(lines)
            if _SECTION_RE.match(ln) and ln.strip().lower() == target]


def _compact_progress_region(lines):
    """`(start, stop)` bounding the ONE `## Progress` section's content, or None.

    Exactly-one, the rule `_single_section_content` states: `_find_section` answers
    with the FIRST match, so a duplicated section would let this reader speak for
    half the body — and this reader DELETES lines and appends the accounting row."""
    hits = _compact_heading_hits(lines, 'Progress')
    if len(hits) != 1:
        return None
    return _compact_section_bounds(lines, hits[0] + 1)


def _compact_notes_region(lines):
    """Locate the sole Notes region in the sole reflection section, or None.
    Action/Improvement bullets feed retrospective friction and must not move.
    A legacy details closing tag ends the region."""
    hits = _compact_heading_hits(lines, _REFLECTION_HEADING)
    if len(hits) != 1:
        return None
    section = _compact_section_bounds(lines, hits[0] + 1)
    heading = _SUBSECTION_HEADINGS['notes']
    hits = [i for i in range(*section) if lines[i].strip() == heading]
    if len(hits) != 1:
        return None
    start = hits[0] + 1
    for j in range(start, section[1]):
        if _SUBSECTION_HEADING_RE.match(lines[j]) or lines[j].strip() == '</details>':
            return start, j
    return start, section[1]


def _compact_bullets_in(lines, region, bullet_re):
    """Return whole (start, stop, text) bullets with their deeper nonblank continuations.
    Indentation, not a dash prefix, separates siblings from nested content."""
    out = []
    if region is None:
        return out
    start, stop = region
    i = start
    while i < stop:
        if bullet_re.match(lines[i]) is None or _COMPACT_CHECKBOX_RE.match(lines[i]):
            i += 1
            continue
        indent = _compact_indent(lines[i])
        j = i + 1
        while (j < stop
               and lines[j].strip()
               and _compact_indent(lines[j]) > indent
               and not lines[j].lstrip().startswith('#')):
            j += 1
        out.append((i, j, '\n'.join(lines[i:j])))
        i = j
    return out


def _compact_is_protected(text: str) -> bool:
    """True when a bullet carries a PRFlow marker anywhere in its text.

    A machine-read `## Progress` record is a marker inside its bullet, and several are
    recognized only as that bullet's TAIL, so moving one unregisters the record."""
    return _MARKER_NS_CURRENT in text


def _compact_status_line(body: str):
    """The workpad's EARLIEST `**Status:**` line, verbatim, or None.

    Matched with `_STATUS_VALUE_RE`, the pattern every Status reader shares, and
    earliest-first because `lib/fetch-pr-context.sh` — the reader the copy exists
    for — also takes the earliest one."""
    for line in body.split('\n'):
        if _STATUS_VALUE_RE.match(line):
            return line
    return None


def _compact_ceiling(nbytes, target=_COMPACT_TARGET_BYTES,
                     reserve=_COMPACT_ACCOUNTING_RESERVE):
    """The most a body of `nbytes` may be left holding, before its accounting row,
    when every movable bullet moves."""
    return min(nbytes, target) - reserve


def _compact_plan(body, target=_COMPACT_TARGET_BYTES, low=_COMPACT_LOW_WATER_BYTES,
                  reserve=_COMPACT_ACCOUNTING_RESERVE):
    """Select the fewest oldest unprotected bullets to reach low with accounting reserve.
    If candidates run out, accept all only below min(original size, target) minus reserve.
    Return (None, projected_bytes) when unreachable, or an empty selection if none move.
    Pure planning: no request or mutation."""
    lines = body.split('\n')
    candidates = (
        _compact_bullets_in(lines, _compact_progress_region(lines),
                            _PROGRESS_BULLET_RE)
        + _compact_bullets_in(lines, _compact_notes_region(lines),
                              _COMPACT_BULLET_RE))
    candidates.sort(key=lambda b: b[0])
    left = _byte_len(body)
    budget = _compact_ceiling(left, target, reserve)
    selected = []
    for first, stop, text in candidates:
        if left <= low - reserve:
            break
        if _compact_is_protected(text):
            continue
        selected.append((first, stop, text))
        # '\n'.join means each removed line costs its own bytes plus one separator,
        # exactly — so this arithmetic needs no re-encode of the whole body.
        left -= sum(_byte_len(lines[i]) + 1 for i in range(first, stop))
    if selected and left > budget:
        return None, left
    return selected, left


def _compose_overflow_comment(marker, status_line, selected):
    """The overflow comment body: the three fixed opening lines (see
    `_COMPACT_OVERFLOW_MARKER`), a blank line so markdown renders the list, then
    every moved bullet byte-for-byte with no substitution. `marker` is the RESOLVED
    workpad marker, so a consumer's custom marker is what the listeners decline."""
    parts = [_COMPACT_OVERFLOW_MARKER, marker, status_line, '']
    parts.extend(text for _, _, text in selected)
    return '\n'.join(parts) + '\n'


def _compose_overflow_append(comments, marker, status_line, selected):
    """`(comment, body)` — the newest overflow comment (highest integer `id`) and its
    body with line 3 refreshed to `status_line` and the moved bullets appended after
    its existing ones, or None when no comment has an integer `id` or the newest fails
    any reuse check below. Only the newest is considered: an older one stays
    byte-identical."""
    ids = [c for c in comments
           if isinstance(c.get('id'), int) and not isinstance(c.get('id'), bool)]
    if not ids:
        return None
    newest = max(ids, key=lambda c: c['id'])
    if not isinstance(newest.get('body'), str):
        return None
    lines = newest['body'].split('\n')
    if (not isinstance(newest.get('html_url'), str) or not newest['html_url']
            or len(lines) < 3 or lines[1] != marker
            or not _STATUS_VALUE_RE.match(lines[2])):
        return None
    lines[2] = status_line
    head = '\n'.join(lines)
    if not head.endswith('\n'):
        head += '\n'
    body = head + '\n'.join(text for _, _, text in selected) + '\n'
    if _byte_len(body) > _COMMENT_BYTE_LIMIT:
        return None
    return newest, body


def _compact_accounting_note(moved, moved_bytes, url):
    """The one Progress row a compaction appends. Single line, so it renders as one
    bullet and a later compaction can move it like any other unprotected bullet."""
    return (f"Workpad compacted: moved {moved} bullet(s), {moved_bytes} UTF-8 "
            f"bytes, to overflow comment {url}")


def _update_headroom_line(nbytes: int) -> str:
    """The `workpad-bytes: <n>/65536` stderr line for a landed `update` PATCH.

    Past `_COMPACT_TARGET_BYTES` it carries a `WARNING: ` prefix and names the
    remedy; at or below it carries neither, so a run well short of the limit reads
    one plain measurement and nothing else."""
    if nbytes > _COMPACT_TARGET_BYTES:
        return (f"workpad.py update: WARNING: workpad-bytes: {nbytes}/"
                f"{_COMMENT_BYTE_LIMIT} — over the {_COMPACT_TARGET_BYTES}-byte "
                f"compaction target; run `workpad.py compact <issue>` to move the "
                f"oldest unprotected bullets into an overflow comment.\n")
    return f"workpad.py update: workpad-bytes: {nbytes}/{_COMMENT_BYTE_LIMIT}\n"


def _ends_with_post_merge(text: str) -> bool:
    """True when `text` carries the `(post-merge)` marker in TERMINAL position.
    Trailing whitespace is stripped first, so a stray space or newline can't mask
    the comparison (the anti-evasion the retag guard and `_unticked_rows` share)."""
    return text.rstrip().endswith(_POST_MERGE_MARKER)


def _pair_appends_post_merge(old: str, new: str, row_text: str) -> bool:
    """Detect NEW's terminal tag when neither OLD nor the resolved current row has it.
    Current-row inspection exempts text edits on already-tagged rows even when OLD
    omits the tag. The state backstop catches multi-pair shuttles this guard cannot."""
    return (_ends_with_post_merge(new)
            and not _ends_with_post_merge(old)
            and not _ends_with_post_merge(row_text))


def _unticked_rows(content: str) -> tuple[list[str], list[str]]:
    """Split a checkbox section's still-unticked `- [ ]` rows into
    (non_post_merge, post_merge) by whether the row text ends in the
    `(post-merge)` marker (the Phase 3.4 exclusion). Non-checkbox lines
    (placeholders, prose) are ignored. Read-only — never mutates a row."""
    non_pm, pm = [], []
    for line in content.splitlines():
        m = _CHECKBOX_ROW_RE.match(line)
        if not m or m.group(2) != '[ ]':
            continue
        text = m.group(4)
        (pm if _ends_with_post_merge(text) else non_pm).append(text)
    return non_pm, pm


def _post_merge_flags(content: str) -> list[bool]:
    """Return terminal-tag flags for every checkbox, including ticked rows.
    Retag accounting is wider than the terminal gate's unticked-only population."""
    return [
        _ends_with_post_merge(m.group(4))
        for line in content.splitlines()
        if (m := _CHECKBOX_ROW_RE.match(line))
    ]


def _net_adds_post_merge(pre: list[bool], post: list[bool]) -> bool:
    """Detect any row's False-to-True tag transition by stable checkbox position.
    Aggregate counts miss remove-one/add-one swaps. A changed row count is unknown
    and fails closed as a net add; multiline replacements are rejected upstream."""
    if len(pre) != len(post):
        return True
    return any(now and not before for before, now in zip(pre, post))


# Flight completion keys reference canonical repo-root records validated by
# the sibling check-completion-evidence module.
_VERIFICATION_FLIGHT_DIRNAME = os.path.join('.prflow', 'tmp', 'verification-flights')
_COMPLETION_MARKER_KEY_PREFIX = 'completion-verification:'
# A flight key is a sha256 hex digest; a non-hex value is a malformed marker.
_COMPLETION_FLIGHT_KEY_RE = re.compile(r'\A[0-9a-f]{16,}\Z')
_COMPLETION_MARKER_RE = re.compile(
    _MARKER_NS_RE + r'checkpoint completion-verification:([^\s]+?) -->'
)


def _completion_marker_keys(progress_content: str) -> list[str]:
    """Every flight key carried by a `completion-verification:` checkpoint marker in
    the ## Progress content. A marker outside ## Progress is not found here (the
    caller passes only the Progress section), so it is treated as absent — fail
    closed. Duplicate markers surface as a >1-length list."""
    return _COMPLETION_MARKER_RE.findall(progress_content or '')


def _strip_completion_marker_rows(content: str) -> str:
    """Remove any ## Progress row carrying a `completion-verification:` marker, so a
    later validated key replaces the prior one rather than accumulating."""
    kept = [ln for ln in content.splitlines(keepends=True)
            if not _COMPLETION_MARKER_RE.search(ln)]
    return ''.join(kept)


# Local CI evidence uses a distinct completion-ci key with encoded JSON
# (head, tier, run URL, checks), validated offline by the sibling validator.
_COMPLETION_CI_MARKER_KEY_PREFIX = 'completion-ci:'
# Like every family the free-text screen guards, this matches only the spacing
# `_checkpoint_marker` writes: a looser reader would admit a marker the screen misses.
_COMPLETION_CI_MARKER_RE = re.compile(
    _MARKER_NS_RE + r'checkpoint completion-ci:([^\s]+?) -->'
)


def _encode_ci_payload(record: dict, compress: bool = False) -> str:
    """Encode a CI-evidence record dict as a base64url-unpadded token, so the payload
    is a single whitespace-free `[^\\s]+` the marker grammar and the checkpoint key
    grammar (`[A-Za-z0-9._:-]+`, which includes `-` and `_`) both accept. `compress`
    zlib-compresses the JSON first; only the cloud-CI writer passes it."""
    raw = json.dumps(record, sort_keys=True, separators=(',', ':')).encode('utf-8')
    if compress:
        raw = zlib.compress(raw, 9)
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


# Largest inflated CI-evidence payload `_decode_ci_payload` accepts: a whole comment.
_CI_PAYLOAD_INFLATE_LIMIT = _COMMENT_BYTE_LIMIT


def _decode_ci_payload(payload: str) -> object:
    """Decode a CI-evidence marker payload back to its JSON object — a zlib stream
    (first decoded byte 0x78, which no `json.dumps` output starts with) inflated first,
    plain JSON as retained workpads carry it read directly. Best-effort: a payload that
    is not valid base64url, a stream that is corrupt, truncated, trailed by other bytes
    or inflates past `_CI_PAYLOAD_INFLATE_LIMIT`, or bytes that are not UTF-8 JSON
    return None, which the validator treats as a missing-evidence (non-object) record
    rather than raising."""
    try:
        raw = base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4))
    except (TypeError, ValueError):
        return None
    if raw[:1] == b'\x78':
        inflater = zlib.decompressobj()
        try:
            raw = inflater.decompress(raw, _CI_PAYLOAD_INFLATE_LIMIT + 1)
        except zlib.error:
            return None
        if (len(raw) > _CI_PAYLOAD_INFLATE_LIMIT or not inflater.eof
                or inflater.unconsumed_tail or inflater.unused_data):
            return None
    try:
        return json.loads(raw.decode('utf-8'))
    except (ValueError, RecursionError):
        return None


def _completion_ci_marker_payloads(progress_content: str) -> list[str]:
    """Every payload carried by a `completion-ci:` checkpoint marker in the ##
    Progress content. A marker outside ## Progress is not found here (the caller passes
    only the Progress section), so it is treated as absent — fail closed. Duplicate
    markers surface as a >1-length list."""
    return _COMPLETION_CI_MARKER_RE.findall(progress_content or '')


def _strip_completion_ci_marker_rows(content: str) -> str:
    """Remove any ## Progress row carrying a `completion-ci:` marker, so a later
    validated record replaces the prior one rather than accumulating."""
    kept = [ln for ln in content.splitlines(keepends=True)
            if not _COMPLETION_CI_MARKER_RE.search(ln)]
    return ''.join(kept)


# Cloud CI evidence has its own completion-cloud-ci family and offline validator.
# Reuse the compressed base64url JSON codec for its richer checks/shards record.
_COMPLETION_CLOUD_CI_MARKER_KEY_PREFIX = 'completion-cloud-ci:'
_COMPLETION_CLOUD_CI_MARKER_RE = re.compile(
    _MARKER_NS_RE + r'checkpoint completion-cloud-ci:([^\s]+?) -->'
)


def _completion_cloud_ci_marker_payloads(progress_content: str) -> list[str]:
    """Every payload carried by a `completion-cloud-ci:` checkpoint marker in the
    ## Progress content. A marker outside ## Progress is not found here, so it is
    treated as absent — fail closed. Duplicates surface as a >1-length list."""
    return _COMPLETION_CLOUD_CI_MARKER_RE.findall(progress_content or '')


def _strip_completion_cloud_ci_marker_rows(content: str) -> str:
    """Remove any ## Progress row carrying a `completion-cloud-ci:` marker, so a later
    validated record replaces the prior one rather than accumulating."""
    kept = [ln for ln in content.splitlines(keepends=True)
            if not _COMPLETION_CLOUD_CI_MARKER_RE.search(ln)]
    return ''.join(kept)


def _strip_all_completion_marker_rows(content: str) -> str:
    """Remove every ## Progress row carrying ANY completion-evidence marker family —
    flight, CI-derived, or cloud-CI (issue #403). Recording one family, or an explicit
    `--invalidate-completion-evidence`, clears the others so exactly one marker survives
    (the terminal gate counts across all three families combined) and stale evidence from
    another family can never block Complete or be read as current."""
    content = _strip_completion_marker_rows(content)
    content = _strip_completion_ci_marker_rows(content)
    content = _strip_completion_cloud_ci_marker_rows(content)
    return content


# ── Verification-evidence record (issue #2131) ─────────────────────────────────
# Each launch APPENDS one note-kind row: never replace a prior row, and never let a row
# span lines — lib/fetch-pr-context.sh reads the workpad one line at a time.
_VERIFICATION_EVIDENCE_PREFIX = 'Verification evidence:'
_VERIFICATION_EVIDENCE_HEAD_UNESTABLISHED = 'unestablished'
# The coordinator prints these only on a real launch (`run-parallel: aggregate CLEAN`
# / `run-parallel: aggregate FAILED …`), so an aggregate outcome recorded with
# run-root=none is a contradiction the validator refuses.
_VERIFICATION_EVIDENCE_AGGREGATE_TOKENS = ('aggregate CLEAN', 'aggregate FAILED')


def _validate_verification_evidence(command, outcome, run_roots) -> None:
    """Structural refusal (no PATCH) for a `--record-verification-evidence` call: a
    missing required field, or an aggregate outcome recorded with run-root=none.
    Mirrors the CI block's validate-before-mutation order."""
    missing = [flag for flag, val in
               (('--command', command), ('--outcome', outcome))
               if not (val or '').strip()]
    if not run_roots:
        missing.append('--run-root')
    if missing:
        raise _UpdateError(
            "--record-verification-evidence requires " + ', '.join(missing)
            + ". No PATCH was made."
        )
    if 'none' in run_roots and any(
            tok in outcome for tok in _VERIFICATION_EVIDENCE_AGGREGATE_TOKENS):
        raise _UpdateError(
            "--record-verification-evidence: an outcome naming an aggregate result "
            f"({' / '.join(_VERIFICATION_EVIDENCE_AGGREGATE_TOKENS)}) cannot be "
            "recorded with run-root=none — a coordinator that printed an aggregate "
            "line ran, so it left a retained-log root. No PATCH was made."
        )


def _verification_evidence_row(command, outcome, run_roots, tallies, elapsed,
                               started_at, recorded_at, head) -> str:
    """Compose the single-line `Verification evidence:` note text from validated
    operands as `key=value` pairs; `run-root` repeats once per root, the optional
    tallies/elapsed/started-at appear only when supplied, and recorded-at/head are
    the tool-stamped fields."""
    parts = [f'command={command}', f'outcome={outcome}']
    parts += [f'run-root={r}' for r in run_roots]
    for _key, _val in (('tallies', tallies), ('elapsed', elapsed),
                       ('started-at', started_at)):
        if _val is not None:
            parts.append(f'{_key}={_val}')
    parts.append(f'recorded-at={recorded_at}')
    parts.append(f'head={head}')
    return _VERIFICATION_EVIDENCE_PREFIX + ' ' + ' '.join(parts)


# Resume points are navigation hints, never verdict evidence.
# Each write replaces the prior row with encoded whitespace-free text.
_RESUME_POINT_MARKER_KEY_PREFIX = 'resume-point:'
_RESUME_POINT_MARKER_RE = re.compile(
    _MARKER_NS_RE + r'checkpoint resume-point:([^\s]+?) -->'
)


def _encode_resume_point(text: str) -> str:
    """Encode resume-point text as a base64url-unpadded token (whitespace-free), so it
    fits the marker grammar and the checkpoint key grammar (`[A-Za-z0-9._:-]+`)."""
    return base64.urlsafe_b64encode(text.encode('utf-8')).rstrip(b'=').decode('ascii')


def _decode_resume_point(payload: str) -> str | None:
    """Decode a resume-point marker payload back to its text. Best-effort: a payload
    that is not valid base64url or not valid UTF-8 returns None, so a malformed marker
    reads as absent rather than raising."""
    try:
        pad = '=' * (-len(payload) % 4)
        return base64.urlsafe_b64decode(payload + pad).decode('utf-8')
    except Exception:
        return None


def _resume_point_marker_payloads(progress_content: str) -> list[str]:
    """Every payload carried by a `resume-point:` checkpoint marker in the ## Progress
    content. A marker outside ## Progress is not passed here, so it reads as absent."""
    return _RESUME_POINT_MARKER_RE.findall(progress_content or '')


def _strip_resume_point_marker_rows(content: str) -> str:
    """Remove any ## Progress row carrying a `resume-point:` marker, so a later record
    replaces the prior one rather than accumulating."""
    kept = [ln for ln in content.splitlines(keepends=True)
            if not _RESUME_POINT_MARKER_RE.search(ln)]
    return ''.join(kept)


# ── Resume prior-status family (issue #137) ────────────────────────────────────
# The reset runs BEFORE Phase 1.3 classifies the resume, so Phase 1.3 can no longer
# read a terminal LIVE Status to tell a terminal re-trigger from a mid-flight resume:
# the reset must record the prior terminal word into this durable ## Progress marker,
# which Phase 1.3 reads (falling back to the live Status when absent) and consumes.
# Payload is the whitespace-free Status word, so it needs no base64 encoding.
_PRIOR_STATUS_MARKER_KEY_PREFIX = 'prior-status:'
_PRIOR_STATUS_MARKER_RE = re.compile(
    _MARKER_NS_RE + r'checkpoint prior-status:([^\s]+?) -->'
)


def _prior_status_marker_payloads(progress_content: str) -> list[str]:
    """Every prior-status word carried by a `prior-status:` marker in the ## Progress
    content. A marker outside ## Progress is not passed here, so it reads as absent."""
    return _PRIOR_STATUS_MARKER_RE.findall(progress_content or '')


def _strip_prior_status_marker_rows(content: str) -> str:
    """Remove any ## Progress row carrying a `prior-status:` marker, so Phase 1.3's
    hydration consumes it after reading it. No marker present is a no-op."""
    kept = [ln for ln in content.splitlines(keepends=True)
            if not _PRIOR_STATUS_MARKER_RE.search(ln)]
    return ''.join(kept)


# Review coverage is one replaceable four-axis record, with gap dispositions.
# Strip before rewriting: generic keyed replay would accumulate changing payloads.
# Readers require exactly one record.
_REVIEW_COVERAGE_KEY_PREFIX = 'review-coverage:'
_REVIEW_COVERAGE_DISPOSITION_KEY_PREFIX = 'review-coverage-disposition:'
# Use the shared per-record namespace grammar; coverage and disposition keys differ.
# Unreadable marker shapes remain unestablished at the Complete gate.
_REVIEW_COVERAGE_MARKER_RE = re.compile(
    _MARKER_NS_RE + r'checkpoint review-coverage:([^\s]+?) -->'
)
_REVIEW_COVERAGE_DISPOSITION_MARKER_RE = re.compile(
    _MARKER_NS_RE + r'checkpoint review-coverage-disposition:([^\s]+?) -->'
)
# The disposition's REASON lives in the row's visible text rather than the marker
# key, because `_CHECKPOINT_KEY_RE`'s grammar (`[A-Za-z0-9._:-]`) admits neither
# spaces nor any of base64's `+/=`, so an encoded reason could not ride the key at
# all. This literal is therefore a producer/consumer contract: the producer renders
# it and this pattern reads it back off the same line.
def _review_coverage_disposition_reason_re(gap: str):
    """The reason pattern for ONE gap, anchored on that gap's own name.

    Anchoring on the gap the marker reported — rather than accepting any
    `gap=[a-z-]+` — is what stops a row whose marker says one gap and whose visible
    text says another from binding the wrong reason to the wrong gap."""
    return re.compile(
        r'review-coverage disposition — gap=' + re.escape(gap)
        + r'; reason: (.*?)\s*<!--'
    )
# Axis table: values is closed vocabulary, clean defines passing values, gap
# names the shortfall. Coverage/dispatch share shadow-coverage.
# Views derive from this table; reconcile shipped prose found by
# record-review-coverage and dispatch= searches when changing vocabulary.
_REVIEW_COVERAGE_AXIS_SPECS = (
    {
        # `not-applicable` is the REJECT arm: the loop routes a REJECT straight to
        # Loop Exit without a convergence-time shadow trigger, so no shadow was owed
        # and there is no coverage to report. It is CLEAN because reporting a gap
        # here would refuse a pass that skipped nothing — see the `dispatch` axis
        # below, which carries the same value for the same reason.
        'name': 'coverage',
        'values': ('full', 'not-applicable', 'not-verified', 'unestablished'),
        'clean': ('full', 'not-applicable'),
        'gap': 'shadow-coverage',
    },
    {
        # `not-applicable` is CLEAN and `never` is not, because they are different
        # facts: `never` is a shadow the run OWED and did not dispatch (the #1230
        # abuse this gate refuses), while `not-applicable` is a pass whose shadow
        # was never owed — a REJECT verdict, which the loop routes straight to Loop
        # Exit without a convergence-time shadow trigger. Without the distinction the
        # severity-aware soft-proceed, whose whole contract is "do NOT block; the PR
        # is review-ready", could never reach Complete.
        'name': 'dispatch',
        'values': ('attempted', 'not-applicable', 'never', 'unestablished'),
        'clean': ('attempted', 'not-applicable'),
        'gap': 'shadow-coverage',
    },
    {
        # `not-applicable` is CLEAN for the same reason it is on the two axes above,
        # and only ever alongside them: a pass that owed no shadow measured no roster,
        # so `unestablished` would report a gap against a measurement nobody skipped.
        # `_review_coverage_incoherence` refuses it in any other combination, so it
        # cannot launder a short roster on a pass that DID dispatch.
        'name': 'roster',
        'values': ('complete', 'not-applicable', 'short', 'unestablished'),
        'clean': ('complete', 'not-applicable'),
        'gap': 'roster',
    },
    {
        # `skipped-intentional` is the shadow reference's diff-profile-driven
        # checklist skip (small_diff + config_only), which that reference makes
        # explicitly NOT a coverage shortfall — so it is CLEAN, unlike bare `skipped`.
        # `not-applicable` carries the no-shadow-owed meaning it carries on the other
        # three axes, and is likewise legal only when all four hold it.
        'name': 'checklist',
        'values': ('complete', 'not-applicable', 'skipped-intentional', 'skipped',
                   'unestablished'),
        'clean': ('complete', 'not-applicable', 'skipped-intentional'),
        'gap': 'checklist',
    },
)
def _validate_review_coverage_axis_specs(specs) -> None:
    """Validate the axis table at import: clean values must be valid and established,
    and payload values must round-trip without colon/whitespace ambiguity."""
    seen = set()
    for spec in specs:
        if set(spec) != {'name', 'values', 'clean', 'gap'}:
            raise AssertionError(
                f'review-coverage axis spec {spec!r} must declare exactly '
                'name/values/clean/gap')
        name = spec['name']
        if name in seen:
            raise AssertionError(f'duplicate review-coverage axis {name!r}')
        seen.add(name)
        if not spec['gap']:
            raise AssertionError(f'review-coverage axis {name!r} declares no gap')
        if not set(spec['clean']) <= set(spec['values']):
            raise AssertionError(
                f"review-coverage axis {name!r} has clean values outside its "
                'vocabulary')
        if 'unestablished' not in spec['values']:
            raise AssertionError(
                f"review-coverage axis {name!r} must admit 'unestablished'")
        if 'unestablished' in spec['clean']:
            raise AssertionError(
                f"review-coverage axis {name!r} treats 'unestablished' as clean, "
                'which would fail the gate OPEN on an unresolved fact')
        for value in spec['values']:
            if not re.fullmatch(r'[A-Za-z0-9._-]+', value):
                raise AssertionError(
                    f'review-coverage value {value!r} does not round-trip through '
                    'the colon-joined payload and the marker grammar')


_validate_review_coverage_axis_specs(_REVIEW_COVERAGE_AXIS_SPECS)
_REVIEW_COVERAGE_AXES = tuple(s['name'] for s in _REVIEW_COVERAGE_AXIS_SPECS)
_REVIEW_COVERAGE_VOCABULARY = {s['name']: s['values']
                               for s in _REVIEW_COVERAGE_AXIS_SPECS}
_REVIEW_COVERAGE_CLEAN = {s['name']: s['clean'] for s in _REVIEW_COVERAGE_AXIS_SPECS}
_REVIEW_COVERAGE_AXIS_GAP = {s['name']: s['gap'] for s in _REVIEW_COVERAGE_AXIS_SPECS}
# `dict.fromkeys` preserves first-seen order, so the gap vocabulary keeps the axis
# table's own order rather than a hand-maintained second one.
_REVIEW_COVERAGE_GAPS = tuple(
    dict.fromkeys(s['gap'] for s in _REVIEW_COVERAGE_AXIS_SPECS))
# The CLOSED cause-class vocabulary a `--review-coverage-disposition` must name
# (issue #1984). It rides the disposition marker key as `…:<gap>:<cause-class>`, so a
# member must stay colon-free. Admissibility lives in
# `_review_coverage_disposition_cause_rejection`; do not restate it here.
_REVIEW_COVERAGE_CAUSE_CLASSES = ('environment-denial', 'dispatched-but-lost')
if any(':' in c for c in _REVIEW_COVERAGE_CAUSE_CLASSES):
    # An explicit raise (not a bare `assert`, which `python3 -O` strips) pins the
    # marker-key round-trip invariant for this producer/consumer contract.
    raise AssertionError(
        'a cause class must be colon-free to round-trip through the disposition marker key')
# Shadow-review roster membership (issue #1512): the per-member dispatch enumeration
# `_review_roster_incoherence` cross-checks the summary `roster` axis against, so a
# `complete` claim omitting an always-on member is refused rather than self-reported.
_SHADOW_ALWAYS_ON_MEMBERS = (
    'code-reviewer', 'silent-failure-hunter', 'comment-analyzer',
    'requesting-code-review')
_SHADOW_GATED_MEMBERS = ('type-design-analyzer', 'pr-test-analyzer')
_SHADOW_ROSTER_MEMBERS = _SHADOW_ALWAYS_ON_MEMBERS + _SHADOW_GATED_MEMBERS
_ROSTER_MEMBER_STATUSES = ('dispatched', 'gated-off', 'missing')
# Issue #345: strip exactly one leading `prflow:` from a --record-roster-member operand
# BEFORE validating/storing/dedup (never at read-back), so a prefixed spelling stores the
# same short row while `prflow:x:y` / a foreign prefix / an empty name still fail unknown-member.
_ROSTER_MEMBER_PREFIX = 'prflow:'


def _normalize_roster_member(member: str) -> str:
    if member.startswith(_ROSTER_MEMBER_PREFIX):
        return member[len(_ROSTER_MEMBER_PREFIX):]
    return member


_REVIEW_ROSTER_KEY_PREFIX = 'review-roster:'
# Composed from `_MARKER_NS_RE` like the coverage grammars. The capture holds the combined
# `_encode_reuse_roster` payload (`<member>.<status>` pairs joined by '_'), decoded by
# `_decode_roster_payload`.
_REVIEW_ROSTER_MARKER_RE = re.compile(
    _MARKER_NS_RE + r'checkpoint review-roster:([^\s]+?) -->'
)
# A member enumerated twice resolves to this sentinel, whose status is unresolvable, so
# `_review_roster_incoherence` refuses it — the fail-closed posture
# `_review_coverage_dispositions` takes for a duplicated gap.
_REVIEW_ROSTER_DUPLICATE = object()
# A `review-roster:` row is present but its payload does not decode — a truncated or
# garbled payload, or the superseded per-member `<member>:<status>` shape. Distinct from
# the empty map (no row at all): the map is grandfathered, this state is refused as
# UNESTABLISHED, so a damaged record stops a run instead of finalizing it.
_REVIEW_ROSTER_UNDECODABLE = object()
# The shared refusal tail both undecodable-roster sites raise (the Complete gate and a
# --review-coverage-disposition write) — one source so the breadcrumb, token and re-stamp
# remedy cannot drift between them; each site prepends only its own leading clause.
_REVIEW_ROSTER_UNDECODABLE_TAIL = (
    "a review-roster enumeration row is present but its payload does not decode "
    "(truncated, garbled, or the superseded per-member shape), so the run's review "
    "coverage is UNESTABLISHED [review-coverage-unestablished]. Re-stamp "
    "`--record-review-coverage` with `--record-roster-member` at the Phase 3.3 review "
    "exit, which strips the bad row. No PATCH was made."
)
# issue #1510: the record's optional as-of anchor — the trailing `<head>:<asof>` fields
# appended after the axes. Both are colon-free because the payload is re-split on `:`, so a
# colon-bearing ISO time here would be re-read as an axis field and break the record.
_REVIEW_COVERAGE_ANCHOR_FIELDS = 2
_REVIEW_COVERAGE_ANCHOR_UNESTABLISHED = 'unestablished'
_REVIEW_COVERAGE_ANCHOR_HEAD_RE = re.compile(
    r'\A(?:[0-9a-f]{7,40}|' + _REVIEW_COVERAGE_ANCHOR_UNESTABLISHED + r')\Z')
_REVIEW_COVERAGE_ANCHOR_ASOF_RE = re.compile(r'\A[0-9]{8}T[0-9]{6}Z\Z')
# A disposition reason must name the specific gap, so a placeholder is refused
# (issue #1453 AC9). This is deliberately NOT a cost/budget word blocklist: shipped
# `shadow-review.md` permits cost as a TRUE cause on a dispatched-and-fell-short
# record, so blocking the word would contradict it (issue #1230 AC8). The only
# predicate that gates the disposition is the recorded dispatch-attempted fact.
_REVIEW_COVERAGE_REASON_MIN_LEN = 20
# Placeholders that clear the length floor above — the set exists to catch the ones
# a floor alone cannot, so every member is deliberately at least that long. Short
# placeholders (`n/a`, `TBD`) are already refused by the floor.
_REVIEW_COVERAGE_BOILERPLATE = frozenset({
    'not applicable to this run',
    'no specific reason recorded',
    'see the notes above for details',
    'see the discussion above for details',
    'this is a placeholder reason',
    'reason to be determined later',
    'nothing further to record here',
})


def _review_coverage_marker_rows(progress_content: str, pattern):
    """Yield captures only from markers ending canonical timestamped Progress bullets.
    Together with the free-text writer guard, this excludes embedded prose markers."""
    for line in (progress_content or '').splitlines():
        bullet = _PROGRESS_BULLET_RE.match(line)
        if not bullet:
            continue
        note = bullet.group(1).rstrip()
        m = pattern.search(note)
        if m and m.end() == len(note):
            yield m.group(1)


def _review_coverage_payloads(progress_content: str) -> list[str]:
    """Every `review-coverage:` payload carried by a checkpoint marker in the
    `## Progress` content. A marker outside `## Progress` is not found here (the
    caller passes only that section), so it reads as absent — fail closed; so is one
    that is not the trailing marker of a canonical bullet. Duplicates surface as a
    >1-length list, which the verdict treats as unestablished rather than picking
    one."""
    return list(_review_coverage_marker_rows(
        progress_content, _REVIEW_COVERAGE_MARKER_RE))


def _parse_review_coverage_payload(payload: str):
    """Parse all coverage axes or return None; partial records establish nothing.
    Accept legacy axis-only and anchored payloads. Head/asof metadata is not an axis."""
    fields = (payload or '').split(':')
    n = len(_REVIEW_COVERAGE_AXES)
    if len(fields) not in (n, n + _REVIEW_COVERAGE_ANCHOR_FIELDS):
        return None
    record = dict(zip(_REVIEW_COVERAGE_AXES, fields[:n]))
    for axis, value in record.items():
        if value not in _REVIEW_COVERAGE_VOCABULARY[axis]:
            return None
    return record


def _parse_review_coverage_anchor(payload: str):
    """Read a valid head/asof anchor or return None for legacy/malformed payloads.
    Head may be unestablished; asof uses colon-free basic-ISO UTC."""
    fields = (payload or '').split(':')
    n = len(_REVIEW_COVERAGE_AXES)
    if len(fields) != n + _REVIEW_COVERAGE_ANCHOR_FIELDS:
        return None
    head, asof = fields[n:]
    if not _REVIEW_COVERAGE_ANCHOR_HEAD_RE.match(head):
        return None
    if not _REVIEW_COVERAGE_ANCHOR_ASOF_RE.match(asof):
        return None
    return {'head': head, 'asof': asof}


def _render_review_coverage_state(record: dict) -> str:
    """The `axis=value, …` rendering of a coverage record, in axis order.

    One spelling for both readers of it — the producer's visible `## Progress` row
    and the gate's refusal message — so the row a human sees and the state the
    refusal quotes cannot drift apart."""
    return ', '.join(f'{axis}={record[axis]}' for axis in _REVIEW_COVERAGE_AXES)


def _review_coverage_gaps(record: dict) -> list[str]:
    """The distinct gap tokens a coverage record reports, in `_REVIEW_COVERAGE_GAPS`
    order. An empty list means the record is complete. Takes a parsed record: an
    absent, duplicated, or malformed one never reaches here — the verdict refuses it
    as unestablished first."""
    gaps = {
        _REVIEW_COVERAGE_AXIS_GAP[axis]
        for axis in _REVIEW_COVERAGE_AXES
        if record[axis] not in _REVIEW_COVERAGE_CLEAN[axis]
    }
    return [g for g in _REVIEW_COVERAGE_GAPS if g in gaps]


def _review_coverage_incoherence(record: dict) -> str | None:
    """Require not-applicable on all axes or none: it describes the whole pass."""
    na = [axis for axis in _REVIEW_COVERAGE_AXES
          if record[axis] == 'not-applicable']
    if na and len(na) != len(_REVIEW_COVERAGE_AXES):
        return (
            "'not-applicable' is the no-shadow-owed record and describes the whole "
            f"pass, so it is legal on all {len(_REVIEW_COVERAGE_AXES)} axes or none; "
            f"here it is held only by {', '.join(na)}")
    return None


def _review_roster_members(progress_content: str):
    """Read combined roster markers as {member: status}.
    No row yields {}; duplicate members get _REVIEW_ROSTER_DUPLICATE.
    Any unreadable payload yields _REVIEW_ROSTER_UNDECODABLE, never legacy absence."""
    payloads = list(_review_coverage_marker_rows(
        progress_content, _REVIEW_ROSTER_MARKER_RE))
    if not payloads:
        return {}
    out: dict = {}
    for payload in payloads:
        pairs = _decode_roster_payload(payload)
        if pairs is None:
            return _REVIEW_ROSTER_UNDECODABLE
        for member, status in pairs:
            out[member] = _REVIEW_ROSTER_DUPLICATE if member in out else status
    return out


def _review_roster_incoherence(record: dict, members: dict) -> str | None:
    """Cross-check roster vocabulary and enumeration.
    Measured complete/short require members; unestablished/not-applicable require none.
    Complete needs every always-on member dispatched and no missing member;
    short needs a missing member. Always-on members cannot be gated-off.
    Unknown/duplicate members fail. This enforces the always-on floor; gated analyzers
    remain self-reported. Read-time callers grandfather legacy rosterless records."""
    roster = record['roster']
    dup = sorted(m for m, s in members.items() if s is _REVIEW_ROSTER_DUPLICATE)
    if dup:
        return (f"the roster enumeration lists member(s) {', '.join(dup)} more than "
                "once, so which dispatch outcome applies is unresolvable")
    for member in sorted(members):
        if member not in _SHADOW_ROSTER_MEMBERS:
            return (f"the roster enumeration names unknown member {member!r}; expected "
                    f"one of {', '.join(_SHADOW_ROSTER_MEMBERS)}")
        if members[member] not in _ROSTER_MEMBER_STATUSES:
            return (f"roster member {member!r} carries unknown status "
                    f"{members[member]!r}; expected one of "
                    f"{', '.join(_ROSTER_MEMBER_STATUSES)}")
    measured = roster in ('complete', 'short')
    if members and not measured:
        return (f"roster={roster} measured no roster, so it must carry no per-member "
                f"enumeration, but the review-roster row enumerates {len(members)} member(s)")
    if measured and not members:
        return (f"roster={roster} is a measured value, so it must enumerate the shadow's "
                "per-member dispatch outcomes, but no review-roster row is present")
    if measured:
        ao_gated = [m for m in _SHADOW_ALWAYS_ON_MEMBERS
                    if members.get(m) == 'gated-off']
        if ao_gated:
            return ("an always-on member is never applicability-gated, so it cannot be "
                    f"recorded gated-off: {', '.join(ao_gated)}")
    if roster == 'complete':
        bad = [f'{m}={members.get(m) or "not-enumerated"}'
               for m in _SHADOW_ALWAYS_ON_MEMBERS
               if members.get(m) != 'dispatched']
        bad += [f'{m}=missing' for m in _SHADOW_GATED_MEMBERS
                if members.get(m) == 'missing']
        if bad:
            return ("roster=complete requires every always-on member "
                    f"({', '.join(_SHADOW_ALWAYS_ON_MEMBERS)}) dispatched and no member "
                    f"missing, but {', '.join(bad)}")
    if roster == 'short' and not any(s == 'missing' for s in members.values()):
        return ("roster=short must name at least one missing roster member, but the "
                "enumeration lists none")
    return None


def _review_roster_marker(members: dict) -> str:
    """The hidden marker the single combined review-roster enumeration row carries — one
    `_encode_reuse_roster` payload over the whole map, decoded back by
    `_review_roster_members`."""
    return _checkpoint_marker(
        f'{_REVIEW_ROSTER_KEY_PREFIX}{_encode_reuse_roster(members)}')


def _render_review_roster(members: dict) -> str:
    """The combined roster row's visible text: the count of `dispatched` members, then
    each `gated-off` and each `missing` member by name — e.g. `review roster: 5
    dispatched, gated-off: type-design-analyzer`."""
    dispatched = sum(1 for s in members.values() if s == 'dispatched')
    parts = [f'review roster: {dispatched} dispatched']
    gated = sorted(m for m, s in members.items() if s == 'gated-off')
    missing = sorted(m for m, s in members.items() if s == 'missing')
    if gated:
        parts.append(f'gated-off: {", ".join(gated)}')
    if missing:
        parts.append(f'missing: {", ".join(missing)}')
    return ', '.join(parts)


# issue #1509: the diff-profile row that authorizes a `skipped-intentional` checklist
# skip. These constants MIRROR scripts/review-engine-io.py's `small_diff` ceilings and
# `config_only` extension set; the workpad_compaction divergence test goes RED if they drift.
_REVIEW_COVERAGE_SMALL_DIFF_LINE_CEILING = 100   # total changed lines strictly below this
_REVIEW_COVERAGE_SMALL_DIFF_FILE_CEILING = 3     # changed-file count at most this
_REVIEW_COVERAGE_CONFIG_ONLY_EXTS = frozenset(
    {'.yml', '.yaml', '.json', '.md', '.toml', '.ini', '.lock', '.txt'})


def _parse_numstat_counts(numstat: str):
    """(file_count, changed_line_total) from `git diff --numstat` output (issue #1509).

    Sums added+deleted across all rows and counts one file per row: a binary row (`-` in
    both count columns) contributes 0 lines but 1 file. A row lacking the three
    tab-separated fields (a truncated line) or whose count column is neither an integer
    nor `-` is malformed — raise ValueError so the caller routes to an unresolvable
    measurement rather than trusting a wrong count."""
    files = 0
    lines = 0
    for row in numstat.split('\n'):
        if not row:
            continue
        parts = row.split('\t')
        if len(parts) < 3:
            raise ValueError(f'malformed --numstat row {row!r}')
        for col in (parts[0], parts[1]):
            if col != '-':
                lines += int(col)  # ValueError on a non-integer column → unresolvable
        files += 1
    return files, lines


def _review_coverage_profile_disproof(facts) -> str | None:
    """Why the recomputed diff does NOT satisfy the profile row that authorizes a
    `skipped-intentional` skip, naming each failed condition and its measured value —
    or None when the profile row is confirmed (issue #1509). Assumes facts['resolved'].
    Checks the two ceilings and the config-only extension set only, in every repository:
    the profile row is repository-independent, so the reviewed diff's size and file types
    are the whole predicate."""
    reasons = []
    if facts['lines'] >= _REVIEW_COVERAGE_SMALL_DIFF_LINE_CEILING:
        reasons.append(
            f"the changed-line total {facts['lines']} is not below the ceiling of "
            f"{_REVIEW_COVERAGE_SMALL_DIFF_LINE_CEILING}")
    if facts['files'] > _REVIEW_COVERAGE_SMALL_DIFF_FILE_CEILING:
        reasons.append(
            f"the changed-file count {facts['files']} exceeds the ceiling of "
            f"{_REVIEW_COVERAGE_SMALL_DIFF_FILE_CEILING}")
    bad_ext = [p for p in facts['paths']
               if os.path.splitext(p)[1] not in _REVIEW_COVERAGE_CONFIG_ONLY_EXTS]
    if bad_ext:
        reasons.append(
            'these changed paths have a non-config-only extension: '
            + ', '.join(sorted(bad_ext)))
    return '; '.join(reasons) if reasons else None


def _review_coverage_dispositions(progress_content: str) -> dict:
    """Read {gap: (cause_class, reason)} from Progress disposition rows.
    Unreadable reasons become empty and fail validation; legacy markers without
    a cause class discharge nothing."""
    out = {}
    for line in (progress_content or '').splitlines():
        bullet = _PROGRESS_BULLET_RE.match(line)
        if not bullet:
            continue
        note = bullet.group(1).rstrip()
        m = _REVIEW_COVERAGE_DISPOSITION_MARKER_RE.search(note)
        if not m or m.end() != len(note):
            continue
        parts = m.group(1).split(':', 1)
        if len(parts) != 2:
            # Legacy two-operand marker (no cause-class): skip it so the gap it names
            # stays undischarged (issue #1984 AC6).
            continue
        gap, cause_class = parts
        if gap in out:
            # Two rows for one gap: which disposition the gate judges would depend on
            # row order, so refuse rather than pick one — the same fail-closed posture
            # `_review_coverage_payloads`' duplicate handling takes for the record.
            # The producer already refuses a repeated gap within a call; this arm
            # covers a row planted by hand or by an older workpad.py.
            out[gap] = _REVIEW_COVERAGE_DUPLICATE_DISPOSITION
            continue
        rm = _review_coverage_disposition_reason_re(gap).search(note)
        out[gap] = (cause_class, rm.group(1).strip() if rm else '')
    return out


# The sentinel a duplicated gap resolves to. It is not a reason, so it can never
# satisfy the reason check; the rejection below names it specifically.
_REVIEW_COVERAGE_DUPLICATE_DISPOSITION = object()


def _review_coverage_reason_rejection(reason):
    """Why a disposition reason is unacceptable, or None when it is acceptable.
    Returns a message fragment so both the write-time validation and the read-time
    verdict refuse identically."""
    if reason is _REVIEW_COVERAGE_DUPLICATE_DISPOSITION:
        return ('two disposition rows name that gap, so which reason applies is '
                'unresolvable; remove the duplicate row')
    stripped = (reason or '').strip()
    if '<!--' in stripped or '-->' in stripped:
        # The reason rides the row's visible text, ahead of the row's own marker, so
        # an embedded comment delimiter would truncate the read-back or swallow the
        # marker. Refuse at write time rather than storing a reason the gate will
        # later fail to resolve.
        return 'it contains an HTML-comment delimiter, which the row cannot carry'
    if stripped.lower() in _REVIEW_COVERAGE_BOILERPLATE:
        return 'it is a generic placeholder'
    if len(stripped) < _REVIEW_COVERAGE_REASON_MIN_LEN:
        return (f'it is shorter than {_REVIEW_COVERAGE_REASON_MIN_LEN} characters '
                'and so cannot name the specific gap')
    return None


def _review_coverage_dispatch_uncorroborated(record: dict, roster_members: dict) -> bool:
    """True when a `dispatch=attempted` record with a measured roster is not
    corroborated by the combined roster row's per-member entries covering all four
    always-on reviewers with at least one reading `dispatched` (issue #1984). Shared by the write-time
    `--record-review-coverage` validator and the read-time Complete-gate verdict so the
    corroboration cannot hold at write time yet lapse at finalize over a legacy record.
    A non-measured roster (the lost-write `unestablished` shape) is never uncorroborated
    here — it is exempt and carries no rows."""
    if (record.get('dispatch') != 'attempted'
            or record.get('roster') not in ('complete', 'short')):
        return False
    all_present = all(m in roster_members for m in _SHADOW_ALWAYS_ON_MEMBERS)
    any_dispatched = any(roster_members.get(m) == 'dispatched'
                         for m in _SHADOW_ALWAYS_ON_MEMBERS)
    return not all_present or not any_dispatched


def _review_coverage_roster_facts(roster_members: dict) -> tuple[bool, bool]:
    """`(has_missing, has_dispatched)` over the roster rows, shared by both cause-class
    enforcement points."""
    has_missing = any(s == 'missing' for s in roster_members.values())
    has_dispatched = any(
        roster_members.get(m) == 'dispatched' for m in _SHADOW_ALWAYS_ON_MEMBERS)
    return has_missing, has_dispatched


def _review_coverage_disposition_cause_rejection(
        cause_class, *, has_missing_roster_row, has_dispatched_roster_row):
    """Validate cause vocabulary and roster corroboration for both writer and gate.
    Corroboration is roster-global: environment-denial needs any missing member;
    dispatched-but-lost needs a dispatched always-on member. The corroborating
    member need not correspond to the disposed gap."""
    if cause_class not in _REVIEW_COVERAGE_CAUSE_CLASSES:
        return (f"carries cause class {cause_class!r}, which is not one of "
                f"{', '.join(_REVIEW_COVERAGE_CAUSE_CLASSES)}")
    if cause_class == 'environment-denial' and not has_missing_roster_row:
        return ("carries cause class 'environment-denial' but no roster row records a "
                "member 'missing', so the denied capability is uncorroborated")
    if cause_class == 'dispatched-but-lost' and not has_dispatched_roster_row:
        return ("carries cause class 'dispatched-but-lost' but no always-on reviewer's "
                "roster row records 'dispatched', so no dispatch is on record")
    return None


def _review_coverage_marker(payload: str) -> str:
    """The hidden marker a review-coverage record row carries."""
    return _checkpoint_marker(_REVIEW_COVERAGE_KEY_PREFIX + payload)


def _review_coverage_disposition_marker(gap: str, cause_class: str) -> str:
    """The hidden marker a review-coverage disposition row carries (issue #1984 added
    the trailing `:<cause-class>` segment). `gap` is colon-free, so the reader's one
    `split(':', 1)` on the captured payload cleanly separates gap from cause class."""
    return _checkpoint_marker(
        _REVIEW_COVERAGE_DISPOSITION_KEY_PREFIX + gap + ':' + cause_class)


def _render_review_coverage_disposition(gap: str, reason: str) -> str:
    """The disposition row's visible text. Coupled to
    `_review_coverage_disposition_reason_re()`, which builds the per-gap pattern that
    reads the reason back off this exact rendering — change one and the other stops
    resolving."""
    return f'review-coverage disposition — gap={gap}; reason: {reason}'


_REVIEW_COVERAGE_REFLECTION_PREFIX = (
    "review coverage gap in this run's own review pass — gap=")
# The pre-#1510 spelling (issue #1510 reworded the prefix). The strip below reads BOTH, so a
# bullet a prior code version wrote is cleaned when a fresh record supersedes it across an
# upgrade — otherwise a stale friction bullet survives and keeps tripping the retrospective gate.
_REVIEW_COVERAGE_REFLECTION_PREFIX_SUPERSEDED = (
    'review coverage gap carried forward — gap=')


def _strip_review_coverage_reflection_bullets(content: str) -> str:
    """Remove reflections paired with stripped dispositions using current/legacy prefixes.
    Superseded evidence must not leave permanent retrospective friction."""
    kept = [ln for ln in content.splitlines(keepends=True)
            if _REVIEW_COVERAGE_REFLECTION_PREFIX not in ln
            and _REVIEW_COVERAGE_REFLECTION_PREFIX_SUPERSEDED not in ln]
    return ''.join(kept)


def _strip_review_coverage_marker_rows(content: str) -> str:
    """Remove the `## Progress` review-coverage record row, EVERY disposition row, and
    EVERY roster-member enumeration row.

    Called both when a fresh record supersedes the previous one — a surviving disposition
    or roster row would answer for a gap or a member the new record may not report — and
    by the Phase 1.3 resume strip, because a coverage record describes *this* attempt and
    a resumed run must not inherit an earlier attempt's answer."""
    kept = [ln for ln in content.splitlines(keepends=True)
            if not _REVIEW_COVERAGE_MARKER_RE.search(ln)
            and not _REVIEW_COVERAGE_DISPOSITION_MARKER_RE.search(ln)
            and not _REVIEW_ROSTER_MARKER_RE.search(ln)]
    return ''.join(kept)


def _strip_review_coverage_disposition_rows(content: str, gaps) -> str:
    """Remove only the named gaps' disposition rows, leaving the coverage record.

    What a dispositions-only write needs: re-stating one gap's reason replaces that
    row rather than leaving two rows for one gap, while the record those dispositions
    explain survives — stripping it would leave the gate reading 'unestablished'."""
    wanted = set(gaps)
    kept = []
    for ln in content.splitlines(keepends=True):
        m = _REVIEW_COVERAGE_DISPOSITION_MARKER_RE.search(ln)
        # The capture is `<gap>[:<cause-class>]` (issue #1984); match on the gap part
        # so a re-stated gap's row is replaced regardless of its cause class.
        if m and m.group(1).split(':', 1)[0] in wanted:
            continue
        kept.append(ln)
    return ''.join(kept)


# Issue #2026: the human review-waiver disclosure's checkpoint key, reserved so no
# `## Progress` free-text channel can plant the marker a genuine waiver writes.
_REVIEW_WAIVED_KEY_PREFIX = 'review-waived:'
_REVIEW_WAIVED_KEY = _REVIEW_WAIVED_KEY_PREFIX + 'human'


# Reuse records survive inherited-checkpoint stripping because they bind inputs.
# Resolve the live issue digest and git identities before crediting a match;
# unreadable inputs remain unestablished.
_PLAN_INPUTS_KEY_PREFIX = 'plan-inputs:'
_PLAN_INPUTS_MARKER_RE = re.compile(
    _MARKER_NS_RE + r'checkpoint plan-inputs:([^\s]+?) -->'
)
_REUSABLE_REVIEW_KEY_PREFIX = 'reusable-review:'
_REUSABLE_REVIEW_MARKER_RE = re.compile(
    _MARKER_NS_RE + r'checkpoint reusable-review:([^\s]+?) -->'
)
# Mirrors the clean approve tokens `loop-verdict-marker.py` prints after
# `CLEAN-FULL`; the suite fails when the two sets diverge.
_REUSABLE_REVIEW_VERDICTS = (
    'approve', 'approve-with-notes', 'approve-with-caveat',
    'approve-with-advisory-notes')
_REUSABLE_REVIEW_CHECKLISTS = ('complete', 'skipped-intentional')
_SHA40_RE = re.compile(r'\A[0-9a-f]{40}\Z')
_SHA256_HEX_RE = re.compile(r'\A[0-9a-f]{64}\Z')


def _encode_reuse_roster(members: dict) -> str:
    return '_'.join(f'{m}.{members[m]}' for m in sorted(members))


def _decode_roster_payload(payload: str):
    """The ordered `(member, status)` pairs a `_encode_reuse_roster` payload encodes, or
    None when any pair is malformed — no `.` separator, an unknown member, or an unknown
    status. Duplicate members are NOT judged here (the pairs are returned as-is); each
    caller decides — the reusable-review record refuses a duplicate, the roster row maps
    it to `_REVIEW_ROSTER_DUPLICATE`. The inverse of `_encode_reuse_roster`, and nothing
    more."""
    pairs = []
    for pair in payload.split('_') if payload else []:
        member, sep, status = pair.partition('.')
        if (not sep or member not in _SHADOW_ROSTER_MEMBERS
                or status not in _ROSTER_MEMBER_STATUSES):
            return None
        pairs.append((member, status))
    return pairs


def _parse_reusable_review_payload(payload: str):
    """The stored record as a dict, or None when any field is malformed."""
    fields = (payload or '').split(':')
    if len(fields) != 6:
        return None
    head, merge_base, digest, verdict, checklist, roster = fields
    if not (_SHA40_RE.match(head) and _SHA40_RE.match(merge_base)
            and _SHA256_HEX_RE.match(digest)):
        return None
    if verdict not in _REUSABLE_REVIEW_VERDICTS:
        return None
    if checklist not in _REUSABLE_REVIEW_CHECKLISTS:
        return None
    pairs = _decode_roster_payload(roster)
    if pairs is None:
        return None
    members: dict = {}
    for member, status in pairs:
        if member in members:
            return None
        members[member] = status
    if (any(members.get(m) != 'dispatched' for m in _SHADOW_ALWAYS_ON_MEMBERS)
            or 'missing' in members.values()):
        return None
    return {'head': head, 'merge_base': merge_base, 'digest': digest,
            'verdict': verdict, 'checklist': checklist, 'roster': members}


def _reuse_record(progress_content: str, kind: str):
    """('ok', record) | ('absent'|'duplicate'|'malformed', None) for one family.

    Only tail-anchored producer rows count, as for the review-coverage family."""
    pattern = (_PLAN_INPUTS_MARKER_RE if kind == 'plan'
               else _REUSABLE_REVIEW_MARKER_RE)
    payloads = list(_review_coverage_marker_rows(progress_content, pattern))
    if not payloads:
        return 'absent', None
    if len(payloads) > 1:
        return 'duplicate', None
    if kind == 'plan':
        if not _SHA256_HEX_RE.match(payloads[0]):
            return 'malformed', None
        return 'ok', {'digest': payloads[0]}
    record = _parse_reusable_review_payload(payloads[0])
    return ('ok', record) if record else ('malformed', None)


def _unticked_review_rows(progress_content: str) -> list[str]:
    """The Review-block rows (all but the later AC gate) with no ticked row.

    Adoption skips the review worker that ticks them, so the completed attempt
    must already have ticked every one."""
    ticked = [m.group(4).lower() for line in (progress_content or '').splitlines()
              if (m := _CHECKBOX_ROW_RE.match(line)) and m.group(2) != '[ ]']
    return [substr for _text, substr in _REVIEW_BLOCK_ROWS
            if (_text, substr) != _AC_GATE_ROW
            and not any(substr.lower() in row for row in ticked)]


def _strip_marker_rows(content: str, pattern) -> str:
    return ''.join(ln for ln in content.splitlines(keepends=True)
                   if not pattern.search(ln))


# The checkpoint key namespaces that belong to a validated marker family, each paired
# with the flag that owns it. `_plan_checkpoints` refuses a generic `--checkpoint` in
# any of them, so a family's validation cannot be bypassed through the generic head.
_RESERVED_CHECKPOINT_KEY_PREFIXES = (
    (_REVIEW_COVERAGE_DISPOSITION_KEY_PREFIX, '`--review-coverage-disposition`'),
    (_REVIEW_ROSTER_KEY_PREFIX, '`--record-roster-member`'),
    (_REVIEW_COVERAGE_KEY_PREFIX, '`--record-review-coverage`'),
    (_COMPLETION_MARKER_KEY_PREFIX, '`--record-completion-evidence`'),
    (_COMPLETION_CI_MARKER_KEY_PREFIX, '`--record-completion-evidence-ci`'),
    (_COMPLETION_CLOUD_CI_MARKER_KEY_PREFIX,
     '`--record-completion-evidence-cloud-ci`'),
    (_RESUME_POINT_MARKER_KEY_PREFIX, '`--record-resume-point`'),
    (_PLAN_INPUTS_KEY_PREFIX, '`--record-plan-inputs`'),
    (_REUSABLE_REVIEW_KEY_PREFIX, '`--record-reusable-review`'),
    (_REVIEW_WAIVED_KEY_PREFIX, '`--review-waived-by`'),
    (_PRIOR_STATUS_MARKER_KEY_PREFIX, '`reset-resume-status` (issue #137)'),
)


# The free-text guard's per-family screens (issue #321): derived from
# `_RESERVED_CHECKPOINT_KEY_PREFIXES` and `_MARKER_NS_RE` so a family added to that
# list is screened with no edit here. Each prefix ends
# in `:`, so a family whose name is a prefix of another (`review-coverage:` vs.
# `review-coverage-disposition:`) cannot cross-match — the colon is a boundary.
_RESERVED_CHECKPOINT_MARKER_SCREENS = tuple(
    (re.compile(_MARKER_NS_RE + 'checkpoint ' + re.escape(_prefix)), _owner)
    for _prefix, _owner in _RESERVED_CHECKPOINT_KEY_PREFIXES
)


def _reserved_checkpoint_marker_owner(text: str | None) -> str | None:
    """Return the owning flag of the first reserved checkpoint family whose marker
    appears anywhere in `text`, else None. The note-text
    guard and the two exempted-producer operand screens all read this, so one list —
    `_RESERVED_CHECKPOINT_KEY_PREFIXES` — drives both the key guard and the note-text
    guard."""
    for _screen, _owner in _RESERVED_CHECKPOINT_MARKER_SCREENS:
        if _screen.search(text or ''):
            return _owner
    return None


def _reserved_marker_error(source: str, owner: str) -> _UpdateError:
    """The shared refusal a caller-supplied channel raises when its text carries a
    reserved checkpoint marker (issue #321). `source` names the channel; `owner` is the
    owning flag from `_RESERVED_CHECKPOINT_KEY_PREFIXES` the guard resolved."""
    return _UpdateError(
        f"{source} carries a reserved checkpoint marker; record it with {owner} "
        "instead, the flag that owns that family. No PATCH was made.")


def _required_artifact_verdict(progress_content: str) -> None:
    """Require a Progress marker for each declared artifact, using any accepting
    clean/tier-refused key. Pure validation: raise _UpdateError
    before PATCH; repairs belong to producers."""
    for artifact in _REQUIRED_ARTIFACTS:
        present = any(
            progress_content.count(_checkpoint_marker(key)) > 0
            for key in artifact['accept_keys']
        )
        if not present:
            raise _UpdateError(
                "refusing to finalize Status: Complete — the ## Progress section "
                f"carries no row for the required run artifact {artifact['key']!r} "
                "[missing-artifact]. Record it by completing "
                f"{artifact['producer']}. No PATCH was made."
            )


def _review_coverage_verdict(progress_content: str) -> None:
    """Validate durable post-mutation Progress coverage or accepted gap dispositions.
    Absent/duplicate/malformed coverage is unestablished. Dispositions require
    attempted dispatch; a never-dispatched pass cannot explain its way to completion.
    Pure read: violations raise _UpdateError before PATCH."""
    payloads = _review_coverage_payloads(progress_content)
    record = (_parse_review_coverage_payload(payloads[0])
              if len(payloads) == 1 else None)
    if record is None:
        if not payloads:
            why = 'no review-coverage record is present'
        elif len(payloads) > 1:
            why = (f'{len(payloads)} review-coverage records are present; exactly '
                   'one is required')
        else:
            why = f'the review-coverage record {payloads[0]!r} is malformed'
        raise _UpdateError(
            "refusing to finalize Status: Complete — "
            f"{why}, so the run's review coverage is UNESTABLISHED "
            "[review-coverage-unestablished]. Record it with `workpad.py update "
            "<issue> --record-review-coverage <coverage> <dispatch> <roster> "
            "<checklist>` at the Phase 3.3 review exit. No PATCH was made."
        )
    incoherent = _review_coverage_incoherence(record)
    if incoherent:
        raise _UpdateError(
            "refusing to finalize Status: Complete — the review-coverage record "
            f"({_render_review_coverage_state(record)}) is internally incoherent: "
            f"{incoherent}, so the run's review coverage is UNESTABLISHED "
            "[review-coverage-unestablished]. Re-stamp it at the Phase 3.3 review "
            "exit. No PATCH was made."
        )
    # The roster cross-check is enforced at WRITE time (a `complete`/`short` record
    # cannot be recorded without a coherent per-member enumeration), so a record that
    # reaches finalize carrying NO enumeration predates issue #1512 — a legacy workpad,
    # which the issue does not re-validate retroactively. Re-run the check here only when
    # an enumeration is present, so a legacy `complete` record still finalizes while a
    # record whose enumeration IS present stays cross-checked as defense-in-depth.
    roster_members = _review_roster_members(progress_content)
    if roster_members is _REVIEW_ROSTER_UNDECODABLE:
        raise _UpdateError(
            "refusing to finalize Status: Complete — "
            + _REVIEW_ROSTER_UNDECODABLE_TAIL)
    roster_incoherent = (_review_roster_incoherence(record, roster_members)
                         if roster_members else None)
    if roster_incoherent:
        raise _UpdateError(
            "refusing to finalize Status: Complete — the review-coverage record "
            f"({_render_review_coverage_state(record)}) is incoherent with the shadow "
            f"roster enumeration: {roster_incoherent}, so the run's review coverage is "
            "UNESTABLISHED [review-coverage-unestablished]. Enumerate the shadow's "
            "per-member dispatch outcomes with `--record-roster-member <member> "
            "<status>` at the Phase 3.3 review exit. No PATCH was made."
        )
    # #1984: re-run the write-time dispatch-corroboration here, as defense-in-depth for a
    # record persisted by a pre-#1984 writer — only when a roster enumeration is present
    # (a legacy rosterless record stays grandfathered, exactly like the roster
    # cross-check above), and after that cross-check so a `complete` shortfall keeps its
    # existing `[review-coverage-unestablished]` message. This closes the read-time gap
    # where a `short` roster whose rows name no dispatched member could reach Complete.
    if roster_members and _review_coverage_dispatch_uncorroborated(record, roster_members):
        raise _UpdateError(
            "refusing to finalize Status: Complete — the review-coverage record "
            f"({_render_review_coverage_state(record)}) reads dispatch=attempted with a "
            "measured roster, but its per-member enumeration does not cover every "
            "always-on reviewer with at least one dispatched "
            "[review-coverage-dispatch-uncorroborated]. No PATCH was made."
        )
    gaps = _review_coverage_gaps(record)
    if not gaps:
        return
    dispositions = _review_coverage_dispositions(progress_content)
    missing = [g for g in gaps if g not in dispositions]
    if missing:
        raise _UpdateError(
            "refusing to finalize Status: Complete — the recorded review coverage is "
            f"incomplete ({_render_review_coverage_state(record)}) and gap(s) "
            f"{', '.join(missing)} carry no "
            "disposition [review-coverage-gap]. Either complete the review pass, or "
            "record one `--review-coverage-disposition <gap> <cause-class> \"<reason>\"` per gap "
            "naming what was not verified and why. No PATCH was made."
        )
    # #1230: the disposition is an honest-degradation record, never an election
    # channel. It is available only over a fan-out that WAS dispatched — a run that
    # never dispatched (or cannot establish that it did) stops instead of completing.
    if record['dispatch'] != 'attempted':
        raise _UpdateError(
            "refusing to finalize Status: Complete — the review-coverage record reads "
            f"dispatch={record['dispatch']}, so no shadow fan-out is on record as "
            "having been attempted; a disposition cannot carry an undispatched pass "
            "[review-coverage-undispatched]. Stop at a non-terminal or Blocked status "
            "naming the cause instead. No PATCH was made."
        )
    # `roster_members` was read above for the roster cross-check.
    has_missing_roster_row, has_dispatched_roster_row = _review_coverage_roster_facts(
        roster_members)
    for gap in gaps:
        entry = dispositions[gap]
        if entry is _REVIEW_COVERAGE_DUPLICATE_DISPOSITION:
            raise _UpdateError(
                "refusing to finalize Status: Complete — the disposition for gap "
                f"{gap!r} does not state an acceptable reason: "
                f"{_review_coverage_reason_rejection(entry)} "
                "[review-coverage-boilerplate]. Name the specific gap and why it is "
                "being carried forward. No PATCH was made."
            )
        cause_class, reason = entry
        # #1984: cause-class admissibility is defined once, in
        # `_review_coverage_disposition_cause_rejection`; do not restate it here.
        _cause_rej = _review_coverage_disposition_cause_rejection(
            cause_class, has_missing_roster_row=has_missing_roster_row,
            has_dispatched_roster_row=has_dispatched_roster_row)
        if _cause_rej:
            raise _UpdateError(
                "refusing to finalize Status: Complete — the disposition for gap "
                f"{gap!r} {_cause_rej} [review-coverage-cause-inadmissible]. "
                "No PATCH was made."
            )
        rejection = _review_coverage_reason_rejection(reason)
        if rejection:
            raise _UpdateError(
                "refusing to finalize Status: Complete — the disposition for gap "
                f"{gap!r} does not state an acceptable reason: {rejection} "
                "[review-coverage-boilerplate]. Name the specific gap and why it is "
                "being carried forward. No PATCH was made."
            )


def _extension_row_verdict(progress_content: str) -> None:
    """Require each present extension row ticked or named in a state-not-established note.
    Absent legacy rows are tolerated. Pure read; violations raise _UpdateError."""
    lines = progress_content.split('\n')
    offending = []
    for _phase, text, substr in _EXTENSION_ROWS:
        row = next(
            (
                m for ln in lines
                if (m := _CHECKBOX_ROW_RE.match(ln))
                and substr.lower() in m.group(4).lower()
            ),
            None,
        )
        if row is None:
            continue  # wholly-absent row → legacy workpad tolerance, never refused
        if row.group(2) != '[ ]':
            continue  # ticked → satisfied
        note_present = any(
            not _CHECKBOX_ROW_RE.match(ln)
            and substr.lower() in ln.lower()
            and 'state not established' in ln.lower()
            for ln in lines
        )
        if not note_present:
            offending.append((text, substr))
    if offending:
        rows = '\n'.join(
            f'    - [ ] {t}\n      accepted note: '
            f'{s[0].upper()}{s[1:]} — state not established (<cause>)'
            for t, s in offending
        )
        raise _UpdateError(
            "refusing to finalize Status: Complete — "
            f"{len(offending)} prompt-extension row(s) resolved-but-unrecorded: each "
            "is unticked and has no note line holding both its row name and the phrase "
            "`state not established` (tick it once the extension's state was observed, "
            "or record its accepted note, before finalizing) "
            f"[extension-row-unrecorded]:\n{rows}"
        )


# Keyed checkpoints replay without PATCH/timestamp changes.
# Validate structure before mutation; repair absent Progress in nonempty bodies.
# Use strict end anchoring: Python's $ also accepts a trailing newline, which
# would break the single-line marker. Handoff records are validated offline.
_CHECKPOINT_KEY_RE = re.compile(r'\A[A-Za-z0-9._:-]+\Z')


def _checkpoint_marker(key: str) -> str:
    """The hidden HTML-comment marker a checkpoint row carries so a replay can
    detect the key without changing the visible timestamped-note rendering."""
    return f'<!-- prflow:checkpoint {key} -->'


# Required artifacts pair accepting keys with the command quoted on refusal.
# The table drives both terminal validation and resume stripping.
_REQUIRED_ARTIFACTS = (
    {
        'key': 'base-update-checkpoint-4',
        'accept_keys': (
            'base-update-checkpoint-4',
            'base-update-checkpoint-4-tier-refused',
        ),
        'producer': (
            "the Phase 4.3 base-update checkpoint 4 step "
            "(update-branch-checkpoint.sh, recorded on the workpad with "
            "`workpad.py update <issue> --checkpoint base-update-checkpoint-4 "
            "\"<token>\"`; a tier-refused run instead records "
            "`--checkpoint base-update-checkpoint-4-tier-refused`)"
        ),
    },
)

# Attempt-scoped strip keys derive from artifact accept_keys.
# They exclude gha keys, so this strip cannot erase run-scoped cloud records.
_REQUIRED_ARTIFACT_CHECKPOINT_KEYS = tuple(
    key for artifact in _REQUIRED_ARTIFACTS for key in artifact['accept_keys']
)


def _repair_missing_progress_section(body: str) -> str:
    """Restore an absent Progress section in a nonempty workpad.
    Empty bodies and existing/duplicate Progress sections remain unchanged."""
    if not body.strip():
        return body
    preamble, sections = _split_sections(body)
    # `_find_section` is the file's canonical (case-insensitive) section locator —
    # the same one `_plan_checkpoints` and every Progress writer use, so "present"
    # cannot mean something different here than it does downstream. It answers with
    # the FIRST match, which is why the duplicate-section shape still reaches
    # `_plan_checkpoints`' own count check and fails closed there.
    if _find_section(sections, 'Progress') is not None:
        return body
    # Deliberately SILENT here — the caller announces it, and only once the rest of
    # `--checkpoint`'s validation has passed. Breadcrumbing from inside the repair
    # would claim a self-heal that a later structural raise (a multi-line text, a
    # duplicate marker) then discards with zero PATCH, telling a maintainer the
    # workpad was rewritten when nothing was written at all.
    return _join_sections(
        preamble, _insert_section_at_head(sections, '## Progress', ''),
    )


def _announce_progress_repair() -> None:
    """Report repair only after all mutation validation succeeds, the body-size limit
    included, before returning for PATCH."""
    sys.stderr.write(
        "workpad.py update: '## Progress' was absent; re-created it at the head of "
        "the section list so the checkpoint could be recorded (issue #1347 repair)\n"
    )


# The marker of every declared key, derived once at import from the key set above —
# never a transcribed literal, so adding a key extends the strip by construction.
_REQUIRED_ARTIFACT_MARKERS = tuple(
    _checkpoint_marker(key) for key in _REQUIRED_ARTIFACT_CHECKPOINT_KEYS
)


# Attempt-scoped checkpoints (issue #1947): a checkpoint key under this prefix
# records something THIS run did, so `--strip-inherited-checkpoints` clears such rows
# from the `## Progress` section it rewrites (a survivor elsewhere draws its warning).
_ATTEMPT_CHECKPOINT_KEY_PREFIX = 'attempt:'
_ATTEMPT_CHECKPOINT_MARKER_RE = re.compile(
    _MARKER_NS_RE + 'checkpoint ' + re.escape(_ATTEMPT_CHECKPOINT_KEY_PREFIX))


def _strip_required_artifact_checkpoint_rows(content: str) -> str:
    """Strip inherited required-artifact keys.
    The declared keys exclude gha run-scoped rows, which remain untouched."""
    kept = [ln for ln in content.splitlines(keepends=True)
            if not any(v in ln for v in _REQUIRED_ARTIFACT_MARKERS)]
    return ''.join(kept)


class _NoOpReplay(Exception):
    """Successful checkpoint/tick replay, raised before mutation.
    The caller may echo the unchanged body but neither timestamps nor PATCHes it."""

    def __init__(self, kind: str = 'checkpoint'):
        super().__init__(kind)
        self.kind = kind


def _has_non_checkpoint_mutation(args) -> bool:
    """True when the update carries at least one mutation OTHER than `--checkpoint`/`--replace-checkpoint`.

    Drives the AC14 idempotency short-circuit: a checkpoint-only call whose keys are
    all already present and that carries no other mutation is a pure no-op. A
    `--checkpoint` combined with any of these still refreshes `Last updated` and
    PATCHes once (and does not duplicate an existing checkpoint)."""
    return any([
        args.status, args.branch, getattr(args, 'branch_from_head', False),
        args.run_link, args.pr_link,
        args.tick_progress, args.tick_plan, args.tick_plan_n,
        args.tick_ac, args.tick_ac_n, args.rewrite_ac,
        args.replace_plan_file, args.replace_acs_file, args.set_reproduction_file,
        args.note, args.reflection, args.reflection_file,
        getattr(args, 'note_file', None),
        args.record_classification, args.reconcile_reproduction,
        args.scope_decision_deferred, args.scope_decision_rewritten,
        args.bind_scope_decisions, args.mark_deferred_filed,
        getattr(args, 'mark_deferred_filed_file', None),
        getattr(args, 'record_completion_evidence', None),
        getattr(args, 'record_completion_evidence_ci', None),
        getattr(args, 'record_completion_evidence_cloud_ci', None),
        getattr(args, 'invalidate_completion_evidence', False),
        getattr(args, 'record_review_coverage', None),
        getattr(args, 'review_coverage_disposition', None),
        getattr(args, 'strip_inherited_checkpoints', False),
        getattr(args, 'reconcile_extension_rows', False),
        getattr(args, 'record_resume_point', None),
        getattr(args, 'record_verification_evidence', False),
        getattr(args, 'record_plan_inputs', False),
        getattr(args, 'record_reusable_review', None),
        getattr(args, 'adopt_reusable_review', False),
        getattr(args, 'strip_prior_status_marker', False),
        getattr(args, 'review_due', False),
    ])


# `update` operands that select or guard the call rather than mutate the body.
_REPLAY_CONTEXT_ARGS = frozenset({
    'issue', 'marker', 'repo_root', 'claim_identity', 'expect_comment_id',
    'expect_status', 'print_body', 'func', 'cmd',
})
_TICK_ARGS = frozenset({
    'tick_progress', 'tick_plan', 'tick_plan_n', 'tick_ac', 'tick_ac_n',
})


def _is_satisfied_tick_replay(body: str, args) -> bool:
    """Recognize calls containing only already-satisfied ticks through the real resolvers.
    Misses, new ticks and any other mutation keep ordinary validation. Any other
    truthy operand outside _REPLAY_CONTEXT_ARGS counts, so a new flag needs no entry
    here; a single-value operand supplied as '' or 0 does not count."""
    tick_reqs = (
        ('Progress', list(args.tick_progress or []), []),
        ('Plan', list(args.tick_plan or []), list(args.tick_plan_n or [])),
        ('Acceptance Criteria', list(args.tick_ac or []),
         list(args.tick_ac_n or [])),
    )
    if not any(substrs or ns for _section, substrs, ns in tick_reqs):
        return False
    if any(value for name, value in vars(args).items()
           if name not in _REPLAY_CONTEXT_ARGS and name not in _TICK_ARGS):
        return False

    _preamble, sections = _split_sections(body)
    for section_name, substrs, ns in tick_reqs:
        if not substrs and not ns:
            continue
        idx = _find_section(sections, section_name)
        if idx is None:
            return False
        _heading, content = sections[idx]
        for text in substrs:
            try:
                content, ticked_now = _tick_checkbox(content, text, section_name)
            except _TickMatchError:
                return False
            if ticked_now:
                return False
        for n in ns:
            try:
                content, ticked_now = _tick_checkbox_by_index(
                    content, n, section_name)
            except _TickMatchError:
                return False
            if ticked_now:
                return False
    return True


def _require_arity(flag: str, value: object, n: int, labels: tuple[str, ...]) -> None:
    """Validate that a fixed-`nargs` operand is a length-`n` sequence before any
    positional unpack, raising a named `_UpdateError` (structural — no PATCH) on a
    wrong shape. argparse enforces this for every CLI invocation, so the guard exists
    for the programmatic caller (the suite builds `args` directly and can pass a short
    list, a long one, or a bare string). A `str` is rejected explicitly: it is a
    sequence, so a 2-char string like `"k1"` would otherwise unpack silently into
    `('k', '1')` and write a corrupt row rather than raising (issue #1501)."""
    labels_txt = ', '.join(labels)
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise _UpdateError(
            f"{flag} takes exactly {n} values ({labels_txt}); got a non-sequence "
            f"{value!r}. No PATCH was made."
        )
    if len(value) != n:
        raise _UpdateError(
            f"{flag} takes exactly {n} values ({labels_txt}); got {len(value)}. "
            f"No PATCH was made."
        )


def _plan_checkpoints(body: str, checkpoint_reqs,
                      flag: str = '--checkpoint') -> list[tuple[str, str]]:
    """Validate all checkpoint requests before returning absent (key, text) pairs.
    Exactly one in-Progress marker is replay. Reject invalid/repeated keys, empty
    body, missing/duplicate Progress, and outside/duplicate markers.
    Replace-checkpoint reuses validation; flag names the caller in diagnostics."""
    # 1. Key grammar — checked first so a bad key fails before any body inspection.
    #    A key repeated within one batch is also structural: both copies would see
    #    in_prog==0 (the body is read once, before any insert) and be appended, so
    #    _apply_mutations would write the marker twice — wedging every future replay
    #    of that key on the `in_prog > 1` check below. Reject it up front instead.
    _seen_keys: set[str] = set()
    for _req in checkpoint_reqs:
        # Arity before the positional unpack (issue #1501): a wrong-length element —
        # or a bare string like `"k1"`, which would unpack silently into `key='k',
        # text='1'` and write a corrupt checkpoint row — raises a named refusal here
        # rather than a bare traceback below.
        _require_arity(flag, _req, 2, ('KEY', 'TEXT'))
        key, _text = _req
        if not _CHECKPOINT_KEY_RE.match(key):
            raise _UpdateError(
                f"{flag} key {key!r} is invalid; keys must match "
                f"[A-Za-z0-9._:-]+ . No PATCH was made."
            )
        if key in _seen_keys:
            raise _UpdateError(
                f"{flag} key {key!r} appears more than once in a single "
                f"batch; keys must be unique per call. No PATCH was made."
            )
        # Reserved key namespaces (issue #1453). The generic `--checkpoint` head would
        # otherwise write a row in one of the validated marker families, bypassing that
        # family's own validation — for a review-coverage disposition that includes the
        # `dropped-failed` reflection the disposition writer files by construction, so
        # the retrospective routing the dedicated flag guarantees would be defeatable
        # through a different flag. Refuse, naming the flag that owns the namespace.
        for _prefix, _owner in _RESERVED_CHECKPOINT_KEY_PREFIXES:
            if key.startswith(_prefix):
                raise _UpdateError(
                    f"{flag} key {key!r} is in the reserved {_prefix!r} "
                    f"namespace; record it with {_owner} instead, the flag that owns "
                    "that namespace. No PATCH was made."
                )
        # A line boundary splits the row across physical lines and leaves the marker
        # on the LAST one — so a line-filtering strip (`--strip-inherited-checkpoints`,
        # `_strip_completion_marker_rows`) removes the marker while orphaning the
        # visible text, leaving the human-readable workpad and the machine-read field
        # asserting opposite things. Reject it before any PATCH, exactly as
        # `--record-classification` rejects a multi-line rationale (issue #1347).
        if not _is_single_line(_text):
            raise _UpdateError(
                f"{flag} text for key {key!r} must be a single line (a line "
                f"boundary would split the row and orphan its marker). No PATCH was "
                f"made."
            )
        _seen_keys.add(key)
    # 2. Canonical ## Progress: non-empty body + exactly one Progress heading.
    # Split the body's sections ONCE and both count and locate Progress from that
    # single parse (rather than a separate finditer scan) — the canonical
    # section-locating idiom the rest of the file uses.
    if not body.strip():
        raise _UpdateError(
            f"{flag} requires a canonical workpad body, but the body is "
            "empty/whitespace-only [empty-body]. Remedy: reconstruct the workpad "
            "with `workpad.py new-body` + `create` (a whitespace-only body has no "
            "front matter, so re-creating one section alone would still fail every "
            "other mutation). No PATCH was made."
        )
    _pre, _sections = _split_sections(body)
    n_prog = sum(1 for h, _c in _sections if h.strip().lower() == '## progress')
    if n_prog != 1:
        raise _UpdateError(
            f"{flag} requires exactly one '## Progress' section, but "
            f"{n_prog} are present [duplicate-progress]. Remedy: edit the workpad so "
            f"exactly one '## Progress' section remains (the checkpoint is never "
            f"merged or reordered across duplicates). No PATCH was made."
        )
    _pidx = _find_section(_sections, 'Progress')
    prog_content = _sections[_pidx][1]
    # 3. Per-key marker cardinality: absent (insert), once-in-Progress (replay),
    #    or a structural failure (outside Progress / duplicate).
    inserts: list[tuple[str, str]] = []
    for key, text in checkpoint_reqs:
        marker = _checkpoint_marker(key)
        total = body.count(marker)
        in_prog = prog_content.count(marker)
        if total != in_prog:
            raise _UpdateError(
                f"{flag} key {key!r} marker appears outside the "
                f"'## Progress' section [marker-anomaly]. Remedy: move the "
                f"checkpoint row into '## Progress' (its marker is only read there); "
                f"choosing which copy is authoritative cannot be automated. No PATCH "
                f"was made."
            )
        if in_prog > 1:
            raise _UpdateError(
                f"{flag} key {key!r} marker appears {in_prog} times in "
                f"'## Progress' (expected 0 or 1) [marker-anomaly]. Remedy: remove "
                f"the duplicate checkpoint row so exactly one remains; choosing which "
                f"copy is authoritative cannot be automated. No PATCH was made."
            )
        if in_prog == 0:
            inserts.append((key, text))
    return inserts


def _validate_scope_decision_pr(raw: str, flag: str) -> str:
    """Accept a PR number as GitHub writes it, or the literal `pending`, else abort.

    Structural (no PATCH) rather than a coerced default: a mistyped PR value
    would produce a record that binds to no PR at all, and a record that covers
    nothing is exactly what makes the Phase 0.4 membership check report a drop
    the run had in fact audited.
    """
    value = raw.strip()
    if value == _SCOPE_DECISION_PENDING_PR or re.fullmatch(r'[1-9][0-9]{0,8}', value):
        return value
    raise _UpdateError(
        f"{flag}: PR must be 1 to 9 digits with no leading zero, or the literal "
        f"'{_SCOPE_DECISION_PENDING_PR}', got {raw!r}. No PATCH was made."
    )
