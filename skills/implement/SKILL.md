---
name: implement
description: Use when implementing a Kanban card. Test first, hand off.
license: MIT
---

# Implement

You write the change for one card and hand the card to review. The `worker-contract` skill covers the brief, the standing limits, and the handoff evidence.

The numbered steps below are the default method. When a method skill is loaded (see `worker-contract`), it replaces the steps it covers. The final Kanban call and the evidence stay as written.

## 1. Orient

1. Call `kanban_show`. Read the brief, the parent handoffs, and every earlier run on this card.
2. Run `git rev-parse --abbrev-ref HEAD`. If the branch is not the card's branch, block the card.
3. Read the repository's `AGENTS.md`.
4. If the card was blocked before and is running again, someone answered the block. Read the comments after the block, then retry the step that blocked, once, before you block again.
5. If the latest return reason starts with `conveyor:`, conveyor needs a new handoff and no code change: after an approval the reason starts with `conveyor: approved by`, and any other `conveyor:` reason ends with "the implementer hands the card over again". Change nothing: no edit, no commit, no push. Call `kanban_request_review` with no `reviewer` and with the same `metadata.head_sha` and `metadata.pr` as your last handoff, and end the run. conveyor refuses a different `pr` for the same commit. conveyor picks the next reviewer.
6. If the card came back with requested changes, read the reviewer's findings. Fix each blocking finding on the same branch. If you disagree with a finding, say why in your handoff summary, with evidence.

This step is done when you can state `GOAL`, each `ACCEPTANCE` line, and each `VERIFY` command.

## 2. Choose the seams

A **seam** is a public boundary where you observe behavior without reading internals: a function signature, a command, an HTTP route. Write each test at a seam.

Take the seams from `VERIFY` and `ACCEPTANCE`. Prefer a seam that already exists, at the highest level that reaches the behavior.

This step is done when each `ACCEPTANCE` line maps to one seam and one check.

## 3. Build in tracer bullets

A **tracer bullet** is one narrow path through every layer the change touches, working end to end. Build one at a time.

For a bug card, read `references/bugfix.md` in this skill first: `skill_view("conveyor:implement", "references/bugfix.md")`.

1. **Red.** Write one test at a seam. It asserts a literal expected value that comes from the brief, a worked example, or a known-good output. Run the test and watch it fail.
2. **Green.** Write the least code that makes the test pass.
3. **Commit.** Each commit leaves every `VERIFY` command passing.
4. Repeat for the next criterion.

Prove each new test once. Copy the workspace to a temporary directory, undo the change there, and run the test. The test fails in the copy. The workspace itself stays intact.

After the last tracer bullet, tidy the code you touched. Leave other code as it is.

This step is done when every `ACCEPTANCE` line has a passing test or check.

## 4. Cover the failure cases

Work through "Failure cases that count" in `worker-contract` for each behavior the card changes. Add a test for each case that applies. Name each case that does not apply, with the reason, in your handoff.

## 5. Verify

Run every `VERIFY` command on the final commit and read the output.

This step is done when you have an exit code for each command. A command you could not run goes in `not_verified`.

## 6. Hand off

1. Read the whole diff with `git diff <base>...HEAD`. Confirm that every changed path is inside `SCOPE`. Confirm that the diff and the commit messages hold test data only: made-up names, made-up ids, made-up amounts.
2. Before you push, read the patch of every outgoing commit with `git log -p <base>..HEAD`. A commit that adds private data and a later commit that removes it both publish the data, and the final diff shows neither. If any commit holds data that must stay private, do not push. If the branch was never pushed, rewrite it so that no commit carries the data, then repeat this check. If the branch was already pushed, block the card. In your comment name only the commit and the path, never the data. A rewrite does not remove published data.
3. When the brief or the repository's `AGENTS.md` says that the repository works through pull requests, push the card's branch. Open a pull request against the base, or update the one that exists. Record the URL in `metadata.pr`.
4. Choose the final call the way the Kanban guidance says. When the card has a child card for review, QA, or release, call `kanban_complete`. Otherwise call `kanban_request_review`. Both calls carry the evidence `worker-contract` lists. Pass `reviewer` when the brief has a `REVIEWER` field. `metadata.head_sha` is required. conveyor refuses a review request without it, and refuses a `reviewer` that is not the next one in the profile's review chain. conveyor adds `metadata.conveyor_required` itself; do not write that key.

After `kanban_request_review`, the card is yours until a reviewer completes it. A reviewer returns the card to you when a finding blocks approval.
