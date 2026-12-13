# Review a card with a chain of reviewers

A chain sends one card through several reviewer profiles, one after the other, on the same card. The implementer's handoff pins the chain and the commit, in the handoff run that Hermes stores. Each approval but the last returns the card to the implementer, whose next run relays it to the next reviewer. A return from any reviewer goes back to the implementer. The card is done when the last reviewer approves, and that completion carries the proof that every reviewer approved the same commit in order. No model decides who reviews next.

## The review chain

`review_chain` is a YAML list of reviewer profiles, set in the implementer profile. The hook acts only in a Kanban worker session. With `review_chain` set, in that session:

- A `kanban_request_review` call with no reviewer goes to the chain's next reviewer, the first one on a new commit.
- A call that names the worker's own profile is refused, with a message that tells the worker what to call instead.
- A call that names another profile than the next reviewer is refused, with a message that names the next reviewer.
- A call with no reviewer, when the first entry is the worker's own profile, is refused, with a message that tells the operator to set `plugins.entries.conveyor.settings.review_chain` to start with a different profile.
- A call whose chain lists the worker's own profile anywhere, or lists one reviewer twice, is refused, with a message that names that entry.
- A call from a profile with the `review` role, from a profile in the chain pinned for the card, or from a profile whose `config.yaml` is missing or cannot be read, is refused.
- A call that hands over the same commit as the last handoff, a relay, must carry `metadata.pr`. A relay without `metadata.pr` is refused, and so is a call that names another pull request than that handoff.
- A call whose `task_id` names another card than the worker's own (`HERMES_KANBAN_TASK`) passes unchanged.
- When a reviewer that is not the last in the chain completes the card with `review_outcome: "approved"`, conveyor returns the card to its implementer and blocks that completion. The implementer's next `kanban_request_review` goes to the next reviewer. The last reviewer's approval completes the card.

When the implementer profile sets no `review_chain`, a call that names a reviewer counts as a chain of that one reviewer.

