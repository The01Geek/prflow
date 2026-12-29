---
title: "Implementation Problems"
description: "Recover an implement run that stops before it produces a finished pull request."
---

Match the stop you are looking at to an entry below, run its diagnostic command, then apply its fix.

<AccordionGroup>

<Accordion title="A declared issue dependency is still open">

**Symptom:** the run stops as Blocked before it creates a branch, and names an issue number the issue body mentions.

PRFlow reads the issue body for a declared prerequisite. Show the lines that could declare one outside a `## Dependencies` section, then compare them with the table:

```bash
gh issue view <number> --json body --jq .body | grep -inE '(depends|blocked|follow-up|after).*#'
```

Outside `## Dependencies`, these phrases declare a blocking dependency, each followed by one or more issue numbers:

| Phrase | Example |
| --- | --- |
| `depends on` | `Depends on #123` |
| `blocked by` | `Blocked by #123 — the schema has to land first` |
| `follow-up to` | `Follow-up to #123` |
| `build after`, `start after`, `land after`, `merge after`, `implement after` or `ship after` | `Build after PR #123 merges` |
| `after`, when every character before it on the line is a space, tab, `>`, `*` or `-` | `After #123 lands, do this` |

`PR`, `issue` or `pull request`, singular or plural, can stand before the number, as in `Depends on PR #123`. The last row is the exception: a line-opening `After PR #123` does not declare #123.

One phrase can name several issues at once, as in `blocked by #10 and PR #11`.

Inside `## Dependencies`, every `#N` is also a blocking dependency, a bare `- #123` bullet included. The section ends at the next line that starts with one to six `#` and whitespace, even inside a code block. A line there is exempt when it is outbound: `blocks`, `blocking`, `unblocks`, `unblocking`, `prerequisite for`, `required by` or `must merge before` with a number within about 30 characters after it, as in `Blocks #123`.

<Warning>
`follow-up to #123` reads like ordinary prose. People write it to record where the work came from, not to say the work is blocked, and PRFlow still treats it as a blocking dependency. If you meant a non-blocking reference rather than ordering, record it in `Technical Context` as `Related work: #123`, or reword the provenance, for example to `this continues the work in #123`.
</Warning>

Check whether the named prerequisite is actually still open:

```bash
gh issue view <prerequisite> --json state,title
```

Close or merge the prerequisite, or correct the issue text. Then start the run again. A phrase that points the other way, such as `Blocks #123` or `Required by #123`, is read as an outbound relation and does not block the run.

If the run says a dependency could not be resolved, that is not the same as closed. Fix GitHub authentication or repository access, then retry.

</Accordion>

<Accordion title="PRFlow could not reproduce the bug">

**Symptom:** the run stops as Blocked on a bug issue, and the workpad records a reflection beginning `cannot reproduce:` followed by the obstacle it hit.

Reproduction is a hard gate for a bug issue. PRFlow will not plan a fix for a defect it has not seen happen, because a fix aimed at a guess is worse than no fix. It records the obstacle instead of inventing one.

Read what it recorded:

```bash
gh issue view <number> --comments
```

The workpad comment holds the obstacle. Then give the run what it was missing by editing the issue's `Current Behavior` section: the exact steps, the input that triggers the defect, the environment it happens on and the output you actually see against the output you expect. If the defect only happens in one environment, say which. If a fact genuinely cannot be established, write that down rather than leaving it out.

Start the run again once the issue carries reproduction steps a second person could follow.

</Accordion>

<Accordion title="The issue has no acceptance criteria">

**Symptom:** nothing fails. The run finishes and reports Complete, and the workpad's acceptance-criteria section reads `_(none provided in issue body)_`.

Check whether the issue has the section at all:

```bash
gh issue view <number> --json body --jq .body | grep -n "^## Acceptance Criteria"
```

<Warning>
With no criteria, the acceptance-criteria gate has nothing to check and passes trivially. A Complete on such a run means the run finished, not that the requested outcome was verified. Do not read it as evidence.
</Warning>

Write acceptance criteria into the issue before you run it. Each one is a testable statement about observable behavior, written as a markdown checkbox:

