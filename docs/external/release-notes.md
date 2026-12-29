---
title: "Release Notes"
description: "User-visible PRFlow changes, fixes and upgrade notes."
---

# Release Notes

This page summarizes user-visible PRFlow changes. For a complete change history, see [GitHub Releases](https://github.com/The01Geek/prflow/releases).

**Release cadence:** PRFlow versions continuously and publishes releases periodically, so a published version number skips the intermediate versions developed between two releases. A gap between consecutive tags is expected and does not mean a release is missing.

**Legacy review tier:** Entries about automatic pull-request-triggered review apply only to repositories that installed that tier before July 29, 2026. Fresh installations do not receive it. Use a collaborator comment with `/prflow:review` for the supported cloud review path.

## v2.76.0 — December 29, 2026

- **`/prflow:spec` gives its verification list a copy of your decisions, not the path to the run's own record.** Some verifiers had opened that record and passed claims by citing choices the run made itself. (#3962)
- **Reviews load your `review` extension once, at the start.** A review no longer spends a call at each later phase checking whether that file changed. (#1792)
- **A review finding that `/prflow:review-and-fix` disproves no longer becomes postponed work.** New `/prflow:implement` runs open no follow-up issue for it and add no "left out" note to the workpad. (#2282)
- **The `/prflow:implement` workpad no longer names a later base-branch merge as the reviewed commit.** It can also list files whose merge conflicts were resolved after the review, so you know what to check yourself. (#2758)
- **`/prflow:implement` can finish its acceptance-criteria check without a second verifier pass that only restates recorded evidence.** (#2768)
- **`/prflow:implement` recognizes more plain-word prerequisites, such as `depends on PR #N` and `build after #N`.** (#4103)
- **`/prflow:spec` no longer sets GitHub records and git refs aside as sources it cannot check.** Its questions to you can rest on what a cited pull request or branch shows. (#4132)
- **A late GitHub App token error no longer turns a finished cloud run red.** The run's log now
  warns that the token could not be created. (#4160)
- **Implement's checkpoints can save work to a branch whose first push failed.** Implement's
  branch setup no longer makes the base branch a new branch's push target. (#3563)
- **Updating a feature branch that tracks `origin`'s base branch no longer pushes its commits
  there.** (#4424)
- **The weekly retrospective looks for an existing issue before it files a finding.** It can comment on an open issue that a person filed instead of opening a new one. (#4400)
- **Reviews no longer ignore the `prflow_review.source_view` setting without saying so.** Local reviews of large repositories set to `live` can start sooner, without a full copy of the source. (#4383)

## v2.75.0 — December 28, 2026

- **Local `/prflow:implement` runs can keep waiting for a long review.** The review work already done can then be used rather than lost. (#4273)
- **`/prflow:review` no longer reports a rewritten acceptance criterion as narrowed scope.** The Issue Compliance section can now ask you to check a rewritten criterion against the issue's original. (#4353)
- **`/prflow:challenge` gives a reason when it recommends more than the smallest fix.** (#4336)
- **The review-and-fix loop can now keep working on, or report as unresolved, a defect it chose not to fix, instead of approving over it.** (#4370)
- **The weekly retrospective can mark a repeat of its own open issue with a recurrence comment that carries the finding, instead of filing a duplicate.** A repeat of a change closed as not planned can arrive linked to that earlier decision. (#4379)
- **The weekly report no longer has a "Won't-fix patterns re-raised this run" section.** (#4379)
- **`/prflow:review` can explain PRFlow's install manifest to its review agents.** The explanation says that a kept digest for a locally edited file and an empty version stamp are correct. (#4337)
- **The default Claude model is now Opus 5.6, and `/prflow:init` moves existing repositories to it.** A `claude_model` or `prflow_retrospective.audit_model` left on an earlier shipped Opus default becomes `claude-opus-5-6`; to stay on an older Opus, set `claude_model` under `prflow` and `prflow_implement`. (#4404)
- **`/prflow:review-and-fix` can now make an open design choice itself to fix a wrong or silently missing result it found.** Such a defect can be fixed in the loop instead of being left for the pull request review to reject. (#4179)
- **`/prflow:implement` can check a criterion about what instruction text says by reading that text, even when the text describes a stop.** `/prflow:spec` can now word an outcome that an agent produces as what its instructions say. (#4402)
- **`install.sh` and `/prflow:init` can install at the root of a linked `git worktree`.** (#2622)
- **`/prflow:implement` checkpoints detect staged changes hidden by Git settings.** A checkpoint can stop to protect local files and staged submodule updates. (#4351)
- **Node project detection now defaults to Node.js 24.** Your saved Node.js version stays in place. (#4377)

## v2.74.0 — December 21, 2026

- **Optimize checks the evidence before recommending changes.** It reports gaps in verification separately from findings. (#4341)
- **The installer's message about a kept version pin says how to hand the pin back.** It tells you to set `prflow_version` to an empty string and run the installer again. (#4303)
- **PR descriptions and weekly retrospectives misread fewer PR body words as issue references.** (#4243)
- **`/prflow:init` can now catch a missing release tag before it installs the cloud workflows.** The installer also no longer pins the commit of an unrelated Git repository that contains the plugin folder. (#4304)
- **`/prflow:implement` checkpoints can clear the stale staged copy left when a commit hook reformats a file, and can commit the rename of a file with a non-ASCII name.** A stale copy could make a later base-branch update stop the run. (#4328)
- **A failed cost-data helper now shows a warning on the workflow run.** It reaches your repository through `install.sh --apply`. (#4334)
- **The implement workpad status shows each review stage after a review loop.** It can read `Evaluating`, `Review due` or `Re-review 1/5`, so a pending second review no longer looks like a restarted counter. (#4314)
- **The installer can report a file you customized as `resolved` on later updates instead of re-creating its `.prflow-new` sidecar every time.** (#4315)
- **Reviews can read your checkout directly instead of copying the whole repository.** Local runs on large repositories can start much sooner: pass `--live` or `--copy` to `/prflow:review` or `/prflow:review-and-fix`, or set `prflow_review.source_view`, which `/prflow:implement` also follows; copy mode stays the default. (#4270)

## v2.73.0 — December 17, 2026

- **Initialization no longer claims the PRFlow marketplace is auto-updating.** It now reports auto-update as off or not confirmed, with the step to check and turn it on, and the installation guide explains how to enable auto-update. (#4292)
- **The implement acceptance-criteria check's instructions now send an output path it adds to a command, such as a `sqlcmd -o` log, to its own scratch folder.** (#4008)
- **The Release Notes page opens each new release with a heading naming its version.** You can see which version brings a change. (#4276)

## December 16, 2026

- **PRFlow no longer accepts the old DevFlow spellings of names it has renamed, and no longer warns about them.** Before upgrading, move what you still keep under an old spelling: a `.devflow/` folder with no `.prflow/` beside it to `.prflow/` (`git mv .devflow .prflow`), `devflow*` config keys to `prflow*`, `devflow:<agent>` review overrides to `prflow:<agent>`, `devflow-autopilot` in `allowed_bots` to `prflow-implementer`, and a local `devflow` plugin install to `prflow@devflow-marketplace`. Comment with `/prflow:` instead of `/devflow:`, and update installed cloud workflows together with the plugin. Records on a `devflow-telemetry` branch and PRs labelled only `DevFlow` are no longer read. (#4267)
- **On Windows, `/prflow:optimize` reports a symlink loop as a stale path, not as a file it could not read.** (#4285)

## December 15, 2026

- **A failed `.devflow/` to `.prflow/` migration no longer leaves PRFlow reading built-in defaults instead of your settings.** `/prflow:init` and `install.sh` now stop their setup and relay the migration's report and recovery advice, and an `install.sh` dry run no longer writes through symbolic links into your checkout. (#4261)
- **`/prflow:help` no longer makes a repository that still keeps its settings in `.devflow/` fall back to built-in defaults.** Help saved its reports under `.prflow/`, after which PRFlow ignored `.devflow/config.json`. Help and `/prflow:optimize` now read and save only in the folder the repository uses, help reads only files that belong to the checkout it diagnoses, and it saves its reports only inside the checkout it runs in. (#4257)
- **A `CLAUDE.local.md` in the review's copy of a pull request no longer loads as instructions for the review agents.** Letter-case variants of instruction file names, such as `claude.md`, are now covered too. (#4271)
- **On Windows, `install.sh --dry-run` can now preview a repository that holds a broken link, and changes that contain characters such as `→`.** Either one could stop the preview partway or make a finished one exit with an error. (#4277)

## December 14, 2026

- **`install.sh` and `/prflow:init` warn when an install would leave a committed PRFlow plugin copy unrefreshed.** When your repository tracks the plugin only under the old `.devflow/vendor/devflow/` path, the warning says how to save local edits, rerun the installer with `DEVFLOW_VENDOR=1` to refresh it, and what to check before committing. (#4230)
- **A resumed cloud `/prflow:implement` run points the draft pull request's run link at the resumed run.** It previously kept the earlier run's link when the link sat one empty line below `Resolves #<n>`, the layout new drafts use. (#4240)
- **The weekly retrospective no longer loses its analysis of a large pull request on Linux.** The pull request's collected data no longer passes through a single command-line argument, which failed with `Argument list too long`. (#4245)

## December 13, 2026

- **`/prflow:optimize` asks for approvals in fewer prompts and fixes the links, mentions and copies its edits would leave stale.** Several approval questions can share one prompt, and closely related small fixes to one file can be one question. A proposal that removes or renames a heading or file, or corrects a false claim, also fixes each reference to it or copy of it in the repository, and the run searches again after applying your approved edits. (#4202, #4204, #4210, #4214)
- **`/prflow:help` summarizes older installed PRFlow copies, and `/prflow:optimize` reads less and judges stale worktrees more reliably.** Help gives a count and the five newest older copies instead of listing each one. Optimize compares your memory with repository files by searching them instead of reading them whole, uses the branch's pull request state as a sign of whether a worktree is stale, and no longer takes the modification times of git's index or reflog files as signs of recent use. (#4201, #4207, #4213, #4214)
- **`/prflow:optimize` shows what a shortened, reworded, moved or merged rule would drop.** Each such proposal lists the conditions, exceptions and defaults the new text drops or weakens. Optimize also no longer proposes deleting a config key that `/prflow:init` would add back from its config template. (#4211, #4212)
- **`/prflow:optimize` now asks, after listing the files it changed, whether to commit and push them to a new pull request.** Without your yes the changes stay uncommitted, as before. (#4197)

## December 11, 2026

- **`/prflow:story` lets a product manager record a user story as a GitHub issue through a short interview in product terms.** A developer then refines the issue with `/prflow:spec`. (#4173)
- **The implement workpad status reads `Review & Fix` during review.** It can show the review-and-fix iteration, such as `Review & Fix (iteration 2/5)`. (#4174)
- **`workpad.py update --status` refuses a status text PRFlow cannot read back.** (#4174)
- **`/prflow:optimize` also checks your working environment and can clean up stale worktrees and flagged auto-memory text.** It reports stale git worktrees, an out-of-date plugin or vendored copy, config problems and telemetry-branch health, and treats its listed checks as a starting point for its own investigation. (#4178)
- **`/prflow:docs-sync-internal` no longer adds a `verified-against` comment to the pages it checks.** It no longer refreshes existing ones either, so you can delete them. (#2245)
- **`/prflow:review-and-fix` no longer stops when `.prflow/tmp/command-shapes.md` is missing.** Each review iteration also starts with fewer steps. (#3136)
- **Reviews in repositories with many files start sooner.** Review setup does less work per file when it builds its temporary copies of your source code. (#4182)
- **`/prflow:implement` names the fixes when it blocks only on skipped tests.** Its Blocked note says to scope the verification command in `.prflow/skill-extensions/implement.md` so it reports no skipped tests, or to publish the draft pull request by hand. (#4172)
- **Reviews in repositories with a `requesting-code-review` extension launch their agents sooner.** The review engine gives the final reviewer that policy as a file to read instead of copying its text into the reviewer's prompt, so the agents launched alongside it no longer wait for the copy. (#3017)

## December 10, 2026

- **`/prflow:optimize` audits the instruction files, skill extensions, configuration and memory that steer PRFlow runs, and applies only the edits you approve.** `/prflow:init` now also recognizes a `CLAUDE.md` kept in `.claude/`. (#4022)

## December 9, 2026

- **`/prflow:challenge` states the limits of its own result and briefs its independent auditor to follow the full challenge method.** It also continues when a skill extension fails to load, reads its own skill extension and the repository guidance a challenged pull request edits as the pull request's base revision has them, and runs a recorded case through any safeguard it proposes before claiming the safeguard catches it. (#3357, #4135, #4136, #4137, #4138)
- **A run on jq 1.6 no longer loses its effectiveness record to a variable name that jq rejects.** (#3311)

## December 8, 2026

- **The weekly retrospective can see which CI checks failed on a merged pull request.** Its per-pull-request analysis is given each failed check's name and conclusion, not only how many failed. (#3310)

## December 7, 2026

- **`/prflow:implement`'s CI-result check ignores workflow runs whose every job was skipped.** Such runs no longer use up any of the five runs it inspects, and its workpad note no longer reports them as unsettled. (#4159)
- **PR descriptions leave automated verification runs that have no result yet out of the Test Plan.** An update removes such a line, even one you added; the PR's checks show the run's live state. (#3479)
- **`/prflow:review-and-fix` no longer loses the location and kind of some review findings.** A finding the loop set aside and a later review raises again can then be matched to the original. (#2835)
- **Implement stops instead of opening a duplicate pull request for a branch another worktree holds.** The stop names the open pull request, so you can free the branch and start the run again. (#3954)

## December 5, 2026

- **`/prflow:review-and-fix` re-checks, in a later iteration, a serious problem one of its fixes added and could not clear, and returns REJECT naming it if it is still unresolved.** Leaving the problem unfixed to keep an earlier fix in place does not resolve it. (#2772)

## December 4, 2026

- **The weekly retrospective dates post-run commits from the pull request's ready-for-review event, not from commit logins.** A pull request reworked after its implement run can now go to analysis instead of being recorded as clean. (#2130)
- **`/prflow:fix` and `/prflow:review-and-fix` check AI instruction text a fix adds or moves against the other rules in its file.** They report a sentence that contradicts another rule there, or a move that puts a precondition after a sentence it must precede. (#2747)

## December 3, 2026

- **review-and-fix's iteration-record installer refuses a shadow checklist FAIL row that is not a JSON object, such as a bare id.** The loop can then record the full FAIL row, where the run used to end Blocked. (#4116)
- **Cloud runs longer than an hour can save their end-of-run telemetry again.** (#4117)
- **`/prflow:implement` adopts an issue's existing pull request again with gh 2.105.0 or later.** The workpad's pull request link now holds only the pull request's address, never gh's hint or warning text. (#4122)
- **Reviews on Windows stop at setup far less often over a virus scanner, the Search indexer or an IDE file watcher opening a new file in a temporary source copy.** A leftover temporary copy under `.prflow/tmp/review/` may now be named `view-head-<token>` or `view-base-<token>`, and you can delete it by hand. (#4124)
- **`/prflow:challenge` reports the worst outcomes of adopting a proposal as it stands.** Risks are listed worst first, the verdict can state the open question that would change it, and a challenge's size no longer decides whether an independent auditor is used. (#4130)
- **`/prflow:docs-sync-external`, `/prflow:docs-bootstrap-external` and `/prflow:docs-release-notes` check each claim they write against the code at the scope its sentence states.** On a docs page, a claim the code does not confirm is narrowed or removed rather than hedged. (#3798)

## December 1, 2026

- **`/prflow:implement`'s final verification step names the suite exit status it must record.** A run no longer needs a second whole-suite run to read that status. (#3460)
- **`/prflow:implement` can finish on a checkout that does not ignore its scratch directory.** The run can now add a self-ignoring `.prflow/tmp/.gitignore` to your checkout. (#4012)
- **`/prflow:spec` can now make a new input reader's realistic test fixture an acceptance criterion.** Before, the issue only named the fixture in its testing strategy, so `/prflow:implement` could finish without the test. (#4087)
- **`/prflow:review <number>` can review pull requests whose diff GitHub refuses as too large.** The review can build that diff from the pull request's base and head commits in your checkout. (#3685)
- **Implement's missing-evidence refusal names where to configure a verification command.** The docs now explain how a repository checked only against a live service, such as a SQL database, names that check in its implement extension. (#4007)
- **Branch setup no longer rewrites the pull request description on a resumed implement run.** A stale stopped-run note can stay on the pull request longer. (#2814)
- **Review-and-fix fix iterations no longer record verification flights.** (#3440)
- **`/prflow:spec` no longer checks its own draft against its list of common drafting mistakes, and Step 3.5 now runs the draft checks.** A spec skill extension that names Step 3.5 now applies to the draft checks; one that names Step 3.6's draft checks should name the draft checks instead. (#3993)
- **`/prflow:implement` reads the issue and its acceptance criteria with a file read, not a shell command, at the start of implementation.** (#2939)
- **The release-notes pass can add an entry without reading your whole release-notes page.** It leaves older entries in place, archives nothing, can miss a duplicate note further down the page, and reports a page it cannot read or write. (#4104)
- **Reviews catch more checklists built from a generator's unfinished draft.** (#3038)
- **A posted review verdict no longer points to a progress comment that lacks the report.** The review can now carry the full report itself. (#3999)
- **When `/prflow:implement` rewords AI instructions to fix a failing example, it checks each later rewording against the issue's acceptance criteria before retesting it on that example.** The writing standard PRFlow's commands follow drops two sentences tuned to a single example. (#3117)
- **Copying your repository's files for review no longer needs memory that grows with their sizes.** Review setup can now record how long each step of that copy took and which PRFlow build ran it. (#4023)

## November 30, 2026

- **The weekly retrospective no longer files issues about improving PRFlow itself.** It can propose a change to your own setup that avoids a PRFlow-caused failure instead. (#4077)
- **Clear the old `tooling-gap` issues yourself.** Close your open `tooling-gap` retrospective issues, then run `retro-helper.sh dismiss tooling-gap` from your repository root: use `.prflow/vendor/prflow/scripts/retro-helper.sh`, or, with no vendored copy, the `scripts/retro-helper.sh` inside your installed PRFlow plugin's directory (in Claude Code, under `~/.claude/plugins/cache/`). With neither copy, as in a repository that runs PRFlow only on GitHub Actions, install the plugin locally first.

## November 27, 2026

- **`/prflow:spec` no longer compares draft sections or names the changed sections before offering another audit round.** Each audit round also stops saving a copy of the draft it audited. (#4035)
- **Spec drafts no longer have to list test-case matrices or a conventions record.** (#4062)

## November 26, 2026

- **Issue workpad updates follow `GH_REPO`.** PRFlow reads and writes the issue workpad in the
  repository `GH_REPO` names, not the one your checkout's git remote points to. (#4051)

## November 25, 2026

- **`/prflow:spec` grades the defects a verification-list verifier finds beside its claims, and an auditor's notes.** A verifier hands such a defect back as its own finding, counted apart from the FAILs, and an auditor's note or unlabelled remark is graded like a finding. (#4024)
- **`/prflow:spec` recommends another audit round less often.** Its filing prompt can say that a further round is a fresh read of the whole draft, not a check of the latest change. (#4040)
- **`/prflow:spec`'s verification-list workers can run as a new agent type that has no shell.** The new `verification-list-worker` agent's tools are Read, Grep, Glob and Write, so a list worker running as it cannot run a command. (#4039)
- **`/prflow:spec` recommends running the verification list.** The `Verify list` question lists the run option first, marked `(Recommended)`, with a one-line reason. (#4046)
- **`/prflow:implement` no longer needs a temporary file for the PR body, or a recorded upstream for the branch, to open its pull request.** (#4034)
- **`/prflow:spec` applies audit fixes without asking you to confirm each one.** A finding that needs one of your decisions is still asked as a question. (#4050)

## November 24, 2026

- **The weekly retrospective no longer switches your checkout to `main`.** It runs on the branch that is checked out, locally and in the scheduled workflow. (#4004)
- **The command and retrospective workflow jobs get a read-only Actions token.** The job token in the `command` job of `devflow.yml` and the `retrospective` job of `devflow-retrospective.yml` can no longer dispatch, re-run, cancel or delete workflow runs, the `setup-project-env` action's unread `health_summary` output is removed, and each skill-extension example names its own file. (#4009)

## November 23, 2026

- **A `/prflow:spec` audit round can return FILE for a draft whose only fault is a false statement nothing rests on.** The auditor reports that statement as a note. (#3973)
- **Each auditor of a three-part `/prflow:spec` first round now checks a share of the acceptance criteria.** Before, one of the three checked only descriptive sections. (#3973)
- **`/prflow:spec` can recommend filing instead of another audit round, and its verification list no longer spends places on Implementation Notes code questions.** The filing prompt can show which draft sections changed since the latest audit round that returned a verdict. (#3987)

## November 22, 2026

- **You can review and decline the fixes `/prflow:spec`'s audit calls for.** A declined fix is left unapplied and can be quoted when the issue is presented for filing. (#3926)
- **`/prflow:spec` offers to check its draft claim by claim against your code before you file it.** Each run asks once whether to run the check, which adds time and cost to that run. (#3926)
- **`/prflow:spec` can run a second audit round on its own before it shows you the draft.** When the first round's fixes change the draft, one more round runs with a single auditor; you choose any further round. (#3926)
- **`/prflow:spec` no longer has a non-interactive filing route.** It files only after you approve the draft. (#3926)
- **`/prflow:spec` no longer asks for a screenshot, a mockup or confirmation of visual details.** You can still give a screenshot, a mockup or visual details, and the issue records them. (#3968)
- **`/prflow:spec` corrects a false statement nothing in the draft depends on without asking.** It deletes or narrows the statement; a false statement that a criterion or one of your decisions rests on is put to you in an `Audit fix` question. (#3973)
- **Implement adds a run criterion for an uncovered Desired Behavior outcome and keeps going.** The final criteria check verifies the added criterion like the issue's own, and the workpad quotes the sentence it came from. (#3502)
- **Spec can ask, before investigating, whether a source your request rests on can be made available or how to check it.** (#3963)

## November 21, 2026

- **`/prflow:spec` questions and drafts take names and today's behavior from the investigation, not from the request's wording.** (#3926)
- **`/prflow:spec` no longer files timing or benchmark criteria that can pass without measuring anything.** (#3926)

## November 20, 2026

- **`/prflow:spec` can cover the documents and comments a documentation change makes stale with one acceptance criterion.** An issue about documentation can come back shorter and with fewer audit rounds. (#3918)
- **`/prflow:spec` carries what its investigation established into the draft and corrects audit findings without adding unverified statements.** Limits and warnings the investigation hands back reach the first draft, the choices PRFlow makes itself never rest on an invented fact and are listed before you approve, and a correction after an audit deletes or narrows the text it attacks. (#3900, #3901, #3904, #3890, #3895, #3896, #3902, #3903, #3893, #3892, #3906, #3910, #3911)
- **`/prflow:spec` trims a draft before its first audit round.** A separate pass deletes text the implementer does not need before that round, so the round audits the shorter draft. (#3891)
- **`/prflow:spec` re-checks a draft for common mistakes before its second audit round.** The automatic second round now audits that check's corrections, so a draft that round approves can be filed as audited without another round. (#3921)
- **`/prflow:spec` checks its draft against your spec extension's audit dimensions before the first audit round.** Its question round can also ask, in one question, for everything a dimension needs that the investigation could not establish. (#3926)
- **`/prflow:spec` checks its draft against common mistakes again after a draft-check correction no audit round covered.** (#3926)

## November 19, 2026

- **`/prflow:spec` asks fewer clarifying questions, usually in one round.** It settles smaller choices itself and lists them before filing so you can overrule them, and the only advisory audit finding it applies on its own is the correction of a false statement. (#3880)

## November 18, 2026

- **`/prflow:spec`'s issue template gives one wording for an accepted limit: what the change does not add or repair.** It no longer offers a wording that states how the finished system behaves in the uncovered case. (#3732)
- **`/prflow:docs-verify` now only reports and edits no documentation.** The `--report-only` flag is gone, and a run that passes it is refused; drop the flag for the same report. (#3841)
- **The spec audit leaves routine test setup and test-method choices to implementation.** Spec can require fewer revisions that prescribe fixture mechanics before anything is built. (#3835)
- **`/prflow:spec`'s issue template now tells drafts to leave out unsupported assurances and routine test recipes.** Requirements, evidence limits and any verification method you ask for still belong in the issue; ordinary test design is left to `/prflow:implement`. (#3836)
- **`/prflow:spec` checks its draft against a short list of common drafting mistakes instead of running a long self-audit.** Each spec run that drafts an issue reads a file of about 4 KB in place of a 16 KB procedure, and the fresh-context audit stays the thorough review. (#3831)
- **`/prflow:spec` can leave out of the issue the house rules your implementing run already follows.** Fewer copies of rules from your `CLAUDE.md`, the files it imports and your implement extension reach the criteria and implementation notes, where a copy could drift from its source. (#3844)

## November 17, 2026

- **`/prflow:spec` offers *No change — file nothing* whenever its investigation shows the reported problem can no longer occur, or contradicts the request's premise so that the work may not be wanted.** Picking it files nothing and names the evidence and any open issue left for you to handle. (#3371)
- **Spec writes fewer unrequested documentation criteria** — issues not about documentation can come back shorter, with fewer audit rounds spent on omitted doc updates. (#3820)

## November 15, 2026

- **Documentation discovery uses a simpler report-only procedure.** (#3784)

## November 13, 2026

- **Spec's questions state every limit the investigation found for an option in that option's description.** (#3739)
- **`/prflow:spec` sorts the facts its investigation established into the issue body or the investigation record while drafting.** The investigation record is saved beside the first draft, and a later revision can move to it, or delete, body text the implementer does not need. (#3421)

## November 12, 2026

- **`/prflow:spec` discovery leaves the commits and pull requests a story cites as incident evidence to the risk investigator, which can also write an output file its dispatch names.** (#3335)

## November 11, 2026

- **`/prflow:spec` can mark a test case not replayed instead of giving it an expected result that passes without the fix.** `/prflow:implement` then skips that case's replays. (#3350)
- **`/prflow:spec` questions can say a claim was not checked instead of stating it as fact.** (#3396)
- **`/prflow:spec` revisions reconcile the draft's other statements of the same case.** A filed issue is less likely to say two different things about one case. (#3385)
- **`/prflow:spec` loads its revision rules at every audit round that has a finding to fix, not once per run.** (#3700)

## November 10, 2026

- **The fix-delta review now runs on a fix made in another worktree or repository.** A `/prflow:fix` or `/prflow:review-and-fix` pass outside your session's starting folder no longer ends with `fix-delta review: not verified (wrong working directory)`. (#3428)
- **`/prflow:spec`'s check for common mistakes compares the draft with your answers, the conditions your request states and the investigation's findings.** A draft that drops or contradicts one of them can be caught before the independent audit round. (#3332)

## November 8, 2026

- **`/prflow:implement`'s acceptance-criteria gate copies criterion texts from the workpad instead of retyping them.** If your repository commits a `.prflow/vendor/prflow/` copy, refresh it to this release: an older copy stops the gate Blocked. (#2480)

## November 7, 2026

- **`/prflow:implement` can name its feature branch from a naming rule written in your implement extension.** Teams can use conventions such as an assignee's login and a ticket ID from the issue body. (#3319)
- **Review-and-fix's fixer reads each checklist failure's evidence, so a reviewer's lead that the same defect lives elsewhere reaches it.** A related defect it leaves unfixed can be named in the run's report or on the issue's workpad. (#3451)
- **PRFlow's agent and skill search templates single-quote the search pattern.** Copied text holding a Markdown code span, a `$(…)` or a `$` name is searched as written instead of being run or expanded by the shell. (#3578, #3609)
- **When a fix adds a new value, such as an enum member or a status or reason string, the fix-delta reviewer reports other lists of those values that lack it**, so a stale list can be caught before the next full review. (#3536)
- **Issues no longer carry a Documentation Needed section.** A documentation change an issue requires is now an acceptance criterion naming the file and what it must state, which `/prflow:implement` writes with the rest of the change and checks like any other criterion. (#3610)
- **A workpad entry saved after a failed update is written back under its original heading when a later update replays it**, so an action-required entry stays under Action required. (#3613)
- **`/prflow:implement`'s review step is told not to stop on the review loop's final report.** Stopping there could skip a follow-up review it still owed and leave the run Blocked. (#3619)
- **`/prflow:spec`'s audit-round fixes now follow its rules for revising text the run itself wrote in an earlier round.** (#3348)
- **Checklist failures below Important no longer keep a first review iteration from counting as clean**, so `/prflow:implement` can skip the second review pass and shadow review they used to force. (#2669)
- **Issue-claim audit records keep code spans, `$` and quotes intact.** The pre-implementation audit now writes each workpad note and reflection to a file before posting it, so issue text it quotes reaches the workpad word for word. (#3608)

## November 6, 2026

- **`/prflow:fix` and the review-and-fix loop check a fix's outcomes against the acceptance criteria before committing it, and record what they compared.** A review finding's suggested scope or remedy no longer counts as evidence that a fix meets a criterion, and the loop's applied fix records can show which criterion and case were checked. (#2916)
- **`/prflow:review-and-fix` can re-answer a finding whose fix the fix-delta gate attacks, or withdraw an optional fix, instead of growing that fix.** Fewer gate rounds go to repairing additions nobody required, and fewer such additions ship. (#3084)
- **Review fixes now follow your project's agent instructions at every severity.** (#2887)
- **Fix checks grade a change that blocks supported work with no way to unblock it as high severity, not as a minor fail-closed problem**, so it can be fixed in the same run. Wording that changes behavior or what an agent does is graded by that change. (#2841)
- **`/prflow:implement` can now check facts an issue cites from GitHub issues, pull requests and comments in private repositories.** It reads them through the GitHub CLI instead of an unauthenticated web fetch. (#3346)
- **`/prflow:spec` can audit its own draft while an audit round runs.** (#3383)
- **Review-and-fix stops for your call when every fix for a valid Critical or Important finding would contradict a decision you recorded**, instead of pushing the finding back. (#3450)
- **The error-handling reviewer grades its findings by the shared severity rubric instead of grading every swallowed or over-broad error Critical.** Critical stays for an error that can lose or corrupt kept data, open a security hole or stop the system. (#3527)
- **A review pass that ends normally deletes its temporary copies of your source code from your checkout**, so a lint or build that walks the whole tree, the fix loop's included, no longer scans them; a copy that cannot be deleted is reported. To clear copies an earlier version left, delete the `view-head`, `view-base`, `view-head.tmp` and `view-base.tmp` folders under `.prflow/tmp/review/` by hand. (#3430)

## November 5, 2026

- **`/prflow:implement` can resume a pushed `claude --worktree` branch named for the issue instead of restarting from the base.** (#2453)
- **`/prflow:implement` writes its documentation before the review loop, so the loop's first review reads it.** (#1242)
- **`workpad.py update` no longer accepts `--record-sweep-evidence`, and the retrospective bundle drops its `phase2_sweep_yield` field.** `/prflow:implement` no longer writes that per-run record. (#2019)
- **Spec's audit rounds treat a side-agent note relayed as your message as agent-written advice.** (#3412)
- **`/prflow:review-and-fix` no longer declines an acceptance-criterion checklist failure as a requirement the code need not meet.** It fixes the failure, or records a dispute the criterion or the linked issue's own text supports as the criterion conflict that `/prflow:implement` reads. (#3486)

## November 2, 2026

- **`/prflow:implement`'s cleanup pass catches instruction wording that drifts from its acceptance criterion or from the wording it rewrites.** It can fix that drift before the other checks run, instead of leaving it for review. (#2675)
- **`/prflow:spec` keeps an agreed split's remaining parts on the filed issue, in landing order.** The final outcome lists them in the same order. (#3320)
- **When an issue leaves a policy's failure outcome undecided, `/prflow:implement` no longer invents one.** It defers the affected criterion to a follow-up issue, or stops the run Blocked when nothing would remain, and also checks what else produces the value a stated policy keys on. (#2785, #2854)

## Older Releases

Earlier 2026 entries are in the release notes archive:

- [October 2026](/docs/reference/release-notes-archive-2026-10)
- [September 2026](/docs/reference/release-notes-archive-2026-09)
- [July and August 2026](/docs/reference/release-notes-archive-2026)
