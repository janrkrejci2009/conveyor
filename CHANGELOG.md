# Changelog

All notable changes to conveyor are listed here, newest first.

## Unreleased

Version 0.1.0 is not published yet, so the manifest keeps it.

- Fixed the review model switch. The hooks ran `hermes kanban set-model` through the `terminal` tool, and Hermes refuses every Kanban write from the children of a worker's terminal (they carry `HERMES_DELEGATED_CHILD_CONTEXT`), so the card never changed model. The hooks now write the board's database from the worker's own process, which carries no fence marker, through Hermes's Kanban modules (`hermes_cli.kanban_db_connect.connect` and `hermes_cli.kanban_db.write_txn`, imported when a hook needs them). No hook starts a `hermes kanban` command or uses the `terminal` tool.
- The check that the calling run is still the card's active run and the write of the model now share one transaction: an `UPDATE` of `model_override` and `provider_override` that also requires `current_run_id`, with the `model_override_set` event and the task-updated notification that `set_model_override` gives. A run that has ended can no longer change the model or leave a state file, and the undo after a failed tool call is armed only by a change that was written. The state file of the first handoff is written next to its place inside the transaction and put in place only after the commit, so a refused write or a commit that fails leaves none (and leaves an earlier one as it was); if it cannot be put in place after the commit, the card is put back and the failure is reported. The undo after a failed tool call puts back the override the card carried right before the hook changed it, not the one the state file remembers.
- The completion check of the review chain reads the card's active run and its runs from the board's database, not from `hermes kanban show --json`.
- A failed model change (a Kanban layer that cannot be loaded, a board that cannot be opened or stays locked, an archived or missing card, a card that Hermes archived while its run was active, a model or provider that Hermes rejects, a write that fails halfway, a commit that fails) writes one warning line to the log (a category, never an id or a model name) and posts the existing comment on the card, and the tool call goes ahead. A stale run stays silent. A hook call gives the board 12 seconds to answer, opening the database included: a write that has not reached its commit at 12 seconds is rolled back at a gate before the commit and changes nothing, even if the database answers later, and is reported as a failure. A write that is already committing gets 5 more seconds, and if the commit is still not confirmed the undo is armed with the override the card carried before, so a failed tool call puts it back. The comment about a failure never holds the hook for more than 3 seconds: it is posted from a thread of its own, and when the board is still busy it lands once, later, with the warning line already in the log. A hook call takes 20 seconds at most, inside the 30 Hermes allows.
- The hooks do nothing in a `delegate_task` child (`ctx.in_delegated_child()`).
- `acceptance/check_model_hook.py`, run by `acceptance/fresh_install.sh`, registers this checkout's plugin on a throwaway board of the installed Hermes, with a terminal that carries the fence marker, calls the hooks as Hermes does, and reads the card's model, provider and events back from the board's database, an archived card included.
- `docs/upstream.md` records the fence, the plugin guide that still tells a hook to use the terminal tool (item 15), and the dependence on Hermes's Kanban modules (items 12 and 14).

## 0.1.0

First version. Not published yet.

- Three skills for Kanban workers with no human in the session: `worker-contract`, `implement`, and `review`.
- `hermes conveyor doctor`, which checks that role profiles load their skills and that a review chain names real review profiles.
- A review chain: an ordered list of reviewer profiles that review the same card. The implementer's handoff pins the chain and the commit, each approval but the last returns the card to the implementer, and the last approval carries a proof of the full chain.
- Review on a different model: `review_model` and `review_provider` set the card's model for the review and put the implementer's model back when a reviewer returns the card.
- A merge queue, off by default: `hermes conveyor merge run` merges an approved pull request at the approved commit after a gitleaks scan, and `hermes conveyor merge status` lists the requests.
- Acceptance scripts in `acceptance/` that check an install and a live card, and a release check, `acceptance/publish_ready.sh`.
