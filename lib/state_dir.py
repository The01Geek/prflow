#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Daniel Radman
# SPDX-License-Identifier: MIT
"""state_dir.py -- PRFlow's state-directory resolution contract for the PYTHON readers.

The shell sibling is ``lib/resolve-state-dir.sh``. The two are a COUPLED PAIR and
are edited together: a ``.sh`` cannot be exec'd from these readers on Windows
([WinError 193] -- the issue-#275 rule that keeps ``workpad.py`` reading its
config in-process), and a ``.py`` cannot be sourced into a shell.
"""
from __future__ import annotations

import os

# Coupled with lib/resolve-state-dir.sh; a suite assertion fails when the two
# disagree.
STATE_DIR_CURRENT = ".prflow"


def resolve_state_dir(repo_root: str) -> str:
    """Return the state-directory path under *repo_root*.

    Always returns a path, never raises: the caller composes its own file path
    underneath and applies its own absent-file handling.
    """
    return os.path.join(repo_root, STATE_DIR_CURRENT)


def state_config_path(repo_root: str, filename: str = "config.json") -> str:
    """Convenience wrapper: the resolved path to a file inside the state dir."""
    return os.path.join(resolve_state_dir(repo_root), filename)
