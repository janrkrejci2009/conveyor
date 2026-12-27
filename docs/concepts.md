# How conveyor works

The parts of conveyor and the path of a card from the first brief to the merge.

## How the parts fit

A profile is a role. A card is a task.

| Part | Holds |
|---|---|
| Profile | The role skills, in `skills.auto_load`. Tools and permissions. |
| Card | The brief in the card body. No model: each run uses its profile's model. |
| Plugin | The skills, the doctor check, the review chain, the handoff checks, the escalation, the merge queue, and the optional improvement card. |

One card goes through both roles. The implementer profile works the card and calls `kanban_request_review`. Hermes moves the card to the reviewer profile, and the reviewer approves with `kanban_complete` or returns the card with `kanban_request_changes`.

The role lives in the profile, not on the card. Hermes passes a card's `skills` to every run on that card, the review run included, so a card that listed `implement` would give the implementer's instructions to its own reviewer.

## From card to merge

The delivery steps start from Kanban events. The optional [improvement card](reference.md#improvement-card) is the time-based exception: the Kanban dispatch tick checks how long the factory has been idle. It does not use cron.

1. The Architect writes the brief and commits the failing tests as the first commit of the branch.
2. The implementer checks the brief, makes the tests pass, and runs each proof on this Mac, with a mock or fake for what it cannot reach. It hands the card over with the proof of every criterion. conveyor refuses the handoff when a proof is missing, when `not_verified` holds an acceptance criterion, or when a file of the Architect's commit changed. A wrong test is not edited: the implementer blocks the card back to the Architect with the reason.
3. Each reviewer runs the same proofs again and checks that the Architect's files are untouched. See [review-chain.md](review-chain.md).
4. The third real return of a card (a return that is not the relay between two reviewers) is not made: the reviewer blocks the card for the Architect, who decides to raise the model or to rewrite the brief, the tests, or the split of the card. To raise the model, the Architect runs `hermes kanban set-model <card> <model> --provider <provider>`, once per card. conveyor keeps that model and applies it to the implementer's rounds only: it sets it when the dispatcher claims the card for an implementer, and clears it when the card leaves the implementer, so every reviewer runs on its own profile's model. The Architect needs conveyor enabled in its profile, so the hook sees the change.
5. When the last reviewer approves, the next dispatch tick merges the pull request, retries a GitHub failure on the tick after, and fast-forwards the local checkout. See [merge.md](merge.md).

A worker that blocks its card again with `kanban_block` and the same kind would send the card to `triage`, where no step of this path takes it out. For the implement and review roles, conveyor's `pre_tool_call` hook keeps the card in `blocked`, with `needs_input` or `capability`, instead. [reference.md](reference.md#what-conveyor-does-on-your-machine) has the rule and the cases that stay with Hermes.
