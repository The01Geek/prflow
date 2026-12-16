#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Daniel Radman
# SPDX-License-Identifier: MIT
# resolve-state-dir.sh — PRFlow's state-directory resolution contract, sourced by
# SHELL callers that resolve the repo-root-anchored state directory. Its Python sibling
# is lib/state_dir.py; the two are a COUPLED PAIR and are edited together, because a
# `.sh` cannot be exec'd from the Python readers on Windows ([WinError 193], the
# issue-#275 rule) and a `.py` cannot be sourced into a shell.
#
# Defines/assigns only; deliberately no set -e/-u — safe to source into a caller
# with its own shell options.

# Coupled with lib/state_dir.py; a suite assertion fails when the two disagree.
PRFLOW_STATE_DIR_CURRENT='.prflow'

# prflow_state_dir <repo_root>
#   Prints the state-directory path for $1 on stdout, always exit 0. Callers
#   compose their own file path under it and apply their own absent-file handling.
prflow_state_dir() {
  printf '%s' "${1:-}/${PRFLOW_STATE_DIR_CURRENT}"
}
