#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Daniel Radman
# SPDX-License-Identifier: MIT
"""Refresh the Phase 3.1-placed ``[View run](...)`` line in a PR body.

Reads the PR body from stdin and takes the new run URL as ``argv[1]``; writes
the rewritten body to stdout. Rewrites **only** the Resolves-anchored
``[View run](...)`` line ``refresh`` describes — directly under ``Resolves #``
(older drafts) or one empty line below it (``resolve-existing-pr.sh``'s layout).
Any other ``[View run](`` occurrence a human added elsewhere (a Reviewer Notes
link, a code-block example) is preserved byte-for-byte.

Idempotent: re-running with the same URL reproduces the same body (the line is
replaced in place, never appended), so a second resume of the same run rewrites
the same line to the same URL with no duplication and no corruption.

Fail-closed caller contract (issue #493 empty-body hardening): a missing/empty
URL argument or empty stdin prints nothing and exits non-zero, so the caller's
non-empty guard skips the PATCH rather than blanking the PR body. The body/URL
round-trip is byte-faithful — ``split("\\n")``/``"\\n".join(...)`` adds and
removes no newline — so the caller's ``[View run](`` guard alone decides
whether a PATCH happens.
"""
import re
import sys

_RESOLVES = re.compile(r"Resolves #[0-9]+\r?")
_LINK = re.compile(r"\[View run\]\(([^()\s]*)\)(\r?)")
# [0-9], never \d: an unflagged \d accepts non-ASCII digits.
_RUN_URL = re.compile(r"(.*/actions/runs/)[0-9]+")


def _run_prefix(url):
    m = _RUN_URL.fullmatch(url)
    return m.group(1) if m else None


def refresh(body, url):
    """Return *body* with the Resolves-anchored ``[View run](...)`` line set to *url*.

    Adjacent: a ``[View run](`` line directly under a ``Resolves #`` line, any URL.
    Separated: a standalone ``Resolves #<digits>`` line, one empty line, then a
    standalone ``[View run](<url>)`` line whose URL shares *url*'s prefix through
    ``/actions/runs/`` and ends in an ASCII run ID; only its URL changes.
    Each line keeps its trailing ``\\r``.
    """
    lines = body.split("\n")
    prefix = _run_prefix(url)
    for i in range(1, len(lines)):
        cr = "\r" if lines[i].endswith("\r") else ""
        if lines[i].startswith("[View run](") and lines[i - 1].startswith("Resolves #"):
            lines[i] = "[View run](" + url + ")" + cr
        elif (prefix is not None and i >= 2 and lines[i - 1] in ("", "\r")
              and _RESOLVES.fullmatch(lines[i - 2])):
            m = _LINK.fullmatch(lines[i])
            if m and _run_prefix(m.group(1)) == prefix:
                lines[i] = "[View run](" + url + ")" + m.group(2)
    return "\n".join(lines)


def _force_utf8_streams():
    """Force stdin/stdout/stderr to UTF-8 with no newline translation on either end, so a
    native-Windows Python returns the body byte-for-byte as a POSIX one does. Never call
    this at import: doing so mutates the streams of any process that imports this module
    for tests. Tolerates a stream that has no usable `reconfigure` (issue #1762)."""
    for _stream, _newline in ((sys.stdin, ""), (sys.stdout, "\n"), (sys.stderr, "\n")):
        try:
            _stream.reconfigure(encoding="utf-8", newline=_newline)
        except (AttributeError, TypeError, ValueError, OSError):
            pass


def main():
    _force_utf8_streams()
    if len(sys.argv) < 2 or not sys.argv[1]:
        return 2
    body = sys.stdin.read()
    if not body:
        return 2
    sys.stdout.write(refresh(body, sys.argv[1]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