```markdown
## Acceptance Criteria

- [ ] Running `make check` on a repository with no config prints the missing-config remedy and exits 1
- [ ] An existing config is left byte-identical
```

Then start the run again. [Create an issue](/docs/workflows/spec) writes this section for you.

</Accordion>

<Accordion title="Acceptance criteria are written as prose or a numbered list">

**Symptom:** the issue clearly has criteria, but the run behaves as though it has none, and its workpad carries a reflection about the issue's accuracy that you did not cause.

PRFlow reads a criterion only when it is a markdown checkbox list item: `- [ ]`, `- [x]`, `* [ ]` or `* [x]`. Bold paragraphs such as `**AC1 — ...**` and numbered lists such as `1. ...` parse to zero items, exactly as an absent section would.

Count the checkbox rows in the issue:

```bash
gh issue view <number> --json body --jq .body | grep -cE "^[*-] \[[ xX]\]"
```

A count of 0 with a visible criteria section is this case. The run does not stop: it hand-extracts the criteria and records that it had to, which is the reflection you are reading. That reflection is about the issue's shape, not about your code.

Rewrite each criterion as a checkbox row, then start the run again so the machine-readable path is used.

</Accordion>

<Accordion title="The working tree has uncommitted changes">

**Symptom:** a local run stops as Blocked before it creates a feature branch, and the workpad lists the changed tracked files it found. With no workpad yet, the run reports the stop directly.

**Cloud runs.** A cloud run does not stop for tracked changes. It inspects them, restores the ones setup or line-ending normalization produced, keeps any that are the run's own uncommitted work, notes its decision in the workpad reflections and continues. If the reflections show setup rewriting tracked files on every run, make every `setup.install` command leave tracked files unchanged (for example, a lockfile your package manager rewrites), and match your repository's line-ending and `.gitattributes` normalization.

**Local runs.** The rest of this entry applies.

PRFlow reaches this point still on your base branch, before any feature branch exists. Rather than sweep your uncommitted changes into a stray commit on the base branch, it stops and leaves your tree untouched.

List what it found:

```bash
git status --porcelain --untracked-files=no
```

<Warning>
This is a terminal stop, and it moves nothing. Your changes are still in your working tree exactly as you left them.
</Warning>

Commit those changes on a branch of your own, or stash them:

```bash
git stash
```

Then start the run again. Untracked files do not trigger this stop; only tracked changes do. PRFlow never restores, commits or stashes files in a local tree.

</Accordion>

<Accordion title="The feature branch is checked out in another worktree">

**Symptom:** branch setup reports that the branch is checked out in another worktree, naming that worktree's path when it can be read. The run does not switch into that worktree. What happens next depends on whether the issue has an open pull request on that branch:

- **Open pull request:** the run stops as Blocked, and the workpad reflection reads `Branch setup stopped: landing stopped, no recovery: resume-precheck-checkout-did-not-land; branch-live-in-other-worktree`, with the pull request number in the setup record. It does not cut a new branch, because that would open a second pull request for the same issue.
- **No open pull request** (`branch-live-in-other-worktree`): the run continues on the branch it was started on when that branch belongs to this issue, and otherwise on a new branch cut from the base. If that recovery also stops, the run ends Blocked.

A worktree in the middle of a rebase or bisect of the branch counts too. `git worktree list` shows that worktree as detached and the report names no path; finish or abort the rebase or bisect there to free the branch.

List your worktrees and find the one holding the branch:

```bash
git worktree list
```

<Warning>
PRFlow shares the working tree it was started in and cannot move into another one, so the run never uses the branch the other worktree holds. A run that cut a new branch leaves the other worktree's branch and its commits untouched.
</Warning>

A worktree left behind by an earlier session is common, for example after a `claude --worktree` session. To have the run use that branch, free it, then start the run again:

```bash
git worktree remove <path>
```

To keep that worktree, or when it is your main checkout, which Git will not remove, switch it off the branch instead by running this in it:

```bash
git switch --detach
```

If Git refuses because the worktree is locked, unlock it first, then remove it:

```bash
git worktree unlock <path>
```

If the worktree's directory is already gone but `git worktree list` still shows it, clear the stale entry, unlocking a locked one first because `prune` skips it silently:

