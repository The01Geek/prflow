---
title: "Review Settings"
description: "Configure review verdicts, fix routing, progress and legacy automatic-review controls."
---

Tune the shared review engine and the local review-and-fix loop to match your repository's risk and verification needs.

## Review Engine

| **Setting** | **Type and accepted values** | **Fallback or scaffold** | **Tier and security note** | **Example** |
| --- | --- | --- | --- | --- |
| `prflow_review.verdict_severity_threshold` | `critical`, `important` or `suggestion` | `critical` | Standalone review and review-and-fix review pass. Also weighs failed verification-checklist items by their severity, except that one about inert prose counts at its capped grade, and one re-checking an earlier finding about a self-contradicting change rejects at any severity; an inconclusive item never rejects. Lowering the threshold makes more findings and failed checklist items reject. | `"verdict_severity_threshold": "critical"` |
| `prflow_review.live_progress_comment_enabled` | Boolean | `true` | Pull-request review. When true, each run maintains its own progress comment. Comment writes are best effort. | `"live_progress_comment_enabled": true` |
| `prflow_review.dependency_sources` | Array of glob strings (non-recursive; a relative one resolves against the repository root) | `[]` | Review checklist checks. Lists directories holding installed library source, such as a Python `site-packages`, a PHP `vendor/` or a JavaScript `node_modules/` directory, so checks can read a library's code; nothing is run. Checks read whatever version is installed there, so install the versions your repository locks (for example, from its lock file). Read from the reviewed base commit's config, so a change applies to reviews whose base already contains it. A pattern cannot contain a comma, a wildcard does not match a name starting with a dot, and a directory the reviewed commits track (or track a file under) is dropped. | `"dependency_sources": [".venv/lib/python3.*/site-packages"]` |
| `prflow_review.source_view` | `live` or `copy` | `copy` when unset | Local review, review-and-fix and implementation. How review agents read source files; see [Source Views](#source-views). Read from the reviewed base commit's config. | `"source_view": "live"` |
| `prflow_review.stale_prose.enabled`, `prflow_review.stale_prose.severity` | Boolean; `critical`, `important` or `suggestion` | Ignored | Deprecated: the review engine no longer runs the stale-prose check. Existing values still validate; remove them when convenient. | — |
| `review_status_labels.enabled` | Boolean | `false`; only the JSON boolean `true` or the string `"true"` enables | Cloud pull-request review. Off by default, so no label request is made unless you opt in. When on, a cloud review keeps one managed label — `PRFlow:Reviewing`, `PRFlow:Approved`, `PRFlow:ReviewRejected` or `PRFlow:ReviewStuck` — on the pull request and each issue it closes, so review state is visible from the issue and pull-request lists. Best-effort: label errors never change a run's outcome, and unmanaged labels are left in place. Local reviews and review-and-fix runs write no label. | `"review_status_labels": { "enabled": true }` |

## Review and Fix

| **Setting** | **Type and accepted values** | **Fallback or scaffold** | **Tier and security note** | **Example** |
| --- | --- | --- | --- | --- |
| `prflow_review_and_fix.fix_severity_threshold` | `critical`, `important` or `suggestion` | `important` | Local review-and-fix and implementation's inline fix loop. Also routes failed verification-checklist items by their severity; an inconclusive item is never sent to the fixer. Findings and failed checklist items severe enough to cause a rejection, and findings exempt from rejection because a decided acceptance criterion decides them, remain eligible for correction at every value. | `"fix_severity_threshold": "important"` |
| `prflow_review_and_fix.fix_below_threshold_iterations` | Integer zero or greater | `1` | Local review-and-fix and implementation's inline fix loop. Below-`important` findings that `fix_severity_threshold` admits route to the fixer only during this many leading iterations; after that window, an iteration with no Critical or Important finding parks each below-`important` finding as advisory and holds back each below-`important` failed checklist item. Set at or above `max_iterations` to restore the previous behavior; set `0` to park below-`important` findings from the first iteration. Findings that drove a rejection, and findings exempt from rejection because a decided acceptance criterion decides them, always route regardless. | `"fix_below_threshold_iterations": 1` |
| `prflow_review_and_fix.max_iterations` | Integer one or greater | `5`; values below one clamp to one | Review-and-fix. Higher values can increase cost. | `"max_iterations": 5` |
| `prflow_review_and_fix.efficiency_telemetry_enabled` | Boolean | `false` | Review-and-fix. False disables the effectiveness record and denied-command records; run workpads and cloud cost records still persist unless `telemetry.enabled` is false. | `"efficiency_telemetry_enabled": true` |
| `prflow_review_and_fix.efficiency_cut_candidate_min_dispatch` | Integer one or greater | `3` | Cross-run analysis. It is recorded for later analysis and does not cut an agent during the current run. | `"efficiency_cut_candidate_min_dispatch": 3` |
| `receiving_review.fix_severity_threshold` | `critical`, `important` or `suggestion` | `critical` | Direct use of the fix skill only. The review-and-fix loop uses its own threshold. | `"fix_severity_threshold": "critical"` |

## Source Views

Review agents compare two versions of your repository: the reviewed commit and its base. PRFlow gives them those versions in one of two modes.

- **Live mode** lets agents read files straight from your checkout. Setup copies only the files whose checkout content differs from the reviewed commits, so a review of a large repository starts much sooner.
- **Copy mode** (the default) copies both versions of the whole repository into the run folder before agents read anything.

Choose the mode for one run with `--live` or `--copy` on `/prflow:review` or `/prflow:review-and-fix`; you cannot give both. Without a flag, the run uses `prflow_review.source_view`, and copy mode when it is unset. Set it to `live` to turn live mode on for every local run without a flag. `/prflow:implement` has no flag, so the base branch's config is the only way to turn live mode on for it.

The flags work only in local runs. A pull-request comment with a flag on its command line starts no review, and a flag on another line is ignored. A run PRFlow recognizes as cloud (one where `GITHUB_ACTIONS` is `true`) uses copy mode, and records a warning when the key is set to `live`.

### When live mode can start

Setup starts live mode only when every condition holds; a condition it cannot check counts as failed:

- the run is not on GitHub Actions;
- `HEAD` is the reviewed commit, so a pull-request review needs that commit checked out;
- the change touches no submodule or symbolic link;
- the repository's own PRFlow copy in `.prflow/vendor/prflow/` holds no review helpers, unless setup runs from that copy;
- the change adds or changes no instruction file (such as a `CLAUDE.md` or `AGENTS.md` in a subfolder) or file one imports, and no such file is untracked and not ignored, newly staged or edited. The repository root's own `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md` and `.claude/` files, other than `.claude/rules/`, count only when an instruction file imports one, and files under `.prflow/tmp/` never count as untracked or edited.

When a condition fails in a local run:

| **Chosen by** | **Result** |
| --- | --- |
| `--live` | The review stops before any agent runs and names the condition. Fix it, or run with `--copy`. |
| `source_view` set to `live` | Copy mode, with a warning and a notice that names the condition. |

A value other than `live` or `copy` also gives copy mode with a warning. A misspelled string, such as `"Live"`, adds a notice in a local run; a cloud run gives no notice.

A fix loop running an older engine from the repository's own PRFlow copy uses copy mode, whatever the flag or config says. With `--live`, a fix loop can stop part-way when a fix makes a condition fail. A shadow pass whose conditions fail leaves the shadow unverified instead of stopping the loop.

### Which config sets the mode

A change to `prflow_review.source_view` reaches a review only when the reviewed base commit contains it. A standalone pull-request review can therefore use an older value, `current-branch` mode uses the base branch as last fetched, and a `source_view` value that is not committed has no effect.

### Line endings

Where files differ from their stored blobs only by git's line-ending conversion, for example blobs stored with LF and `core.autocrlf` set to `true`, live mode still serves those files from the checkout: setup hashes each one after git's conversion instead of copying it, and the check after each pass hashes the served files again. A file changed by Git LFS, another filter, an `ident` attribute or an encoding is copied.

### The check after each pass

Live mode checks that the checkout did not change during the review. If a file agents read from the checkout changed, or a commit or branch change moved `HEAD`, the review ends with no verdict and names what changed; if the check cannot confirm the checkout, the review ends with no verdict and says so. Nothing is restored, and findings already posted stay. Stop editing and run the review again, or use copy mode. A `/prflow:implement` run ends Blocked when this check finds that the checkout changed.

### Accepted risks

- Unchanged tracked and ignored instruction files load when an agent reads a file beside them.
- A change under review can put instructions in front of agents through a file that the repository's own root instruction files or a git-ignored instruction file imports, or that a symbolic link leads to. A change that adds or changes a file other instruction files import makes a live-mode condition fail.
- Agents without a shell can find files outside the reviewed commit when they search.
- A pass is wasted when a file agents read from the checkout changes during it, or when a commit or branch change moves `HEAD`.
- Live mode takes no snapshot of the checkout to compare after the agents run, so an agent's write goes unreported unless it moves `HEAD` or changes a file served from the checkout; a new untracked or ignored file, for example, is not caught.

## Review Example with Effectiveness Opt-In

```json
{
  "prflow_review": {
    "verdict_severity_threshold": "critical",
    "live_progress_comment_enabled": true
  },
  "prflow_review_and_fix": {
    "fix_severity_threshold": "important",
    "fix_below_threshold_iterations": 1,
    "max_iterations": 5,
    "efficiency_telemetry_enabled": true
  },
  "receiving_review": {
    "fix_severity_threshold": "critical"
  }
}
```

Expected result: a review rejects only on a critical finding, the fix loop corrects findings of important severity or worse and stops after at most five iterations, each run keeps its own progress comment on the pull request, and effectiveness telemetry is explicitly enabled.

To add house review rules that no setting expresses, such as a pattern your reviewers must always flag, write a [prompt extension](/docs/configuration/skill-extensions) for `review` and `review-and-fix`.

## Removed Automatic-Review Settings and the Retained Backstop

Fresh installs do not include automatic pull-request-triggered review. The `prflow_review.require_up_to_date`, `prflow_review.require_ci_green`, and every `prflow_runner` setting were removed from the shipped schema and example (issue #2071), and `install.sh` strips them from a consumer's `.prflow/config.json` on every apply. They are read only in a repository that still carries the withheld tier, and only until its next installer apply removes them. The `prflow_review.stall_backstop` settings are **not** part of that removed set — they remain, because the stall backstop is live.

| **Setting** | **Type and accepted values** | **Fallback** | **Status and security note** | **Example** |
| --- | --- | --- | --- | --- |
| `prflow_review.require_up_to_date` | Boolean | `true` | **Removed** (issue #2071): gone from the shipped schema/example and stripped on the next installer apply. Read only where the withheld tier remains installed. | `"require_up_to_date": true` |
| `prflow_review.require_ci_green` | Boolean | `true` | **Removed** (issue #2071): gone from the shipped schema/example and stripped on the next installer apply. Read only where the withheld tier remains installed. | `"require_ci_green": true` |
| `prflow_review.stall_backstop.enabled` | Boolean | `true` | Retained and live. Failure-recovery resume also needs an App and allowed bot identity. | `"enabled": true` |
| `prflow_review.stall_backstop.max_resume_attempts` | Integer zero or greater | `2` | Retained and live. `0` disables resume while retaining detection. | `"max_resume_attempts": 2` |
| `prflow_runner.effort` | `low`, `medium`, `high`, `xhigh` or `max` | absent runtime fallback: `high` | **Removed** (issue #2071): the whole `prflow_runner` section left the schema/example and is stripped on the next installer apply. Where the withheld runner is still installed, an absent key resolves to `high`. | `"effort": "low"` |
| `prflow_runner.provision_env` | Boolean | Runtime false | **Removed** (issue #2071); stripped on the next installer apply. Where the withheld runner is still installed, enabling it runs pull-request code with provisioned tools under a privileged workflow. | `"provision_env": false` |

The other `prflow_runner` settings — provider and allowed-tool — were removed by the same change; they are listed in [Model Providers](/docs/configuration/providers) and [Tool Permissions](/docs/configuration/tool-permissions).

## Remove the Withdrawn Automatic-Review Tier

This tier has been decommissioned and removed from PRFlow. A fresh install ships none of its workflow files. If your repository installed PRFlow long ago, your own tree may still carry those workflow files, and while they remain they still run.

<Warning>
  While those files remain, the withdrawn tier can keep running. It triggers on pull-request events, calls a reusable workflow with inherited secrets, checks out the pull request's own code and applies no check on who started the run. Remove it unless you have a specific reason to keep it.
</Warning>

To remove it, delete `.github/workflows/devflow-review.yml`, `.github/workflows/devflow-runner.yml` and `.github/workflows/telemetry-push.yml`.

<Warning>
  One step is yours, and no installer can do it. Remove the `Devflow Review` context from every branch protection rule or ruleset that requires it. If you leave it required, every later pull request waits forever on a check that nothing will report.
</Warning>

Do the branch-protection change in the same sitting as the removal. See [Automatic Review](/docs/runs/cloud/auto-review) for what the shipped alternative looks like, and [Human Control](/docs/concepts/human-control) for who may start a review today.
