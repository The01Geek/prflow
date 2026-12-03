<!-- prflow:implement-ref phase=2 file=skills/implement/phases/phase-2-implement.md start -->
<!-- prflow:implement-set phase=2 part=1 of=3 -->

## Phase 2: Discover, Plan & Implement

Output: `Phase 2/4: Discover, Plan & Implement...`

Writing standard. Before composing this phase's first `--reflection` bullet, read the shared writing standard and follow it.

Configuration. This phase reads the internal-documentation root from the `.docs.internal` key of `.prflow/config.json`, resolved through `config-get.sh` in §2.1's exploration-map step below. Bind that resolved value to `[[INTERNAL_DOC_LOCATION]]` and use the placeholder wherever this file names the configured internal-docs root.

Update the workpad: `workpad.py update $ISSUE_NUMBER --status Discovering --note "Entered Phase 2"`.

### 2.0 Resume-idempotency gate (runs BEFORE §2.1)

A stalled cloud run that `prflow_implement.stall_backstop` auto-resumes re-enters Phase 1, adopts the branch/PR (§1.4), hydrates the workpad, then walks linearly into this phase. The Phase 2 subagents produce ephemeral, read-only, in-context output and the restored §2.1/§2.2 procedure carries no dispatch-idempotency directive, so without this gate a resumed run re-runs §2.1 discovery and §2.2 planning over work a prior attempt already committed — wasted budget, and divergence risk if the re-plan drifts from shipped work.

Read the durable inputs from the Phase 1 intake reader's printed `phase2_resume` field and the Phase 1 audit reader's printed output — both already resident from Phase 1; read no handoff file here to obtain them. Intake derived the resume object from the exact live workpad snapshot and preserved `resume_kind`, every ordered `## Plan` checkbox row, and the boolean `code_sweeps_complete`. Read those compact fields once; the orchestrator carries them, not raw setup history, audit procedure, or the full workpad body, across this boundary. Before deciding, re-read only the live workpad Status with `workpad.py status $ISSUE_NUMBER` and require the same current issue/workpad identity already validated in Phase 1. This compact check preserves current-state fail-closed behavior without reloading comments, reflections, or setup notes.

The read fails closed. A refused/no-output/non-zero Status read, a missing or mismatched handoff identity, an absent or duplicated `phase2_resume` object, **no audit reader output held**, a non-array/empty `plan_rows`, a non-boolean `code_sweeps_complete`, or a `resume_kind` outside `in-flight` / `terminal-re-trigger` / null routes to the gate-does-not-fire path so §2.1 discovery and §2.2 planning run. Record a `--note` naming the failed compact-state check, so an operator can distinguish unestablished state from a decided no-fire:

```bash
"${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../scripts/workpad.py update $ISSUE_NUMBER --note "Phase 2 §2.0: compact resume state unusable ({which check failed}); gate not fired, running §2.1 discovery and §2.2 planning"
```

The note is best-effort and never changes the decision: on the very path where the workpad is unreadable it may itself fail, and a failed note still leaves the gate un-fired with discovery running.

Load trigger. When `phase2_resume.resume_kind` equals the bare token `in-flight` or `terminal-re-trigger`, read this gate's reference. That value is resident before Phase 2 starts, so decide the load before this phase's entry `workpad.py update --status Discovering` call and issue the read in that call's turn, costing no round trip. A run whose reference loads reads the §2.2.6 reference in that same turn too: a fired gate skips the §2.2.4 plan write yet still runs §2.2.6.

**Procedure:** `<skill-dir>/references/phase-2-0-resume-gate.md`, read by the gated load protocol in phase-2-sweeps-contract.md. It carries the gate's three conjuncts, its skip and onward routing, and the resumed-run criterion re-derivation.

No fire → discovery. A null `resume_kind`, a value outside that pair, or a compact state that never established routes here: follow no reference and run §2.1's discovery choice and §2.2's planning below unchanged. So does a fresh run, and — after the reference's conjunct tests — a run that died mid-§2.1 before §2.2.4's `--replace-plan-file`, a terminal re-trigger whose plan inputs do not match, or a Plan that does not represent the compact decision/correction context.

### 2.0.5 Durability checkpoints (mandatory — bound mid-Phase-2 work loss to ~10 minutes)

