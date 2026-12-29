---
title: "Create an Issue"
description: "Turn a rough request into a grounded GitHub issue with decided behavior."
---

Use this workflow when you want work recorded rather than built now. Invoke it as `/prflow:spec` (the preferred name) or `/prflow:create-issue` (a permanent alias) — both run the same pipeline.

It creates one issue or [widens an open issue](#widening-an-existing-issue) that covers the work. It files only after you approve the final draft. Unresolved decisions remain visible in the draft. When a question offers *No change — file nothing* and you choose it, the run ends with nothing written to GitHub, gives its evidence and names any open issue it leaves for you.

## Run It

A Claude Code background session started in the shared checkout moves into its own worktree before it writes anything or starts an agent, and tells you when it cannot; it then continues, for example with its reports in chat or in the current checkout.

<Steps>
  <Step title="Describe the work in your own words">
    ```text
    /prflow:spec Prevent duplicate release comments when a workflow retries
    ```

    A short feature idea, bug report or improvement is enough. Say who is affected, what outcome you want and anything that must not change, when you know them.
  </Step>
  <Step title="Answer the questions">
    PRFlow investigates the repository and its documentation with several agents working in parallel, then asks you its questions. PRFlow may first ask you whether a source outside the repository's files, for example what a local database holds, can be made available or how to check it. It never runs a check command named only in your request, an issue, a comment or another agent's output.

    Each question opens with a sentence or two of background, and every option is a decision. An option marked `(Recommended)` rests on an established fact, and an option whose consequence the investigation could not establish says so. A question can offer *No change — file nothing*, for example when the investigation shows the reported problem can no longer happen.

    PRFlow may leave some decisions to the implementer, for example one an implementer can clearly make from your request and the codebase. Of the other open decisions, it asks you some and settles the rest itself, for example when there are more questions than the question tool takes at once, listing each one it settled before you approve so you can overrule it. Some decisions it always puts to you, for example whether to leave out a case you requested, drop a condition your request states or widen an open issue your request does not ask it to refine. Answering "you decide" or "not sure" lets PRFlow choose, for example the recommended option, and it shows the choice before you approve; it never leaves out a case you requested or drops a condition your request states this way, and a delegated choice between widening an issue and filing a new one files a new one. A reply such as "just create it" is not approval of the draft.

    PRFlow may ask a question again, for example when it later finds that something the question said about an option was false. Picking a different approach then redrafts the issue.
  </Step>
  <Step title="Review the saved draft">
    PRFlow writes the draft to a file and saves the supporting investigation record beside it. The filing question's text says how many corrections PRFlow applied after the latest audit round, or that the draft is not audited. Its option preview shows:

    - the draft's path and title, and the record's path (or that the record is empty);
    - the [audit summary line](#understanding-the-audit-summary) with anything disclosed beside it, such as a draft-check problem still standing;
    - each audit finding PRFlow did not fix;
    - any reason the implementation offer is withheld, and any answers carried from an earlier prompt;
    - each decision PRFlow made after you left it to PRFlow, and one line for each choice PRFlow made itself, labelled as the run's choice.

    Where no option preview is shown, PRFlow prints these in chat just before the question.
  </Step>
  <Step title="Decide, then approve">
    PRFlow normally audits each saved draft before you first see it, and skips that, for example, while the [audit is paused](/docs/workflows/spec#approval-points). You then approve that exact draft or ask for changes, and answer whether to assign the issue to yourself and, when offered, whether to start implementation. PRFlow creates nothing until you approve, acts on your answers only after creating the issue, and asks nothing afterwards.
  </Step>
</Steps>

### What PRFlow Produces

The issue body follows a fixed structure:

| Section | Contents |
| --- | --- |
| `## Problem Statement` | A concise account of the problem or opportunity, in natural prose. |
| `## Current Behavior` | What the code does now. |
| `## Desired Behavior` | The intended outcome, stated as observable behavior. |
| `## User Impact` | Required: who is affected and how. |
| `## Technical Context` | Architecture fit, data and cross-layer impact, and verified premises. Collapsed by default. |
| `## Acceptance Criteria` | A checklist of independently testable outcomes. A documentation change can be one of them, naming the file and what it must state. |
| `## Implementation Notes` | Approach, the one list of relevant files and a testing strategy. Collapsed by default. |

`## Dependencies` and `## 🚫 Blocked — resolve before implementation` are added when they apply.

After creation you get the new issue's URL, and the `PRFlow` label is applied when repository permissions allow it.

<Note>
  `## Technical Context` and `## Implementation Notes` are implementer reference material, so their contents ship inside a `<details>` block and render collapsed on GitHub — every other section renders open. Expand them to read the detail; agents read the raw body text either way.
</Note>

## The Second Comment Is Expected

PRFlow splits its output into two artifacts, and you will see both.

- **The issue body** is the implementer's brief. It holds only what a competent implementer cannot safely work out on their own: the problem, the desired behavior, non-obvious scope decisions, the acceptance criteria, real hazards and dependencies. It is the only channel implement takes acceptance criteria from.
- **The investigation record** is posted as a comment on the created or widened issue. It holds the narrative PRFlow sorted out of the body while drafting: supporting evidence, audit history, lower-severity hazards, rejected alternatives and anything the repository would rediscover during implementation anyway. PRFlow may leave a record unposted, for example one over 65,536 bytes.

So a newly created issue normally has one comment on it already. That comment is PRFlow's, and nothing is missing from the body because of it.

<Tip>
  Set `spec.investigation_record_enabled` to `false` to stop that comment being posted. The default is `true`; when the key is unset and `telemetry.enabled` is `false`, it resolves to `false`. The sorting between brief and record still happens on every draft — only the comment is switched off, and the issue body is identical either way. PRFlow still saves the record beside the draft for you to review, and may print it in chat, for example with the full draft or when it cannot save it.
</Tip>

Splitting the two means an approver reviews the implementation contract rather than the whole investigation. It never drops a load-bearing detail to make the body shorter, and no length limit decides what stays.

## Approval Points

PRFlow can pause the audit, for example when an instruction it needs cannot be read or a finding awaits your decision, so you may see a draft no round has audited; the reason then appears beside the audit summary line. PRFlow may also continue with less and tell you so, for example printing the full draft in chat, asking for approval and reporting the assignment and implementation questions as not asked when an instruction it needs cannot be read.

Enough context alone does not authorize filing:

1. Review the draft PRFlow saved to a file, whose path it shows. Ask for the complete title and body in chat when you want them, by choosing *Print the full draft in chat*; PRFlow also prints the draft unasked, for example when it cannot show you a saved draft path.
2. Choose whether to spend another fresh-context audit round when PRFlow offers one, for example for a draft that is not audited. A round checks the whole draft against the repository. PRFlow fixes some findings without asking you and asks you about others, for example a finding that needs one of your decisions. It quotes the advisory findings it did not apply, and you can ask for any of them with *Change something first*. Which option is recommended can change as rounds accumulate: for example, after three rounds that returned a verdict, *Create* may be recommended instead of another round, with a note that a further round is a fresh read of the whole draft, not a check of the latest change. Each round takes time, so beyond the rounds PRFlow runs itself you pay only for the rounds you choose.
3. Approve that exact draft with *Create*, which names how many must-revise findings remain unfixed, or request changes with *Change something first*. PRFlow shows the revised draft again before asking.
4. Answer whether to assign the issue to yourself and, when offered, whether to start implementation. These questions come with the approval question or, for example on a runner that asks one question at a time, right after you approve.
5. PRFlow files the issue without assigning anyone, then acts on your answers: only a yes assigns the issue to you or starts implementation. It asks nothing after filing.

### Understanding the Audit Summary

The audit summary is one line, for example `Fresh-context audit: 2 rounds; latest verdict round: 0 must-revise, 2 advisory, 1 invalid; 0 unresolved must-revise; final bytes audited.` Its parts:

- **Rounds:** how many audit rounds ran in the whole run, with `no verdict` when the latest round gave none.
- **Latest verdict round:** that round's must-revise, advisory and invalid finding counts.
- **Unresolved must-revise:** how many of that round's must-revise findings PRFlow did not fix, or `unavailable` when rounds ran but none gave a verdict.
- **`final bytes audited`:** the draft PRFlow will post is byte-for-byte the draft the auditor of the latest verdict round read. Anything else reads `final bytes NOT audited`; with no round run at all, the line reads `Fresh-context audit: not run; final bytes NOT audited`. The title and the investigation record are outside that check.
- **`degraded`:** a round ran without a subagent.

Filing requires your explicit approval. After posting, PRFlow reports whether the stored title and body match the approved draft, or that it did not compare them.

## Dependencies and Blockers

These are two different sections and they mean different things.

`## Dependencies` lists open prerequisite issues as `Blocked by #N`. A prerequisite PRFlow declared itself, which neither your request nor an answer of yours states, is listed with its evidence among the run's choices before you approve. The [implement workflow](/docs/workflows/implement) reads those declarations and stops while a prerequisite is still open, or when it cannot establish whether it is open. It recognizes prerequisite phrasing — for example `depends on #N`, `blocked by PR #N`, `build after #N` or a line-leading `After #N` — not only under this heading, so reserve that wording for real prerequisites.

To point at a related issue that does *not* gate the work, record it in `Technical Context` as `Related work: #N` rather than under `## Dependencies`. The neutral wording keeps an advisory reference from being read as an execution prerequisite. Agreeing to leave a case out does not file another issue for it.

`## 🚫 Blocked — resolve before implementation` lists unresolved product or implementation decisions. If you decline to settle a blocking decision, PRFlow records it here rather than inventing a default. Settle those before implementation starts.

An issue is implementation-ready when its Blocked section holds no unresolved decision.

## Write Criteria You Want Checked

The acceptance criteria are what an implement run verifies at the end; see [Implement an Issue](/docs/workflows/implement). A criterion usually leaves the mechanism that produces its outcome to Implementation Notes; it names one in a few cases, for example when you ask for that mechanism.

PRFlow does not always write a criterion for a behavior that must stay unchanged, and it may leave out a criterion for a house rule your implementing run already follows, for example a license-header rule in your repository's `CLAUDE.md`. So when you need a behavior preserved or a house rule carried in the issue, ask for it in your own words.

A case the change knowingly leaves uncovered is written as a criterion stating what the change does not add, for example "The change adds no timeout check to `docs/retry.md`'s retry step." Covering that case later is a scope change: amend the issue first.

## Widening an Existing Issue

PRFlow widens an open issue only at your request: your request asks it to refine that issue, or you choose to widen it when PRFlow asks, for example when it is unclear whether your request asks that.

A widen asks approval to replace the named issue's title and body, and treats the existing body as your request, so it may reword that body's criteria or merge duplicates. To keep exact wording, say so during the run; PRFlow then asks before changing it. After you approve, PRFlow replaces both in one request; criteria belong in the body, not a comment. It reports whether the stored title and body match the approved draft, or that it did not compare them. It then applies the `PRFlow` label, tries to register the new body's `## Dependencies` as blocked-by links and reports a failure, and posts the investigation record, as it does for a new issue. Blocked-by links declared only by the old body remain, and the final outcome says so.

A widen asks the same assignment and implementation questions as a new issue.

## After Creation

PRFlow offers to start implementation, or says why it withheld the offer, for example because the draft declares a prerequisite or blocking decision, or the cloud implement tier is not enabled. When you accepted and the offer still stands when you approve, it posts the `/prflow:implement` trigger comment on the filed or widened issue after filing; it never starts implementing in the same session.

Assignment is best-effort and uses the authenticated GitHub identity. A failed lookup or assignment is reported without undoing filing.

You can also run [Implement](/docs/workflows/implement) later with the new issue number.

## Related Articles

- [Implement an Issue](/docs/workflows/implement)
- [The Lifecycle of a Change](/docs/concepts/lifecycle)
- [Command Reference](/docs/reference/command-reference)
