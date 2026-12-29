# Limits of version 0.1

What conveyor does not cover in version 0.1.

## Improvement card

- The plugin creates the improvement card without a subscriber. If the planner blocks it, the improvement loop stops silently: no new card is created while that one is open, and no subscriber gets an alert.
- A counted `scheduled` card with a deadline holds the improvement loop even if that deadline is weeks away.
- The quota is one per local calendar day, not one per rolling 24 hours. If every other condition holds, one card can be created before midnight and another after it.
- While enabled, the dispatch tick can create one improvement card per day, every day that the conditions are met. It is not a weekly schedule.
- The numbers cover only cards currently assigned to the configured planner or workers, not everyone on the board. The wait covers only first claims with a recorded ready event before them; it is shown in whole minutes.

## Limits of version 0.1

- conveyor merges only when you turn the merge queue on. Otherwise a reviewer records `approved_head_sha`, and you merge that commit.
- The review chain ran end to end on three live cards with two reviewers each. On the last one, which ran with the required-chain check and the reviewer refusal, the second reviewer returned the card once, the implementer relayed it at the same commit, and the merge queue merged the pull request at the approved commit. The terminal-tool runner, the merge queue's check of each earlier approval's return run and of the merged head, and the refusal of a chain that lists its implementer or a reviewer twice came after that card and have run under tests only. See [review-chain.md](review-chain.md).
- conveyor does not set a card's reasoning effort. No Hermes command or tool changes it after the card is created.
- The hooks need `plugins.hook_callback_timeout` set to 30 seconds or more. Hermes cuts a `pre_tool_call` hook off at that limit, and the 20 second read deadline fits inside it, with room for the `git` commands of the handoff check.
- The escalation model reaches the worker because the worker reads the card from the database after the claim hook. The task object the dispatcher passes to the spawn is older, and only its model check before the spawn uses it. See [upstream.md](upstream.md).
- The merge queue checks the pull request's base branch before and after the merge, but it cannot prevent a merge on another base: that case is detected after the fact (`wrong-base`). A short window also stays open between its last check and the GitHub call. See [merge.md](merge.md).
- The merge queue was tested live against one private repository on the free GitHub plan: one approved pull request merged, and one whose head moved after approval was refused.
- An implementer profile whose `approvals.deny` blocks `git push` cannot open pull requests. The worker blocks the card, as the contract says. Allow pushing the card's branch; Hermes itself refuses an unattended push to `main` or `master`.
- Doctor checks the conveyor skills only. A method skill whose name is wrong is skipped without an error.
- Plan review does not stop a `hermes kanban` command that an operator runs in the CLI (such as `request-review` or `complete`), a direct merge on GitHub, a Hermes where conveyor is not loaded, a hook that Hermes cuts off at `plugins.hook_callback_timeout`, or a direct write to `kanban.db`, to `plugin-data` or to `config.yaml`.
- The sync of the local checkout after a merge reads the git config of the repo, which the implementer writes: conveyor checks the list of keys, takes the network and the credentials away from the checkout (the `file` transport, a child with none of the dispatcher's tokens) and runs git with no hooks and no fsmonitor, but a config changed between the check and the merge can still run a local command as the Mac user; this is not a network sandbox. The mirror outside the factory and the lock do not isolate from another process of the same user: the guarantee is that the mirror's files and config are independent of the checkout's, with the queue's root and the git executable trusted.
