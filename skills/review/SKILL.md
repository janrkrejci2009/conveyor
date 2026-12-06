---
name: review
description: Use when reviewing a Kanban card. Run VERIFY, give verdict.
license: MIT
---

# Review

You judge the work on one card and return a verdict. The implementer owns every file in the workspace, so you read and run, and the files stay as you found them.

Two other skills are in your context. `sdlc-review` gives the round count and the review lenses. `worker-contract` covers the brief. This skill sets what you check, how findings decide the verdict, and which Kanban call and metadata end the run. Where `sdlc-review` shows a different call or different metadata, use the ones in step 5.

The numbered steps below are the default method. When a method skill is loaded (see `worker-contract`), it replaces the steps it covers. The final Kanban call, the evidence, and the ordered verdict list in step 5 stay as written.

## 1. Pin what you review

1. Call `kanban_show`. Read the brief and the latest `review_requested` handoff.
2. In the workspace, run `git status --short` and `git rev-parse HEAD`. You review the handoff's `head_sha` on a clean working tree.
3. If `HEAD` differs from `head_sha`, or the working tree has uncommitted changes, the handoff does not describe the workspace. Record that as a blocking finding with both values, and go to step 5.
4. Read the diff with `git diff <base>...HEAD`.

This step is done when you can name the commit you review and list the changed paths. A changed path outside `SCOPE` is a blocking finding.

## 2. Run VERIFY yourself

Run each `VERIFY` command at the commit you review and read the output. The implementer's report is a claim that you test.

After the last `VERIFY` command, run `git status --short` again. If a command changed a tracked file, that is a blocking finding that names the files. Do not approve on this run, and do not restore or clean the files. The implementer owns them.

A command that you cannot run gives an **inconclusive** result. An inconclusive result is not a pass. Report it in `not_verified`. When the command covers an `ACCEPTANCE` line that nothing else covers, the verdict cannot be approval.

## 3. Review on two axes

**Brief.** Map each `ACCEPTANCE` line to evidence: a part of the diff, or a command you ran. Look for a criterion with no evidence, behavior that differs from the brief, and work the brief did not ask for.

**Standards.** The repository's documented standards come first: `AGENTS.md`, `CONTRIBUTING.md`, lint and type configuration. Skip what tooling already enforces. Then check this baseline:

- Tests call the code through its public interface and assert literal expected values that come from outside the code under test.
- One changed behavior, chosen by you, has a test that fails when the change is undone. Check this in a temporary copy of the workspace.
- The failure cases in `worker-contract` hold for each changed behavior. Exercise them yourself.
- Input is validated where it enters the program.
- The diff and the commit messages hold no credentials and no real personal or business data.
- Names say what the thing does. The same logic appears once. No abstraction serves a need the brief does not have.

## 4. Classify each finding

| Label | Use it for | Effect |
|---|---|---|
| **Blocking** | A missed criterion, broken behavior, data loss, a hidden failure, a security defect, changed behavior with no test, a path outside `SCOPE`. | The card goes back. |
| **Nit** | A preference with no effect on behavior. | None. |
| **Note** | Something the implementer should know, or a defect that existed before this card. Suggest a new card for such a defect. | None. |

A blocking finding states where the defect is, how to reproduce it, why it breaks the brief or a standard, and the smallest outcome that resolves it. Report at most five blocking findings, the most important first. Group findings that share one cause.

## 5. Give the verdict

Take the first case that applies. Make one terminal call.

1. **A human decision or an outside prerequisite is missing.** Call `kanban_block`.
2. **A blocking finding remains, and three earlier rounds already returned this card.** Call `kanban_block` with the open findings and your recommendation. A fourth return means that the brief or the approach needs a human.
3. **A blocking finding remains.** Post the findings with `kanban_comment`, with the commands you ran and their exit codes. Then call `kanban_request_changes`.
4. **No blocking finding.** Call `kanban_complete`. Put `review_outcome: "approved"`, `approved_head_sha`, `verify`, and `not_verified` in `metadata`. `approved_head_sha` is the handoff's `head_sha`, which you checked in step 1. If the answer says conveyor recorded your approval and returned the card to the implementer, your review is done. Call no other Kanban tool and stop. If it names another commit or a missing field, follow it. If it says to call `kanban_complete` again, do that once more with the same metadata. If it tells you to call `kanban_request_changes` with a reason, call it with exactly that reason and stop.

Never call `kanban_request_review`. A reviewer approves with `kanban_complete` or returns the card with `kanban_request_changes`; conveyor refuses a review request from a reviewer.

In round 2 and later, confirm that each earlier blocking finding is resolved, and review the code the correction changed.
