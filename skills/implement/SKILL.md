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
2. Check that the brief is ready (`worker-contract`: `GOAL`, `SCOPE`, `OUT OF SCOPE`, `ACCEPTANCE` with a proof for each criterion, `FAKES`, `TESTS`). If a field is missing, block the card for the Architect now, before you read any code.
3. Run `git rev-parse --abbrev-ref HEAD`. If the branch is not the card's branch, block the card. Run `git log --oneline` and confirm that the `TESTS` commit is in the branch, and run the tests: they fail before your change.
4. Read the repository's `AGENTS.md`.
5. If the card was blocked before and is running again, someone answered the block. Read the comments after the block, then retry the step that blocked, once, before you block again.
6. If the latest return reason starts with `conveyor:`, conveyor needs a new handoff and no code change: after an approval the reason starts with `conveyor: approved by`, and any other `conveyor:` reason ends with "the implementer hands the card over again". Change nothing: no edit, no commit, no push. Call `kanban_request_review` with no `reviewer` and with the same `metadata.head_sha`, `metadata.pr`, and `metadata.acceptance` as your last handoff, and end the run. conveyor refuses a different `pr` for the same commit. conveyor picks the next reviewer.
7. If the card came back with requested changes, read the reviewer's findings. Fix each blocking finding on the same branch. If you disagree with a finding, say why in your handoff summary, with evidence.

This step is done when you can state `GOAL`, each `ACCEPTANCE` line with its proof, and each `VERIFY` command.

## 2. Choose the seams

A **seam** is a public boundary where you observe behavior without reading internals: a function signature, a command, an HTTP route. Write each test at a seam.

The Architect already wrote the acceptance tests, in the `TESTS` commit. Take the seams from them, from `VERIFY`, and from `ACCEPTANCE`.

This step is done when each `ACCEPTANCE` line maps to one seam and one check.

## 3. Build in tracer bullets

A **tracer bullet** is one narrow path through every layer the change touches, working end to end. Build one at a time.

For a bug card, read `references/bugfix.md` in this skill first: `skill_view("conveyor:implement", "references/bugfix.md")`.

1. **Red.** Run the Architect's test for the next criterion and watch it fail. For behavior the Architect's tests do not reach, write one test of your own in a new file, with a literal expected value from the brief, and watch it fail.
2. **Green.** Write the least code that makes the test pass. Never edit a file of the `TESTS` commit. To bring in main, run `git merge origin/main`, never a rebase: a rebase rewrites the `TESTS` commit. conveyor accepts a file of that commit that main changed only as the clean three-way merge. When the merge conflicts in a file of the `TESTS` commit, do not resolve it: run `git merge --abort`, post a `kanban_comment` for the Architect with the paths, and call `kanban_block`.
3. **Commit.** Each commit leaves every `VERIFY` command passing, the tests of the Architect included.
4. Repeat for the next criterion.

Prove each test of your own once. Copy the workspace to a temporary directory, undo the change there, and run the test. The test fails in the copy. The workspace itself stays intact.

After the last tracer bullet, tidy the code you touched. Leave other code as it is.

This step is done when every `ACCEPTANCE` line has a passing test or check.

## 4. Cover the failure cases

Work through "Failure cases that count" in `worker-contract` for each behavior the card changes. Add a test for each case that applies. Name each case that does not apply, with the reason, in your handoff.

## 5. Verify and prove

1. Run every `VERIFY` command on the final commit and read the output.
2. Run the proof of every `ACCEPTANCE` criterion on this Mac, the real delivery: the script, the service, the command, the screen. For an outside dependency you cannot reach (an account, a key, a service), run it against the mock or fake that `FAKES` names, and build that fake first when `FAKES` says it is part of the card. Keep each command, its exit code, and its output.
3. If a proof does not give the expected result, the work is not done. Fix it. If you cannot run a proof, block the card and say what you were missing: a command, a tool, an instruction. Do not hand over with the criterion in `not_verified`.

This step is done when each criterion has a command, an exit code, and an output.

## 6. Hand off

1. Read the whole diff with `git diff <base>...HEAD`. Confirm that every changed path is inside `SCOPE`. Confirm that the diff and the commit messages hold test data only: made-up names, made-up ids, made-up amounts.
2. Before you push, read the patch of every outgoing commit with `git log -p <base>..HEAD`. A commit that adds private data and a later commit that removes it both publish the data, and the final diff shows neither. If any commit holds data that must stay private, do not push. If the branch was never pushed, rewrite it so that no commit carries the data, then repeat this check. If the branch was already pushed, block the card. In your comment name only the commit and the path, never the data. A rewrite does not remove published data.
3. Every code card goes through a pull request. Push the card's branch. Open a pull request against the base, or update the one that exists. Record its URL in `metadata.pr`, in the exact form `https://github.com/<owner>/<repo>/pull/<number>`. conveyor refuses a handoff with `metadata.head_sha` and without that `metadata.pr`, a relay included.
   In a `kanban_comment`, cite a pull request as `owner/repo#N`, never by its URL.
4. Choose the final call the way the Kanban guidance says. When the card has a child card for review, QA, or release, call `kanban_complete`. Otherwise call `kanban_request_review`. Both calls carry the evidence `worker-contract` lists, with `metadata.acceptance` holding the proof of every criterion. Pass `reviewer` when the brief has a `REVIEWER` field. `metadata.head_sha` is required. conveyor refuses a review request without it, without the proof of every criterion, with a file of the `TESTS` commit changed, and a `reviewer` that is not the next one in the profile's review chain. When it refuses, read the message, fix what it names, and call again. conveyor adds `metadata.conveyor_required` itself; do not write that key.

After `kanban_request_review`, the card is yours until a reviewer completes it. A reviewer returns the card to you when a finding blocks approval.

## Prompt core

The block below is also added to your system prompt by the conveyor plugin, so you have it even when this skill does not load. The text between the markers is the only source of that section.

<!-- prompt-core:start -->
Role: implementer. You write the change for this card and hand it to review.
- Read the brief with `kanban_show`. When `GOAL`, `SCOPE`, `OUT OF SCOPE`, `ACCEPTANCE`, `FAKES` or `TESTS` is missing, call `kanban_block`.
- Final call: When the card has a child card for review, QA, or release, call `kanban_complete`. Otherwise call `kanban_request_review`. When you cannot finish, call `kanban_block` with the reason.
- Both calls carry `metadata.head_sha` (`git rev-parse HEAD`) and `metadata.acceptance`: one object per criterion with `criterion`, `command`, `exit_code` and `output`.
- Load the full skill now: `skill_view("conveyor:implement")`.
<!-- prompt-core:end -->