```bash
git worktree prune
```

Finish and remove the other worktree, or move its work elsewhere. Use `git worktree remove --force` only when you are sure that worktree holds nothing you want.

</Accordion>

<Accordion title="A resumed branch cannot be brought to its pushed commits">

**Symptom:** a resumed run stops as Blocked during branch setup, and the workpad reflection reads `Branch setup stopped: landing stopped, no recovery: resume-precheck-checkout-did-not-land; <reason>`, or `recovery invocation also stopped` in place of `landing stopped, no recovery` when the stop came while recovering from an earlier one.

When a run resumes an open pull request, or a branch an earlier run pushed, it brings your local branch of the same name to the commits already pushed for it: it moves the branch only when no commit is lost, and keeps a branch that already contains those commits as it is. The `<reason>` names the cause:

- `local-branch-diverged`: Your local branch holds commits that are on no branch fetched from `origin`, and the pushed branch holds commits your local branch lacks.
- `move-refused`: The move was refused and your local branch is still where it was, typically because an uncommitted or untracked file in your working tree would be overwritten.
- `branch-fetch-failed`: The branch could not be fetched from the remote.
- `branch-busy-in-other-worktree`: Another worktree is in the middle of a rebase or bisect of your current branch, so Git will not move it. Finish or abort that rebase or bisect, then start the run again.
- `branch-live-in-other-worktree`: The open pull request's branch is checked out in, or being rebased or bisected by, another worktree; see *The feature branch is checked out in another worktree* above.
- `fetched-tip-lacks-pr-head`: The fetched branch does not contain the pull request's head commit, for example after a force-push during setup.
- `recover-adopt-lacks-origin-tip`: After an earlier branch-setup stop, the run chose to continue on your current branch, but that branch lacks commits already pushed for it.
- `checkout-refused`, `git-state-unestablished` or `upstream-not-set`: Git refused the checkout; a repository state the check needs could not be established (for example, a git read failed, a shallow clone could not be deepened, or the base branch could not be fetched); or the branch could not be set to track its own remote branch.

Compare your local branch with the pushed one:

```bash
git fetch origin +refs/heads/<branch>:refs/remotes/origin/<branch>
git log --oneline --left-right <branch>...origin/<branch>
```

Lines marked `<` are commits only your local branch has; lines marked `>` are commits only the pushed branch has.

<Warning>
For `local-branch-diverged`, `move-refused`, `branch-busy-in-other-worktree`, `branch-fetch-failed`, `fetched-tip-lacks-pr-head` and `recover-adopt-lacks-origin-tip`, your local branch is left where it was. With `upstream-not-set`, the branch was already checked out at the pushed commits, or ahead of them, and only its tracking setting failed.
</Warning>

Keep any local-only commits you want on a branch of your own, commit or stash conflicting files, then start the run again. A fetch failure or a force-push during setup usually clears on a plain re-run.

</Accordion>

<Accordion title="The branch-state check refuses to adopt the branch">

**Symptom:** the run stops before implementation and says it could not confirm that the existing commits on the feature branch belong to this issue's earlier work.

The run compares the feature branch against the base branch. List the commits that are on the branch but not on the base:

```bash
git log --oneline origin/<base>..<branch>
```

A refusal means those commits could not be shown to be the run's own prior work. That usually happens when the branch was created from an unpushed local commit, so it carries unrelated history that every later step would treat as part of this change.

Check the workpad's branch and pull-request links, and confirm the remote branch still exists and points where you expect:

```bash
git ls-remote origin <branch>
```

<Warning>
Do not clear the refusal by deleting the commits you do not recognize. Reconcile or publish that history on purpose first. The check is read-only and has moved nothing.
</Warning>

</Accordion>

<Accordion title="Every required change is under .github/workflows/">

**Symptom:** a cloud run stops as Blocked rather than opening an empty pull request, and names workflow files.

The built-in token cannot push a change to a workflow file. When every acceptance criterion needs that capability, the run has nothing it can ship.

Check what the issue requires:

```bash
gh issue view <number> --json body --jq .body | grep -n ".github/workflows/"
```