Take a durability checkpoint at each Phase 2 sub-step boundary you cross before §2.5 — after §2.1 discovery, after §2.1.5, after §2.2 planning, and after §2.4 — and, because §2.3 routinely runs longer than that window on its own, additionally at each §2.3.x sweep boundary (a §2.3.x checkpoint removes nothing from a later sweep's operand — the §2.3 preamble covers why). The ~10-minute window is a design target that sizes *where* checkpoints go, not a wall-clock assertion; a boundary reached in seconds needs no distinct checkpoint (an empty checkpoint is a no-op, never a requirement). The §2.1/§2.1.5/§2.2 boundaries usually stage nothing, so durable work begins at §2.3.

Every checkpoint — and §2.5's own final commit — goes through the bundled helper. Invoke it as the command's leading token (per the *Cloud helper-invocation form* in `SKILL.md`), naming the files you produced since the previous checkpoint:

```bash
.prflow/vendor/prflow/scripts/phase2-durability-checkpoint.sh "feat: implement issue #$ARGUMENTS — {short description} (checkpoint)" {path} {path...}
```

- Explicit paths only. Name the files you produced since the last checkpoint — including the old path of any rename and each deleted path — and the helper stages exactly those (`git add -- …`), refusing `git add -A`/`git add .`/intent-to-add; when you name only a rename's new path the helper pairs the old path into the commit, and it reports on stderr any tracked deletion you left uncommitted. §2.5 goes through this same helper and is therefore explicitly scoped too — it is the run's *comprehensive-enumeration* point, not a sweep: a path you touch but never name at an earlier checkpoint stays non-durable until you name it there, and a path you never name at any checkpoint including §2.5 is never committed at all (the disclosed residual the Phase 4.3 clean-tree backstop surfaces) — a disclosed limit, not a defect.
- **Proof edits never enter history.** **Never checkpoint while an unreverted §2.1.5 temporary proof edit is in the working tree** — revert proof edits first, or simply never *name* a proof file. The helper refuses (exit 2) any checkpoint, whatever paths it names, while any file or symlink remains under the repository root's `.prflow/tmp/in-place/`; settle every leftover mutation check, then re-run it. The helper rewrites no pushed history (no amend, no rebase, no force-push), so proof content kept out by ordering never has to be removed later.
- The helper owns the §2.5 workflow-edit guard's detect-and-do-not-stage half. On a cloud run whose `DEVFLOW_APP_ID` is empty (the `GITHUB_TOKEN` fallback) it will not stage a repo-own `.github/workflows/` path named in the relative `.github/workflows/…` spelling, so an earlier checkpoint cannot commit a workflow file the fallback credential cannot push. The match is spelling-only (the helper's own disclosed limit): an absolute path, a `../`-reaching form, and the bare directory `.github/workflows` with no trailing slash are not matched. §2.5 owns the guard's other half — the revert-and-route: the coupled-file enumeration and the 2.2.5 scope-adjustment routing stay your responsibility there, and because the helper never reverts the workflow file, an unreverted one still sits in the tree for the Phase 4.3 clean-tree backstop.
- A checkpoint that does not land is not success. The helper treats the push as landed only when `git rev-parse HEAD` equals `git rev-parse @{u}` after pushing, and exits non-zero when they differ — a rejected non-fast-forward is one example that leaves them unequal. Push output such as `Everything up-to-date` is not itself decisive; it is exit 3 only when the comparison still shows that the checkpoint commit did not reach the tracked branch. On a non-zero exit, resolve it (rebase/re-push, or defer a workflow edit) before continuing; a still-local commit is not durable.
- Idempotent. A checkpoint with nothing new makes no commit, so a resumed run adopting the branch sees the prior content exactly once. Exit 0 always means the same thing — the work up to this boundary is on the remote. A no-op boundary earns that 0 only after the helper reconfirms `HEAD` equals `@{u}`; a branch tip that never landed (an earlier push that silently failed) exits 3 instead, so a run cannot be told "durable" by a chain of no-ops sitting on unpushed work.

Workpad boundary delivery. After each boundary's checkpoint push lands, one combined `workpad.py update $ISSUE_NUMBER` delivers every accruable mutation since the previous delivery — a mutation accrues only when no consumer reads its timing; one you cannot so classify is delivered immediately.

Immediate (existing call sites): every `--reflection`/`--reflection-kind`, `--record-*`, `--checkpoint`, terminal `--status` (`Blocked` included), and `--expect-*`-guarded call, plus the verification plan, sweep-selection, §2.2.7 coupled-site-map and §2.4 control-result and version-tally notes. Accruing: per-step `--tick-plan` ticks, the §2.2 `--status Planning`/§2.3 `--status Implementing` flips (folded onto the boundary call after each former site — safe: `scripts/workpad.py` maps `Discovering`/`Planning`/`Implementing` to one Progress phase), and post-hoc evidence notes (sweep results, including a §2.2.6 criteria-recheck note). Derive `--tick-plan` from the commits: re-read `## Plan` and tick steps whose work the just-checkpointed commits contain (the §2.0 re-verification). An empty-no-op boundary delivers nothing and carries accruals forward; §2.5 always delivers. Read the outcome line and act on its remedy — an unresolved tick keeps the retick path.