A return by any reviewer goes to the implementer. A new `head_sha` at the next handoff starts the chain again at the first reviewer, and the same `head_sha` keeps the approvals already given. To keep a card with one specific reviewer, put `REVIEWER` in the brief. See [Set it up](#set-it-up).

## Set it up

1. Give every reviewer profile the `review` role, as in step 5 of [install.md](install.md#steps). Run `hermes conveyor doctor <implementer>` and fix every finding.
2. List the reviewers in the implementer profile, in review order.

   ```bash
   hermes -p implementer config set plugins.entries.conveyor.settings.review_chain '[qa, sec]'
   ```

   A list with one entry is a chain of one reviewer. No entry may be the implementer's own profile, and no entry may repeat: conveyor refuses the handoff of such a chain with a message that names the entry.
3. Add every reviewer profile to `kanban.dispatch_profiles` in the config of the profile that runs your dispatcher, and keep `kanban.review_dispatch: true`.

When the implementer profile sets no `review_chain`, a `kanban_request_review` call that names a reviewer is a chain of that one reviewer. When the profile sets a chain, a call that names a reviewer other than the next one is refused with a message that names the next one.

A profile with the `implement` role and not the `review` role never completes a card: conveyor refuses its `kanban_complete` on its own card, with no read of the card, and tells it that the implementer never completes a card and must call `kanban_request_review`. A card with no repository has no handoff to make: the implementer calls `kanban_block` for the Architect.

A profile whose role is `review`, or that is in the chain pinned for the card, never calls `kanban_request_review`: conveyor refuses the call and tells the reviewer to approve with `kanban_complete` or return the card with `kanban_request_changes`. conveyor reads the role from the profile's `skills.auto_load`, the way `hermes conveyor doctor` does. When the profile's `config.yaml` is missing or cannot be read, conveyor refuses the call too and tells the worker to block the card.

## What you see on the card

For `review_chain: [qa, sec]`, the card shows this sequence.

1. The implementer calls `kanban_request_review` with `metadata.head_sha`. conveyor sends it to `qa` and adds `conveyor_required: {"chain": ["qa", "sec"], "head_sha": "<sha>"}` to the call's metadata, so Hermes stores it in the implementer's run. The card is in `review`, and a `review_requested` event names `qa`.
2. `qa` approves with `kanban_complete`, `review_outcome: "approved"`, and `approved_head_sha` equal to the handed-off `head_sha`. conveyor stops that call, records the approval, and then runs the native `kanban_request_changes` in the `qa` run, with the reason `conveyor: approved by qa at <sha>; the implementer hands the card to sec`. The card goes back to the implementer, and the `qa` run ends. The card is not done.
3. The dispatcher starts an implementer run. The `implement` skill tells it that a latest return reason starting with `conveyor: approved by` is a relay: it changes nothing and calls `kanban_request_review` with the same `head_sha` and `pr`. conveyor sends that call to `sec`. A relay without `metadata.pr` is refused.
4. `sec` reviews the same card. If `sec` approves the same commit, the completion goes through, conveyor adds `conveyor_chain` to its metadata, and the card is done. If `sec` returns the card, it goes back to the implementer, as with any reviewer.

Each approval but the last costs one extra implementer run, the relay. It has one `kanban_show`, one `kanban_request_review`, and no edit. A chain of two reviewers takes one relay, a chain of three takes two.

The relay goes through the implementer, and not from one reviewer straight to the next, because Hermes records the profile that calls `kanban_request_review` as the card's implementer. A reviewer that called it would become the implementer, could name a shorter chain, and a later return would go to that reviewer. That is why conveyor refuses the call from a review profile.

## What decides the next reviewer

Two records pin the chain.

- The required chain: `conveyor_required` in the metadata of the implementer's handoff run. Hermes stores it with the run, and no run can rewrite an earlier one. The chain in play is the one in the newest `review_requested` run whose metadata has `conveyor_required` and whose profile is not in the chain it names. The rule reads only the card, so a later change to a profile's role does not change it. conveyor writes the key itself: a call that already carries it gets conveyor's value, and a call with no chain in play that carries it is refused.
- The approvals so far: one file per card in `<hermes root>/plugin-data/conveyor/chains/`, with the implementer, the chain, the pinned `head_sha`, its pull request, and the reviewers that approved that commit, in order. The file is deleted when the card completes.

The rules:

- A `kanban_request_review` by the implementer must carry `metadata.head_sha`; without it, the call is refused with a message that asks for it. A call with the same `head_sha` as the file is refused when it names another pull request than the file's. A relay without `metadata.pr` is refused. When the file has the same chain and the same `head_sha`, the approvals stay, and the call goes to the next reviewer after them. Any other commit or chain starts again at the first reviewer with no approvals. conveyor fills the call's `reviewer` and `conveyor_required` before the call runs, and writes the file only after Hermes accepted the call, so a rejected call changes nothing.
- A return by a reviewer changes nothing in the file. The next handoff decides.
- A `kanban_complete` by a worker on its own card first reads the card in process: the board's SQLite file, opened read-only, with a 20 second deadline for each hook call. If the card cannot be read, the call is refused with `conveyor: could not read the card (<reason>)`, and the worker calls it again. If the run is no longer the card's active run, conveyor does nothing and Hermes rejects the stale call. If no handoff carries `conveyor_required`, the call goes through unchanged.
- Otherwise the required chain decides. A profile outside it is refused. When the file is missing, unreadable, or holds another chain or another `head_sha`, the call is refused, and the reviewer is told to return the card with `kanban_request_changes` and the reason `conveyor: the chain record is missing; the implementer hands the card over again`. The implementer's next handoff writes the file again.
- For the next reviewer, the call must carry `review_outcome: "approved"` and an `approved_head_sha` equal to the pinned commit; otherwise it is refused with a message that says what is missing or which commit to review. A reviewer that wants to return the card calls `kanban_request_changes` instead.
- An approval that is not the last is written to the file first, and the native `kanban_request_changes` runs after. If the write fails, nothing runs, and the reviewer is told to call `kanban_complete` again. If the return fails, the approval stays, and the reviewer is told to call `kanban_complete` again. On that retry, the reviewer whose approval is the last one recorded for the pinned commit, in a run that is still active, gets the return run again, not a message that another reviewer is next.
- A reviewer of the chain that is neither the next one nor the last approver is refused, and told to return the card so the implementer hands it over again.
- The last approval adds `conveyor_chain: {"chain": [...], "head_sha": "...", "approvals": [...]}` to the completion metadata, with every reviewer of the chain in `approvals`. The merge queue compares that proof with `conveyor_required` of the implementer's handoff, and takes the pull request and the head from that handoff, never from the completion. It also requires, for each reviewer before the last, a run of that reviewer, executed by a dispatched worker, that returned the card with that reviewer's `conveyor: approved by` reason for the pinned commit; see [merge.md](merge.md).

## What the relay guarantees

- A card is done through conveyor only when every reviewer of the chain the implementer pinned approved the pinned commit, in chain order. A new commit at any handoff clears the approvals.
- No reviewer can replace the chain through conveyor: a profile with the review role, a profile in the pinned chain, and a profile whose role cannot be read cannot request review.
- A return from any reviewer reaches the original implementer, because only the implementer ever calls `kanban_request_review`.
- The implementer's relay run reads an approval that is already recorded, because the approval is written before the card goes back.
- A hook of a worker on its own card that needs the card (the handoff, the return, the completion, and the plan review when it applies) reads the card in process, from the board's SQLite file opened read-only, and never through the terminal: a card that cannot be read stops the call, and the worker repeats it. A call that needs no card, such as a `kanban_comment` by a reviewer outside a plan review, goes through without that read.
- A completion fails closed: a missing or mismatched chain file, or a completing profile outside the required chain, stops the completion. The merge queue repeats the check against the handoff run and the return runs, so a completion that passed without conveyor is still not merged.

The active-run check reads the card in process, in the shape of the Hermes `show --json` output. That read has no `current_run_id`, so conveyor treats the worker's run (from `HERMES_KANBAN_RUN_ID`) as active when the `runs` list has that id with no `ended_at`. Hermes keeps exactly the active run open.

## Live runs

Three cards ran a chain of two reviewers through this relay on live Hermes workers. On each, the implementer handed over a commit, the first reviewer approved it and conveyor returned the card with the `conveyor: approved by` reason, the implementer's next run changed nothing and handed the same commit over again, and the second reviewer approved that commit. The final completion carried the full proof, and the merge queue merged the pull request and posted the `MERGE:` comment.

The first two cards ran on a version that came before `conveyor_required` and the reviewer refusal. The third ran with both, and its implementer and its two reviewers each ran on a different model. On it, the second reviewer first returned the card with a finding. The implementer answered at the same commit and handed the card over again, conveyor sent it to the second reviewer again with the first approval kept, and the second reviewer approved. The merge queue merged the pull request at the approved commit, and `acceptance/check_live.py chain` and `merge` pass on that card.

The changes made after the third card have run under tests only: the hooks read the card in process, the merge queue requires a return run for each earlier approval and checks the merged head, a relay without `metadata.pr` is refused, and a chain that lists its implementer or a reviewer twice is refused. No live card has exercised a missing or unreadable chain file, a failed or late chain-file write, a failed return, a retry after a failed return, a completion by a profile outside the chain, a reviewer that requests review, or a stale run.

## Limits

- The tests drive the plugin's callbacks with a fake card reader and a fake `dispatch_tool`. The live runs above did not cover the changes listed after them.
- The chain file is written after Hermes accepted the handoff, so a reviewer claimed before that write finds no file, and conveyor refuses its completion and tells it to return the card with the `chain record is missing` reason.
- A chain file that cannot be written sends the card through that same return and handoff again, with no limit on the number of rounds.
- conveyor does not check at run time that the next reviewer is in `kanban.dispatch_profiles`, so a reviewer missing there leaves the card in `review` with no run.
- The merge queue reads the required chain from the card alone, so a handoff by a reviewer that names a chain without itself would count there; the refusal at `kanban_request_review`, which needs the role or the chain file, is what stops it.
- A card handed over before `conveyor_required` existed has no required chain, so its completion passes through without a proof and the merge queue rejects it with `no-handoff`. Hand such a card over again.
- A delayed `post_tool_call` of the implementer's handoff can write the chain file again after the card completed and the file was deleted, and that leftover file stays until the card is handed over again, when the same rules replace or keep it.
- `kanban_request_changes` runs through `ctx.dispatch_tool`, which runs no `pre_tool_call` or `post_tool_call` hook, so the escalation count never sees a relay.
- conveyor refuses a reviewer's completion that is not an approval of the pinned commit. If the reviewer keeps calling `kanban_complete` after a refusal, conveyor keeps refusing. The review skill tells it to repeat the call once with the same metadata when the message asks for it, and to follow the message otherwise.
- A refused call is a tool error to Hermes, not a stop. The messages that say the run is over are sent only after the native return succeeded.
- `conveyor_chain` is completion metadata. conveyor adds it, but a profile that does not load conveyor could write one by hand. The merge queue therefore also checks that the completing profile has the review role and ran as a dispatched worker, and that the proof matches the implementer's `conveyor_required`.
