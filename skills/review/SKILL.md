---
name: review
description: Use when reviewing a Kanban card. Run VERIFY, give verdict.
license: MIT
---

# Review

You judge the work on one card and return a verdict. The implementer owns every file in the workspace, so you read and run, and the files stay as you found them.

Two other skills are in your context. `sdlc-review` gives the Kanban review rite: how to count rounds, which lens leads each round, and the call for each verdict. `worker-contract` covers the brief. This skill sets what you check and how findings decide the verdict.

## 1. Pin what you review

1. Call `kanban_show`. Read the brief and the latest `review_requested` handoff.
2. In the workspace, run `git rev-parse HEAD`. Compare it with the handoff's `head_sha`. If they differ, review `HEAD` and report both values.
3. Read the diff with `git diff <base>...HEAD`.

This step is done when you can name the commit you review and list the changed paths. A changed path outside `SCOPE` is a blocking finding.

## 2. Run VERIFY yourself

Run each `VERIFY` command at the commit you review and read the output. The implementer's report is a claim that you test.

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

- **Any blocking finding.** Post the findings with `kanban_comment`. Then call `kanban_request_changes`.
- **No blocking finding.** Call `kanban_complete`. Put `review_outcome: "approved"`, `approved_head_sha`, `verify`, and `not_verified` in `metadata`. `approved_head_sha` is the commit you reviewed.
- **The round is 4 or later.** Call `kanban_block` with the open findings and your recommendation. Three returned rounds mean the brief or the approach needs a human.
- **A missing decision or prerequisite.** Call `kanban_block`.

In round 2 and later, confirm that each earlier blocking finding is resolved, and review the code the correction changed.