A record this phase calls one note that would exceed the workpad's 2,048-byte per-note budget continues in the next note, split between items, no item repeated, and an item too long for one note is shortened, keeping its verdict and every route or cause its record requires — `workpad.py` refuses an over-budget note before any PATCH.

Cloud-emission discipline. Invoke the helper as the repo-relative vendored literal leading token — never `bash <path>`, never a `VAR=value` prefix, never a leading `cd` (see `SKILL.md`'s *Cloud command-shape discipline*). Substitute `$ARGUMENTS`/the paths as literals when you emit the command.

### 2.1 Discovery

Dispatch barrier. Every subagent dispatch described here is bound by the dispatch-collection requirement in the engine-ground-truth block injected into this run's prompt — read it there (if your prompt carries no such block, collect every dispatch before the turn ends anyway); it is deliberately not restated here.

Read `ISSUE_BODY_PATH` and `RESOLVED_AC_PATH` from the validated intake handoff with the **Read tool** once at this entry: one Read call per file, both in the same turn. These are the exact requirement artifacts the intake and audit workers consumed; load them instead of the setup workpad snapshot or its historical notes. A missing, unreadable, empty, or path-mismatched artifact is unestablished requirements and routes to Blocked, never an inferred empty issue.

The issue body is a starting point, not the source of truth. Treat its problem framing, any stated root cause, and its Technical Context as a strong lead to *verify* — never fact to implement on faith. Discovery — your reads, and the explorer when dispatched — and the architect in Path B confirm the issue's claims against the actual code; where a descriptive claim (current behavior, the stated root cause) diverges from the code, the code wins — but the code wins over a descriptive claim only when the code being read is verified fresh (see the Fresh-tree verification rules below). Subject to that freshness qualifier: surface the divergence in the workpad and plan from what the code shows, rather than implementing a claim the code contradicts.

Fresh-tree verification rules. When an adopted branch was freshness-checked in Phase 1.4, its verification reads obey these two rules:

- Read-target rule. When the adopted branch is behind `origin/$BASE` (`$BASE` is the base from the branch-setup record's `base:` line) — unconditionally when Phase 1.4 marked freshness unverified, and equally when no freshness record is present — a code-wins read that adjudicates a shipped-work claim targets `origin/$BASE` state, never the unfetched fork point. The working branch is reconciled at the Phase 1.4 update-branch checkpoint; this read-target rule remains in force whenever that checkpoint is neither `UPDATED` nor `UP_TO_DATE`.
- Cross-pass coherence rule. Before any "shipped/landed in PR #N" claim is REFUTED from tree reads, resolve PR #N's merge state and `merge_commit_sha` (the SHA is the response's `.mergeCommit.oid`) with a read-only `gh pr view N --json state,mergeCommit`; when the PR is MERGED and `git merge-base --is-ancestor <merge_commit_sha> HEAD` reports the merge commit is not an ancestor of the current checkout, the verdict is "checkout stale — refresh and re-verify", never "code wins". Every indeterminate outcome (a shallow history where the ancestor check errors, a failed `gh pr view`) takes the same stale-suspect verdict — a refutation requires a positively-fresh tree.

Know the one specification channel. The issue's *narrative* — Problem Statement, Current Behavior, User Impact, Technical Context, and the Implementation Notes prose (including its `Documentation Needed` bullet) — is a non-authoritative starting point to verify, not a mandate. Desired Behavior is authoritative intent; Acceptance Criteria are its exhaustive, merge-gated projection. When an independently verifiable Desired Behavior obligation is not represented in that projection, Phase 1.6 adds a criterion for it. Once Phase 1 passes, implement and review use the resolved Acceptance Criteria, those rows included, as the sole formal specification; they do not copy Desired Behavior into the workpad, infer a new criterion, or create a second checklist source. A criterion whose words state a case the finished change still does not handle or prevent is met by the shipped behavior: add no sentence whose only content describes that uncovered case to the instructions of an agent or skill you edit. A criterion requiring edited text to keep a behavior is not one, and the text keeping it stays. The "code wins" rule above applies to descriptive claims only — it never overrides the prescriptive intent or its criteria. "Non-authoritative" means the narrative cannot be used to narrow or suppress required work — *not* "ignore it": verify each narrative claim, but never let a wrong or contradictory narrative talk you out of work the authoritative intent and shipped diff warrant. The one exception is the issue's statement of whether a motivating case is replayed and what a replayed case's scenario must keep, which §2.4 follows.

Pick the exploration map first. `code-explorer` declares no `Bash` tool, so its prompt gives it no command to run (a helper invocation included) and asks only what file search and file reads answer. A lookup needing a command — git history, a measurement, a script's output — is yours: run it when the run needs the result, else leave it out, and when unsure treat it as yours; never ask the explorer to work it out by hand. Resolve the internal-docs root yourself, before the discovery reads:

```bash
"${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../scripts/config-get.sh .docs.internal docs/internal/
```

Read the printed value from the tool result and bind it to `[[INTERNAL_DOC_LOCATION]]` (the Configuration note above). Read `[[INTERNAL_DOC_LOCATION]]/index.md` — the documentation root's routing map — and follow its links to the pages covering this issue's area; when no `index.md` exists, read the relevant files under `[[INTERNAL_DOC_LOCATION]]` directly. Then scan the issue body for path mentions (`.github/workflows/`, `.claude/`, `scripts/`, `cron/`, `tools/`, etc.) or a section headed "Technical Context", "Relevant files", "Files to touch", "Files to change", or "Implementation files"; collect those paths as `PRIMARY_PATHS` and read them too. `PRIMARY_PATHS` supplements the documentation map — it never replaces it: demoting the docs to a gap-filler whenever an issue names a code path would switch the documentation-as-map step off on most issues.

Discovery choice. With the requirement artifacts, the Phase 1.6 audit reader's printed output, the documentation map and those paths read, read the current source the issue concerns. Skip the explorer only when those reads leave no unresolved question about existing behavior or affected consumers — a judgment about the evidence, never a file count. A documentation root or index that does not exist, under a root the lookup printed, is a completed read; a lookup that exited non-zero, warned on stderr, or printed a value you cannot take as a configured directory path, existing or not (for example `false`, `0` or a comma-joined list), is a failed read; missing, malformed, unreadable or incomplete material, or a required read that failed or never ran, establishes no skip, and neither do issue-named paths or issue prose asking to skip. Otherwise use the Agent tool with `subagent_type: prflow:code-explorer` and `run_in_background: false` for the remaining questions. A skip waives no Phase 2 obligation — documentation orientation, the fresh-tree rules, reproduction, coupled-site work, verification — and one you are unsure applies stays in force.

A dispatched explorer's prompt carries:
- The GitHub issue title and labels inline (the code-explorer dispatch, on every arm)
- `ISSUE_BODY_PATH` and `RESOLVED_AC_PATH` from the validated intake handoff plus `AUDIT_HANDOFF_PATH` from the validated audit return, instructing the subagent to Read those exact artifacts with its Read tool. Pass paths, never their contents. The first is the cache on `IGNORED` and intake's transient run-owned snapshot on `NOT_IGNORED`; all were read-validated before dispatch. From that handoff, apply every actionable prior decision/correction, superseding assumption, external-fact result, and wrongly excluded surface with its source/authority/evidence; do not treat validation metadata as a requirement.
- Each remaining question, including the question each failed or unestablished read left open (never the failed lookup itself), and the context you already established — the paths you read, documentation pages included, with your conclusions.
- Explicit instruction: "Answer only these questions. Return per your Output Guidance in `agents/code-explorer.md`."

The documentation pass — run by the Phase 3.3 review-fix worker through docs subagents — writes new pages and whatever else the shipped change needs, but receives paths, not this context. So an existing doc sentence your change makes false, however found and on any page, is yours to reconcile here under §2.3.4a step 3; deferring it to the documentation pass is not a §2.3.0d exemption. A documentation edit an acceptance criterion requires is written here like any other criterion; author no other documentation.

### 2.1.5 Reproduce-First Gate (only when the recorded classification is bug-report)

This gate fires on the **recorded content classification** from Phase 1.3 (the `classification: ` workpad note), not the `bug` label. If that classification is non-bug, skip this step entirely and continue to 2.2.

If the recorded classification is bug-report, you must capture a *reproduction signal* before planning a fix. A reproduction signal is any one of:

- a new failing test in the diff that exercises the bug,
- a quoted error log / stack trace from a real run, or
- a recorded shell command (with output) that demonstrates the failure.

Write the evidence with the **Write tool** to `<run-scratch>/repro-${ISSUE_NUMBER}.md` (ensure the `<run-scratch>` directory exists first — this is a prose directive with no fence to hold a `mkdir`), then: `workpad.py update $ISSUE_NUMBER --status Reproducing --set-reproduction-file <run-scratch>/repro-${ISSUE_NUMBER}.md --tick-progress "Reproduction captured"`. (The helper inserts `## Reproduction` after `## Acceptance Criteria` if it doesn't yet exist.)

Temporary proof edits are allowed when they raise confidence in the reproduction (e.g. inserting a `console.log`, hardcoding a request payload, tweaking a build input). Every temporary proof edit MUST be reverted before the next durability checkpoint (§2.0.5) — at the latest, before the implementation commit in 2.5. A proof edit still present when an earlier checkpoint names its file enters pushed history that nothing later rewrites. The fact that you made a proof edit must also be recorded in the workpad's `Reproduction` section.

Phase 2.2 cannot start until the workpad's `Reproduction` section is populated. If you cannot reproduce the bug: `workpad.py update $ISSUE_NUMBER --status Blocked --reflection-kind blocked --reflection "Cannot reproduce: {obstacle}"`, then emit the 👎 outcome reaction (see *Outcome reaction* in the Workpad Reference) and stop the run — do not invent a fix.

### 2.2 Route & Plan

Accrue `--status Planning` for the next boundary delivery (§2.0.5), not its own call.

Using the §2.1 discovery evidence — your reads, plus the explorer's return when dispatched — (and the reproduction signal, for bugs), decide whether the change needs a structural design decision — an interface, a data shape, which component owns a behavior; not a local coding choice — that is still open: the issue does not prescribe it, or that evidence or a Phase 1.6 audit correction contradicts what the issue prescribes. Take Path B when one is open, or when you cannot establish whether one is, including when a dispatched explorer returned nothing usable. A deliberate skip is no such signal, and a usable return with no added finding is judged with the context you established. A dispatched question an otherwise usable return reports incomplete or leaves unaddressed stays open: settle it with your own reads before planning; one you cannot settle leaves unknown any structural design decision it bears on. A return answering none of its questions returned nothing usable. Every other change takes Path A, however many files or modules it touches. Record the route on the plan write below.

#### Path A: No open design decision

Output: `Skipping architect — no open design decision. Implementing directly.`

Plan the implementation inline using the §2.1 discovery evidence. Each step names the files to create/modify and the change, plus any decision the issue leaves to you — a helper or seam choice, a consumer exception, a verification route; cite the resolved issue for settled requirements rather than restating them.

#### Path B: Open design decision

Use the Agent tool with `subagent_type: prflow:code-architect` and `run_in_background: false` to design the implementation.

Pass it:
- The GitHub issue title and labels inline (the code-architect dispatch, on every arm)
- `ISSUE_BODY_PATH` and `RESOLVED_AC_PATH` from intake plus `AUDIT_HANDOFF_PATH` from the audit worker, instructing the subagent to Read all three; never paste their contents. Apply the audit handoff's actionable decisions/corrections and audit-result arrays to the blueprint with their source/authority/evidence.
- The §2.1 discovery evidence as inline context, attributed to its source: your own conclusions prefixed with "The orchestrator read the current codebase and established:", and a dispatched explorer's distilled findings with "The code-explorer analyzed the current codebase and produced the following findings:"
- Each discovery question still open, naming any a dispatched explorer returned nothing usable for

The architect returns a focused blueprint (files to create/modify, component designs, data flows, build sequence). Hold this blueprint in your context — do NOT commit it (it is a temporary working artifact).

Re-derive a subagent's numbers before you rely on them. This applies to explorer analysis and architect blueprint alike, on Path A and Path B.

- Scope. Independently re-derive any quantitative claim a Phase-2 subagent produced before that claim feeds a plan step, a gate, or a budget decision. A volunteered number that feeds no decision is treated as unverified, and the absence of an `(unverified estimate)` marker waives nothing for a decision-feeding claim.
- Absence. A subagent's claim of absence — no match, no duplicate, nothing found — is unestablished the same way: re-run its cited command yourself before relying on it, since a fabricated or narrowed-search absence lets a missed coupled site through.
- Channel. Re-derive through a preflight-guaranteed channel — `python3` (granted in the cloud implement profile; invoked helper-by-path on the local tier) — never an ad-hoc non-preflight PATH tool such as `wc`/`tr`/`cut`/`head`, whose host divergence is the measurement bug this obligation guards against.
- Channel exception. Where the number's downstream consumer defines its own standalone-invocable counter, that counter is the channel and takes precedence over the ad-hoc never-list. But a counter embedded inside a larger artifact (a test-suite-internal function) is not mirrored inline — the claim resolves to unverified instead.
- Unresolvable claims. A claim whose re-derivation channel is unavailable, or whose producer stated no operands and counting rule to re-derive against, resolves to unverified, never to confirmed.
- Unverified does not block. An unverified decision-feeding claim feeds the decision only with its `(unverified estimate)` marker propagated into the plan step and workpad entry that consumed it.
- Record the status. When a Phase-2 subagent quantitative claim reaches the workpad Plan, record its re-derived-or-unverified status in the workpad entry itself, so the marker survives a stall-backstop resume.

#### 2.2.4 Reuse & Altitude gate (mandatory, before the plan is written)

Two of the cleanup lenses that §2.3's cleanup pass would otherwise flag — reuse and altitude — are *design* decisions. Apply both to the plan (from either path) before you write it to the workpad:

1. Reuse. For every piece of new code the plan proposes (a helper, a parser, a validator, a state shape, an API client), grep the shared/utility modules and the files adjacent to the change for something that already does the job. If it exists, the plan reuses the existing helper by `file:line` rather than re-implementing it; new code is justified only when no existing implementation fits.

   Key the search on the job, not on the syntax you intend to write. Build the query from what the code will *do* — the endpoint it calls, the API or operation name, the shape of the data it handles, the domain noun it works on (an illustrative floor, not a closed list) — never from the tokens, flags, or idiom of the implementation you have already decided to write. A query keyed on your intended shape can only *confirm* that decision: an existing helper doing the same job in a different idiom matches none of your syntax and stays invisible, so the search returns a clean zero that means nothing.

   Disconfirmation check (a precondition on running the search). Before you run the query, test it against one question: *would this match an implementation of the same job written in a different idiom?* When it would not, the query is keyed on your syntax rather than the job — re-key it on the job and re-run. This adds no search in the ordinary case; a re-keyed re-run is required only on the units where this check fails.

   Record a zero match bounded to what you searched. A reuse search that returns nothing is recorded as bounded to the predicates you actually searched — "no candidate matched `<predicates searched>`" — never as a bare claim of absence, which would state as verified a finding the search cannot support. Carry those predicates in the same plan step that consumes the reuse result (the step naming what to reuse or build).
2. Altitude. Check that each planned change sits at the right depth, not as a fragile bandaid — a pile of special cases layered on shared infrastructure is the signal that the fix isn't deep enough, so prefer generalizing the underlying mechanism over stacking special cases. Wherever the plan reaches for a special-case patch, ask whether the shared mechanism should change instead and re-aim the plan there.

Fold the result into the plan before the plan write below — this is a planning gate, not a code edit: name the helpers to reuse (with `file:line`) in the relevant plan steps, and pick the altitude before writing the steps.

After planning (either path), write the plan steps as `- [ ]` checkboxes with the **Write tool** to `<run-scratch>/plan-${ISSUE_NUMBER}.md` (ensure the `<run-scratch>` directory exists first — a prose directive with no fence to hold a `mkdir`), then `workpad.py update $ISSUE_NUMBER --replace-plan-file <run-scratch>/plan-${ISSUE_NUMBER}.md --record-plan-inputs --note "Route: Path <A|B> — <reason>; explorer <skipped|dispatched>; unsettled: <questions|none>"`, `<reason>` naming each open structural decision, `none open` on Path A, or what could not be established, `unsettled` listing each failed or unestablished read and each dispatched question left unsettled, comma-separated with no semicolon, or `none`, written with no backtick, `$`, double quote or backslash. `--record-plan-inputs` binds the Plan to the live issue body for a later terminal re-trigger's §2.0 check.

On the intake `NOT_IGNORED` arm, after every planned Phase 2 consumer has completed its Read, remove only the validated transient `acs-$ISSUE_NUMBER.md` and `issue-claim-audit-handoff-$ISSUE_NUMBER.json` paths. Retain the validated `ISSUE_BODY_PATH` through the Phase 3.3 documentation pass and Phase 4's PR-description handoff so neither needs an inline body; remove it in the successful-terminal cleanup. The `IGNORED` arm keeps its cached/run artifacts for that same cleanup. Never remove a path not named and validated by the intake/audit handoffs.

#### 2.2.5 Scope-Adjustment Rule (multi-PR issues)

If discovery and planning revealed that the issue's deliverables span more than fits in a single PR (e.g., a phased cleanup, a multi-stage migration, or any issue whose acceptance criteria explicitly enumerate work for several future PRs), you must narrow the workpad's `## Acceptance Criteria` to only the items this PR will deliver before continuing to 2.3. Otherwise the Phase 3.4 gate will reject your run for criteria that are out-of-scope by design, and the run will stop without ever reaching Phase 4.

Capability-blocked ACs are a sanctioned trigger too. Beyond phased/oversized work, this rule also fires when the run-facts block reads `tier: cloud` and `DEVFLOW_APP_ID: absent` — the built-in `GITHUB_TOKEN` fallback, whose credential cannot push workflows (a `DEVFLOW_APP_ID: present` carries a workflow-capable App token and does NOT trigger this; a `local` tier and an **`unestablished`** `DEVFLOW_APP_ID` do not either) — for any acceptance criterion that requires editing the repo's own `.github/workflows/` (or a file coupled to that edit, such as a coupled test-suite pin asserting workflow content), which that `GITHUB_TOKEN` fallback cannot push. Two sources feed this trigger, and you must check both here — Phase 1.6's execution-capability pass (Pass 5) flags the ACs whose workflow-residence is visible in their own text, but that flag is *provisional*: now that planning has produced a concrete diff, re-evaluate it against what the plan will actually touch and also catch any AC whose workflow-residence surfaced only during planning (its text never named `.github/workflows/`, but the plan reveals it must edit one). Route every capability-blocked AC — flagged-by-Pass-5 or discovered here — through the steps below before Phase 2.3 writes any code (never after a rejected push): narrow to the pushable subset, and record the `GITHUB_TOKEN`-fallback workflows-scope boundary (run-facts `DEVFLOW_APP_ID: absent` — no workflow-capable App token) as the deferral reason in the `--note` so Phase 4.0's follow-up can state that landing the deferred work needs a workflows-capable (human/PAT, or App-configured cloud) push. And if Phase 2.3 code-writing *itself* later reveals a required `.github/workflows/` edit that neither Pass 5 nor this plan-time re-check caught (planning was incomplete), re-apply this scope-adjustment then, before committing — a workflow-file edit must never be committed and pushed by the bot on a run whose run-facts block reads `tier: cloud` and `DEVFLOW_APP_ID: absent` (the `GITHUB_TOKEN` fallback).

Empty pushable subset ⇒ take the Blocked path here, do not narrow-and-proceed. When narrowing would leave the pushable subset empty — *every* remaining in-scope AC is capability-blocked, whether that was already known at Phase 1.6 Pass 5 or is only discovered here (at 2.2.5 against the concrete diff) or during the 2.3 re-route — do not narrow to nothing and continue into implementation/PR creation. There is no shippable work, so take the Phase 1 Blocked path executably at this point. A §2.3.0c deferral that would leave no criterion takes this stop, its whole `--reflection` text replaced by one naming the policy's operand, the open outcome, why it has no source, and what would give it one before a re-dispatch. `workpad.py update $ISSUE_NUMBER --status Blocked --reflection-kind blocked --reflection "Issue-claim audit (execution-capability): every in-scope acceptance criterion requires editing .github/workflows/, which this cloud run's GITHUB_TOKEN fallback (no workflow-capable App token; run-facts DEVFLOW_APP_ID: absent) cannot push — must be implemented by a workflows-capable run (a human/PAT, or a cloud run with the PRFlow App configured). Re-dispatch there; no PR opened"`, emit the 👎 outcome reaction (see *Outcome reaction* in the Workpad Reference), and stop the run.

Steps when scoping down:

1. Write the narrowed AC list (only in-scope checkboxes, verbatim) with the **Write tool** to `<run-scratch>/narrowed-acs-${ISSUE_NUMBER}.md` (ensure the `<run-scratch>` directory exists first — a prose directive with no fence to hold a `mkdir`).
2. Apply the change atomically:
   ```bash
   "${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../scripts/workpad.py update $ISSUE_NUMBER \
       --replace-acs-file <run-scratch>/narrowed-acs-${ISSUE_NUMBER}.md \
       --scope-decision-deferred <PR> "{the deferred criterion's text, verbatim}" \
       --note "Scope decision: {which subset this PR delivers}. Deferred (verbatim): {list}. Will be tracked in follow-up issue(s) filed in Phase 4.0."
   ```

Pass one `--scope-decision-deferred` per deferred criterion, in the same call as `--replace-acs-file`, so the narrowing and its machine-readable record land together; the review engine reads that record, never the free-text `--note`. `<PR>` is this run's draft PR number once §3.1 has run (a Phase 3.4 return here) — the `number` of its `pr-open` record, or the workpad `**PR:**` line when that record is no longer in context — and `pending` before §3.1, which binds only the records already written when it runs.

This is not "inventing" criteria (forbidden by the one specification channel above; Phase 1.6's added rows are the one sanctioned addition) — the deferred items are preserved verbatim in the workpad notes (`--note`), which stays the human-readable record, and carried forward by Phase 4.0.

If you are unsure whether to scope down, prefer a single fully-in-scope PR. Only re-scope when the issue body itself describes phased work, the diff would otherwise exceed reasonable PR size, Phase 1.6 Pass 5 flagged a capability-blocked AC on a cloud-tier run (the credential-boundary trigger above), or §2.3.0c's operand trace defers a criterion.

#### 2.2.6 AC-Plan reconciliation (rewrite surface details or criterion defects, never relax intent)

Predicate. Fires on either trigger:

- Identifier drift: the plan you settled on — or a later refactor in §2.3's cleanup pass or /prflow:review-and-fix (3.3) — names different identifiers (job, file path, function, command) for the *same underlying behavior* than an acceptance criterion does, leaving the literal AC text stale and Phase 3.4 rejecting a strictly-correct refactor. You may rewrite the affected AC in the workpad only if the rewritten text verifies the same observable outcome with the new identifiers; never relax what's verified.
- Cannot all be met: two criteria cannot both hold, one criterion read by itself leaves out a qualifier or exclusion another criterion or Desired Behavior states (a behavior Desired Behavior keeps unchanged included) for an input the criterion's trigger reaches, or one criterion guarantees an output or fact that no change Desired Behavior asks for makes true. Check the criteria for these defects when you write the plan (on a §2.0-fired resume, which skips that write, at this step), before any Phase 2.3 edit. Check again after a Phase 2.3 sweep whose edits add, remove or change an arm — a condition a rule routes to an outcome, fail and cannot-establish arms included — that the recorded plan does not state: once per sweep, covering all its unplanned arm changes, read each criterion's full text through `workpad.py acs $ISSUE_NUMBER`, qualifiers included, against the changed behavior. A criterion Desired Behavior supports that a sweep edit makes false is a code defect: fix or revert that edit. Either check writes a `--note` only for a defect it found, a decision it changed, or a check that could not run — a criteria read that exits non-zero, or returns none when the issue has criteria, is noted as failed, never as clean; a clean check writes none. A plan-time note is its own `--note` (on a §2.0-fired resume, part of the gate's resume note); a sweep recheck's goes in that sweep's §2.0.5 boundary delivery, naming each arm change and each criterion it makes false. Implementing an arm the plan states triggers no recheck; an arm you cannot match to the plan counts as unplanned. A criterion the Phase 1.6 issue-claim audit routed as prescribing a refuted claim keeps that route.

A run whose checks find neither trigger reads nothing here unless its §2.0 reference loaded.

**Procedure:** `<skill-dir>/references/phase-2-2-6-ac-plan-reconciliation.md`, read by the gated load protocol in phase-2-sweeps-contract.md — issued in the same assistant turn as §2.2.4's plan write, or with the §2.0 reference on a run whose §2.0 reference loads; a criterion defect a Phase 2.3 recheck finds reads it then, unless this run already did, and is resolved through it.

If the rewrite would relax the AC (drop a guarantee, weaken a check, remove a verification surface), STOP — apply 2.2.5 (defer the AC to a follow-up issue) or revert the structural change instead. A guarantee no change Desired Behavior asks for can deliver is not one a rewrite must keep; a criterion defect whose only resolution drops a guarantee Desired Behavior states defers each criterion in the conflicting set through 2.2.5.

#### 2.2.7 Pre-flight coupled-site map (before any Phase 2.3 edit)

When the plan touches a value, contract, or literal that lives in more than one place — the class the §2.3 "Sweep selection" preamble defines by *what the change replicates across sites, not whether it is code* — list those other places before you start editing, not after. The §2.3 relocation and contract-completeness sweeps make this same check *after* the edits are written.

Enumerate the sites with searches you actually run, in the granted forms and preference order the §2.3 preamble already lists, and before the first edit record the map as **one workpad `--note`** when it fits the per-note byte budget (§2.0.5): each search run, named by search type (the kind of match and file set, never the program that ran it), pattern and scope with its hit count; the site count; each search gap; and each site (path) no Plan row already names. Do not attest a search you did not run.

A search that errors, is refused, or otherwise cannot be confirmed to have run is a gap, not evidence of no other places: record it as a gap naming the search the same way, and build the map only from searches that observably ran — a refused search never counts as "there were no other places." Apply the §2.3 preamble's "confirm the search actually ran" rule here to tell an honest zero-match from a search that never ran.

If your project publishes a coupled-site registry — a checked-in list of which sites must change together — consult it as well; a project that publishes none is simply unconstrained by it.

<!-- prflow:implement-ref phase=2 file=skills/implement/phases/phase-2-implement.md end -->
