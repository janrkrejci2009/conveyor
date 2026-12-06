# Review a card with a chain of reviewers

A chain sends one card through several reviewer profiles, one after the other, on the same card. Each approval passes the card to the next reviewer. A return from any reviewer goes back to the implementer. The card is done when the last reviewer approves. No model decides who reviews next.

## Set it up

1. Give every reviewer profile the `review` role, as in the README. Run `hermes conveyor doctor <implementer>` and fix every finding.
2. List the reviewers in the implementer profile, in review order.

   ```bash
   hermes -p implementer config set plugins.entries.conveyor.settings.review_chain '[qa, sec]'
   ```

   `review_chain` replaces the former single-reviewer setting. A list with one entry reviews as that setting did. The first entry must not be the implementer's own profile, and no entry may repeat.
3. Add every reviewer profile to `kanban.dispatch_profiles` in the config of the profile that runs your dispatcher, and keep `kanban.review_dispatch: true`.

A call to `kanban_request_review` that names a reviewer works as a chain of that one reviewer.

## What you see on the card

For `review_chain: [qa, sec]`, the card shows this sequence.

1. The implementer calls `kanban_request_review`. conveyor sends it to `qa`. The card is in `review`, and a `review_requested` event names `qa`.
2. `qa` approves with `kanban_complete` and `review_outcome: "approved"`. conveyor stops that call and runs two commands. The card gets a `changes_requested` event with the reason `conveyor: approved by qa at <sha>; review 1 of 2 passes to sec`, and then a `review_requested` event that names `sec` with the summary `conveyor: review 2 of 2, approved so far by qa`. The `qa` run ends and the card is not done.
3. `sec` reviews the same card. If `sec` approves, the call goes through and the card is done. If `sec` returns the card, it goes back to the implementer, as with any reviewer.

The `changes_requested` event in step 2 is a hop, and no one asked for changes. Its reason starts with `conveyor: approved by`. The `implement` skill tells an implementer that finds such a reason as the latest one to change nothing and call `kanban_request_review` again.

The hop runs the `hermes kanban request-changes` and `hermes kanban request-review` commands, so Hermes records the card's assignee, the original implementer, as the implementer of the new review. A reviewer that called `kanban_request_review` itself would become the implementer, and a later return would go to that reviewer.

## What decides the next reviewer

conveyor keeps one file per card in `<hermes home>/plugin-data/conveyor/chains/`. It holds the implementer, the chain, the position, and each approval with the commit it approved. The file is deleted when the card completes.

- At each `kanban_request_review` by the implementer, a `metadata.head_sha` equal to the last approval's commit keeps the position and the approvals, and the call goes to the reviewer at the position. Any other commit starts again at the first reviewer. A call that changes the chain, by naming a reviewer, starts again too.
- A return by a reviewer changes nothing in the file. The next handoff decides.
- A `kanban_complete` acts only when the worker is the reviewer at the position, the card is the worker's own, and `metadata.review_outcome` is `approved`. An approval with no `metadata.approved_head_sha` is refused with a message that asks for it. Every other completion passes through.

## The race, and why it is benign

Between the two commands of a hop, the card is back with the implementer, and the dispatcher, which ticks every 60 seconds by default, may start an implementer run before `request-review` runs. That run reads the latest return reason, finds `conveyor: approved by`, changes nothing, and calls `kanban_request_review` with the same `head_sha`. The file keeps the approvals and sends the card to the reviewer at the position, which is the next one. So the next reviewer gets the card with the approvals kept, whichever call lands first. The hop's own `request-review` may then fail because the card already moved. If it does, conveyor posts the comment described below, and the commands in it need no run, because the card is already with the next reviewer. This failure case was not run on a live card.

## When a hop fails

If a command fails, conveyor posts one `kanban_comment` on the card. It names the step that failed and the commands that finish the hop, ready to run. The reviewer's completion stays blocked, so the approval is not taken as final. The position was already advanced in the file, so running the commands from the comment is enough.

A hop takes about 3.5 seconds per command. Each command has a 12 second limit, which keeps the two commands and the comment under the 30 second limit Hermes sets for a `pre_tool_call` callback.

## Limits

- The merge queue checks only the last reviewer's approval. An earlier reviewer's approval of a different commit is not seen by it.
- The model change of the review (see [review-model.md](review-model.md)) runs only on tool calls. A hop runs commands, so the card keeps the override it had during the first review. With `review_model` set, that is the review model for every reviewer. With it empty, the card has no override, so each reviewer runs on its own profile's model.
- The end-to-end chain has not run on a live card yet. The tests drive the callbacks with a fake command runner. The Hermes behavior this design relies on was checked by hand on Hermes 0.23.6: `request-changes` works while a review run is active, and `request-review` on a card in `ready` records the card's assignee as the implementer.
- If a hop fails and no one runs the commands from the comment, the card waits with the implementer until someone does.
