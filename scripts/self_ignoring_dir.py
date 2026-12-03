# SPDX-FileCopyrightText: 2026 Daniel Radman
# SPDX-License-Identifier: MIT
"""The shared self-ignoring `.gitignore` directory guard."""

import os
import sys
from pathlib import Path


def ensure_self_ignoring_dir(base: Path) -> bool:
    """Ensure `base` exists and carries a `.gitignore`, creating one holding `*`.

    Returns True when a guard is in place (an existing one is left byte-unchanged,
    whatever it holds) and False when none can be created. A zero-byte guard left by
    a failed write would ignore nothing, so it is removed, and named on stderr when
    that removal also fails.
    """
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    guard = base / ".gitignore"
    try:
        fd = os.open(guard, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return True
    except OSError:
        return False
    try:
        os.write(fd, b"*\n")
    except OSError:
        os.close(fd)
        try:
            guard.unlink()
        except OSError as unlink_exc:
            print(
                f"prflow: left a zero-byte {guard} after a failed guard write "
                f"(unlink also failed: {type(unlink_exc).__name__}: {unlink_exc})",
                file=sys.stderr,
            )
        return False
    os.close(fd)
    return True