Either run the issue with a human credential, or configure the optional GitHub App with both `Contents: write` and `Workflows: write`. See [Cloud Setup](/docs/runs/cloud/setup). If only part of the work is workflow-bound, PRFlow can defer that part and ship the rest.

</Accordion>

<Accordion title="CI verification wait printed FAILED">

**Symptom:** with CI verification enabled, the workpad or run log shows a first line of the form `FAILED <request-id> run=<run-id> url=<url> conclusion=failure`, then `failed-job:` and `recap:` lines, or `recap-status: unestablished — <reason>`.

The helper already named the failed jobs and the suite identifiers. Do not treat a `recap-status:` line as a test identifier. Repair each `recap:` identifier and each `failed-job:` name, re-run the covering checks on the current tree, then request CI again.

When the helper could not fetch jobs or logs, open the run URL from the `FAILED` line:

```bash
gh run view <run-id> --log-failed
```

Expected result: the failed jobs and a `Failure recap:` block whose `  - ` bullets match the identifiers a current helper would print as `recap:` lines.

The first `FAILED` line and exit status 7 are unchanged. `PASSED`, `CANCELLED`, `SUPERSEDED` and `PENDING` are also unchanged.

</Accordion>

<Accordion title="CI verification wait printed CANCELLED, SUPERSEDED or STALLED">

**Symptom:** `wait` exits 6 with a `CANCELLED`, `SUPERSEDED` or `STALLED` line. `STALLED <request-id> run=<run-id> url=<url> queued-for=<n>s cancel=ok job=<job name>` means a job waited for a runner for at least the `--cancel-queued-after` bound, so PRFlow cancelled the run. `cancel=failed` means the cancel call did not succeed: unless an earlier `wait` for that request printed `CANCELLED`, `SUPERSEDED` or `STALLED … cancel=ok`, a later `request` without `--force-dispatch` reuses the newest unsettled run it has correlated for that head, normally that same run, and the next `wait --cancel-queued-after` retries the cancel if a job is still queued past the bound. You can also cancel the run yourself from its URL.

None of these carries a verdict on the change. Request CI again for the same head.

</Accordion>

<Accordion title="A verification command was denied">

**Symptom:** the run stops and names a command it needed but was not allowed to run.

Check the grant list for the implementation path:

```bash
jq '.prflow_implement.allowed_tools' .prflow/config.json
```

The full fix, including why a grant added by the same pull request does not apply to that pull request's own run, is in [Command Problems](/docs/troubleshooting/commands).

</Accordion>

<Accordion title="The run has no verification command">

**Symptom:** the run stops Blocked at its final verification, or the workpad shows `refusing to finalize Status: Complete — no completion-evidence marker of any family present [missing-evidence]`.

Check that `.prflow/tmp/` is git-ignored:

```bash
git check-ignore .prflow/tmp/x
```

It prints `.prflow/tmp/x` when the rule is in place; no output means it is missing, so add a `/tmp/` line to `.prflow/.gitignore`. If your repository has no verification command, name one in `.prflow/skill-extensions/implement.md`, including one that checks against a live service such as a database. See [Verify against a live service](/docs/configuration/skill-extensions#write-one). Make sure the command writes nothing into the checkout, then run again.

</Accordion>

<Accordion title="The run stopped midway">

**Symptom:** the workpad shows a status that is not Complete, and no finished pull request exists.

Read the workpad and the run it came from:

```bash
gh issue view <number> --comments
gh run view <run-id> --log-failed
```

The workpad holds the branch link, the pull-request link and the run's own record of where it stopped. Fix the cause it names, then post the original implement comment again. The new run reuses the same workpad and adopts any checkpoint that was already pushed.

A run interrupted before its first branch checkpoint may have no recoverable code. A cancelled run is terminal and is never resumed for you. See [Cloud Recovery](/docs/runs/cloud/recovery).

</Accordion>

</AccordionGroup>

## Related Articles

- [Implement](/docs/workflows/implement)
- [Workpads and Resume](/docs/concepts/workpads-and-resume)
- [Verification](/docs/concepts/verification)
- [Cloud Recovery](/docs/runs/cloud/recovery)
