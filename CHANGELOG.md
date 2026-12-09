# Changelog

All notable changes to conveyor are listed here, newest first.

## Unreleased

Version 0.1.0 is not published yet, so the manifest keeps it.

- Fixed the review model switch. The hooks ran `hermes kanban set-model` through the `terminal` tool, and Hermes refuses every Kanban write from the children of a worker's terminal (they carry `HERMES_DELEGATED_CHILD_CONTEXT`), so the card never changed model. The hooks now write the board's database from the worker's own process, which carries no fence marker, through Hermes's Kanban modules (`hermes_cli.kanban_db_connect.connect` and `hermes_cli.kanban_db.write_txn`, imported when a hook needs them). No hook starts a `hermes kanban` command or uses the `terminal` tool.
- The check that the calling run is still the card's active run and the write of the model now share one transaction: an `UPDATE` of `model_override` and `provider_override` that also requires `current_run_id`, with the `model_override_set` event and the task-updated notification that `set_model_override` gives. A run that has ended can no longer change the model or leave a state file, and the undo after a failed tool call is armed only by a change that was written. The state file of the first handoff is stored inside the transaction, so a refused write leaves none.
- The completion check of the review chain reads the card's active run and its runs from the board's database, not from `hermes kanban show --json`.
- A failed model change (a Kanban layer that cannot be loaded, a board that cannot be opened or stays locked, an archived or missing card, a model or provider that Hermes rejects, a write that fails halfway) writes one warning line to the log (a category, never an id or a model name) and posts the existing comment on the card, and the tool call goes ahead. A stale run stays silent. The connection waits at most 1.5 seconds for a lock.
- The hooks do nothing in a `delegate_task` child (`ctx.in_delegated_child()`).
- `acceptance/check_model_hook.py`, run by `acceptance/fresh_install.sh`, registers this checkout's plugin on a throwaway board of the installed Hermes, with a terminal that carries the fence marker, calls the hooks as Hermes does, and reads the card's model, provider and events back from the board's database.
- `docs/upstream.md` records the fence, the plugin guide that still tells a hook to use the terminal tool (item 15), and the dependence on Hermes's Kanban modules (items 12 and 14).
