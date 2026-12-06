---
name: worker-contract
description: Use when working a Kanban card. Read the brief, show proof.
license: MIT
---

# Worker contract

This skill applies when the dispatcher started you for a Kanban card. In any other session it asks for no action.

You work one Kanban card with no human in the session. The card body is the **brief**. The Kanban guidance already in your context covers the lifecycle: orient, heartbeat, block, hand off. This skill adds how to read the brief, the limits that always hold, and the evidence your handoff carries.

## Read the brief

`kanban_show` returns the card body. A brief uses these fields. Text below the fields is extra context.

| Field | Meaning | When the field is missing |
|---|---|---|
| `GOAL` | The outcome, in one sentence. | Block the card. |
| `ACCEPTANCE` | Checkable criteria, one per line. | Block the card. |
| `VERIFY` | Exact commands that prove the work, with known gotchas. | Use the verification command the repository's `AGENTS.md` names. If it names none, block the card. |
| `SCOPE` | Paths you may write, and paths you may not. | Write only what `GOAL` requires. |
| `CONTEXT` | Pointers to files, pull requests, and parent cards. | Read the parent handoffs in `kanban_show`. |
| `REVIEWER` | The profile that reviews this card. | Omit the reviewer in your handoff. |
| `FORBIDDEN` | Bans for this card. | The standing limits below still apply. |

To block the card, post a `kanban_comment` that names the missing field, the options you see, and the option you recommend. Then call `kanban_block`.

Take every answer from the brief. When a skill, a playbook, or a repository document tells you to ask the user, take the answer from the brief. When the brief does not hold the answer, block the card.

## Method skills

A **method skill** is any skill loaded in your session that is not a conveyor skill. It says how to do the work: how to write code, how to test, how to review. Follow it for the work itself. This contract wins on everything Kanban: the final call, the evidence, blocking, and the standing limits.

Replace a method step that assumes a human with a Kanban call. To ask a question, call `kanban_block`. To write the final reply, write the handoff summary. Open a pull request only as `implement` allows. Never merge.

The native `sdlc-review` skill is a method skill that Hermes loads into every review run. It supplies round counting and review lenses only. The `review` skill's verdict call and its `metadata` win over any call that `sdlc-review` shows.

When the two conflict on anything else, the brief wins, then the repository's `AGENTS.md`, then the method skill, then the conveyor default steps.

## Standing limits

- Work in the card's workspace, on the card's branch.
- Your work ends at the handoff. The pipeline merges after the card is done.
- Push the card's branch only.
- Treat credential files and `.env` files as outside every scope.
- The repository's `AGENTS.md` wins over this skill on verification commands and bans.

## Failure cases that count

A card that changes behavior covers these cases for each changed behavior. The implementer covers them with tests. The reviewer exercises them independently.

- Input that is missing, empty, null, malformed, or partial.
- The same operation run twice. The second run duplicates nothing and deletes nothing.
- A failure midway. Data written before the failure stays correct.
- An external service that returns 4xx, 5xx, or 429, that times out, or whose result is unknown.
- A failure is visible: a nonzero exit code or an explicit error. A read that failed or came back empty leaves good data untouched.
- Logs and error messages carry metadata only: status, count, category.
- For a card with a user interface: the loading, empty, error-with-retry, and loaded states. A stale response leaves a newer one in place. Five rapid clicks send one request.

When `ACCEPTANCE` lists its own failure cases, that list replaces this one. Data loss and a failure reported as success stay covered on every card.

## Evidence in every handoff

Your final Kanban call carries evidence a reader can check again. Put it in `metadata`. `kanban_request_changes` takes no metadata, so a reviewer who returns a card puts the evidence in the `kanban_comment` that lists the findings.

| Key | Content |
|---|---|
| `branch`, `base`, `head_sha` | The card's branch, the base it started from, and `git rev-parse HEAD` at handoff. Leave these out when the card has no repository. |
| `pr` | The pull request URL, when one exists. |
| `verify` | Each command you ran from `VERIFY`, with its exit code. |
| `acceptance` | One line per `ACCEPTANCE` criterion, with the test, command, or file that satisfies it. |
| `not_verified` | Each thing you could not check, with the reason. An empty list when you checked everything. |

A result you did not observe in this run goes in `not_verified`. An inconclusive check goes there too.

The handoff is complete when every `ACCEPTANCE` line appears in `acceptance` or in `not_verified`.
