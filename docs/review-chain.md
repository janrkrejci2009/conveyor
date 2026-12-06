# Review a card with a chain of reviewers

A chain sends one card through several reviewer profiles, one after the other, on the same card. The implementer's handoff pins the chain and the commit. Each approval but the last returns the card to the implementer, whose next run relays it to the next reviewer. A return from any reviewer goes back to the implementer. The card is done when the last reviewer approves, and that completion carries the proof that every reviewer approved the same commit in order. No model decides who reviews next.

## Set it up

1. Give every reviewer profile the `review` role, as in the README. Run `hermes conveyor doctor <implementer>` and fix every finding.
2. List the reviewers in the implementer profile, in review order.

   ```bash
   hermes -p implementer config set plugins.entries.conveyor.settings.review_chain '[qa, sec]'
   ```

   A list with one entry is a chain of one reviewer. The first entry must not be the implementer's own profile, and no entry may repeat.
3. Add every reviewer profile to `kanban.dispatch_profiles` in the config of the profile that runs your dispatcher, and keep `kanban.review_dispatch: true`.

When the implementer profile sets no `review_chain`, a `kanban_request_review` call that names a reviewer is a chain of that one reviewer. When the profile sets a chain, a call that names a reviewer other than the next one is refused with a message that names the next one.

## What you see on the card

For `review_chain: [qa, sec]`, the card shows this sequence.

1. The implementer calls `kanban_request_review` with `metadata.head_sha`. conveyor sends it to `qa`. The card is in `review`, and a `review_requested` event names `qa`.
2. `qa` approves with `kanban_complete`, `review_outcome: "approved"`, and `approved_head_sha` equal to the handed-off `head_sha`. conveyor stops that call and runs the native `kanban_request_changes` in the `qa` run, with the reason `conveyor: approved by qa at <sha>; the implementer hands the card to sec`. The card goes back to the implementer, and the `qa` run ends. The card is not done.
3. The dispatcher starts an implementer run. The `implement` skill tells it that a latest return reason starting with `conveyor: approved by` is a relay: it changes nothing and calls `kanban_request_review` with the same `head_sha`. conveyor sends that call to `sec`.
4. `sec` reviews the same card. If `sec` approves the same commit, the completion goes through, conveyor adds `conveyor_chain` to its metadata, and the card is done. If `sec` returns the card, it goes back to the implementer, as with any reviewer.

Each approval but the last costs one extra implementer run, the relay. It has one `kanban_show`, one `kanban_request_review`, and no edit. A chain of two reviewers takes one relay, a chain of three takes two.

The relay goes through the implementer, and not from one reviewer straight to the next, because Hermes records the profile that calls `kanban_request_review` as the card's implementer. A reviewer that called it would become the implementer, and a later return would go to that reviewer.

## What decides the next reviewer

conveyor keeps one file per card in `<hermes home>/plugin-data/conveyor/chains/`. It holds the implementer, the chain, the pinned `head_sha`, and the reviewers that approved that commit so far, in order. The file is deleted when the card completes.

- A `kanban_request_review` by the implementer must carry `metadata.head_sha`; without it, the call is refused with a message that asks for it. When the file has the same chain and the same `head_sha`, the approvals stay, and the call goes to the next reviewer after them. Any other commit or chain starts again at the first reviewer with no approvals. conveyor fills the call's `reviewer` before the call runs, and writes the file only after Hermes accepted the call, so a rejected call changes nothing.
- A return by a reviewer changes nothing in the file. The next handoff decides.
- A `kanban_complete` by a profile in the chain, on the worker's own card, acts as follows. A profile that is not the next reviewer is refused, and the message names the next one. For the next reviewer, conveyor first checks that the run is still the card's active run. If it is not, conveyor does nothing and Hermes rejects the stale call. Then the call must carry `review_outcome: "approved"` and an `approved_head_sha` equal to the pinned commit; otherwise it is refused with a message that says what is missing or which commit to review. A reviewer that wants to return the card calls `kanban_request_changes` instead.
- An approval that is not the last records itself only after the native `kanban_request_changes` succeeded. If that call fails, nothing is recorded, and the reviewer is told to call `kanban_complete` again.
- The last approval adds `conveyor_chain: {"chain": [...], "head_sha": "...", "approvals": [...]}` to the completion metadata, with every reviewer of the chain in `approvals`. The merge queue merges only a card whose completion carries that proof in full; see [merge.md](merge.md).

## What the relay guarantees

- A card is done through conveyor only when every reviewer of the pinned chain approved the pinned commit, in chain order. A new commit at any handoff clears the approvals.
- A return from any reviewer reaches the original implementer, because only the implementer ever calls `kanban_request_review`.
- No chain or model side effect comes from a stale run. The reviewer's hook checks that its run is the card's active run before it calls `kanban_request_changes` or records an approval, and the model step makes the same check before every `set-model` (see [review-model.md](review-model.md)). The implementer's file write happens after Hermes accepted the handoff, and Hermes rejects a stale run's handoff.
- A failed hand-back records nothing, so retrying the same approval is safe. A recorded approval with a failed write only costs a second review by the same reviewer.

The active-run check runs `hermes kanban --board <board> show <task> --json`. That output has no `current_run_id`, so conveyor treats the worker's run (from `HERMES_KANBAN_RUN_ID`) as active when the `runs` list has that id with no `ended_at`. Hermes keeps exactly the active run open. If the card cannot be read, the completion is refused with a message to call it again.

## Limits

- The chain has not run on a live card yet. The tests drive the plugin's callbacks with a fake command runner and a fake `dispatch_tool`.
- `kanban_request_changes` runs through `ctx.dispatch_tool`, which runs no `pre_tool_call` or `post_tool_call` hook. So the switch back to the implementer's model does not run for a relay: the relay run uses the review model when `review_model` is set, and the implementer profile's own model when it is empty. The relay changes no code, so the model matters little there.
- conveyor refuses a reviewer's completion that is not an approval of the pinned commit. If the reviewer keeps calling `kanban_complete` after a refusal, conveyor keeps refusing. The review skill tells it to repeat the call once with the same metadata when the message says so, and to follow the message otherwise.
- `conveyor_chain` is completion metadata. conveyor adds it, but a profile that does not load conveyor could write one by hand. The merge queue therefore also checks that the completing profile has the review role and ran as a dispatched worker.
