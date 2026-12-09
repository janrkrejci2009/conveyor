# Changelog

All notable changes to conveyor are listed here, newest first.

## Unreleased

Version 0.1.0 is not published yet, so the manifest keeps it.

- Fixed the review model switch. The hooks ran `hermes kanban set-model` through the `terminal` tool, and Hermes refuses every Kanban write from the children of a worker's terminal, so the card never changed model. The hooks now start `hermes kanban` as a child of the worker's own process, which carries no fence marker, with an 8 second timeout.
- The hooks run `hermes kanban show --json` again after each `set-model`, and count the change only when the card shows the new override.
- A failed or unconfirmed model change, a `show` that fails, and a board or card name that cannot be used now write one warning line to the log (a category, never an id or a model name) and post the existing comment on the card. A stale run stays silent.
- The hooks do nothing in a `delegate_task` child (`ctx.in_delegated_child()`).
- A review state with a provider and no model is never written to the card.
- `acceptance/check_model_hook.py`, run by `acceptance/fresh_install.sh`, checks on the installed Hermes that `set-model` is refused under `HERMES_DELEGATED_CHILD_CONTEXT` and works without it, on a throwaway board.
- `docs/upstream.md` item 15 records the fence and the plugin guide that still tells a hook to use the terminal tool.

## 0.1.0

First version. Not published yet.

- Three skills for Kanban workers with no human in the session: `worker-contract`, `implement`, and `review`.
- `hermes conveyor doctor`, which checks that role profiles load their skills and that a review chain names real review profiles.
- A review chain: an ordered list of reviewer profiles that review the same card. The implementer's handoff pins the chain and the commit, each approval but the last returns the card to the implementer, and the last approval carries a proof of the full chain.
- Review on a different model: `review_model` and `review_provider` set the card's model for the review and put the implementer's model back when a reviewer returns the card.
- A merge queue, off by default: `hermes conveyor merge run` merges an approved pull request at the approved commit after a gitleaks scan, and `hermes conveyor merge status` lists the requests.
- Acceptance scripts in `acceptance/` that check an install and a live card, and a release check, `acceptance/publish_ready.sh`.
