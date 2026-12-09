# Review on a different model

conveyor can run a card's review on a different model than the one that implemented it. No model decides this. A hook changes the card's model when the card enters review and puts the implementer's model back when the card is returned.

There are two modes, and the `review_model` setting picks one.

- **`review_model` set: one review model.** Every review in the chain runs on that model.
- **`review_model` empty (the default): each reviewer uses its own model.** A card that the implementer pinned to a model keeps that pin for the implementer only. When the card enters review, conveyor clears the pin, so each reviewer profile runs on the model in its own `config.yaml` (`model.default`, with `model.provider`). When the card is returned, conveyor puts the pin back. A card with no pin is left alone, because it already uses each profile's own model.

**Status: run on live cards.** Cards with an empty `review_model` and a two-reviewer chain ran each review on its reviewer profile's own model, different from the implementer's. A card with `review_model` set has run only under tests, against a SQLite board behind a stand-in of Hermes's Kanban layer. `acceptance/check_model_hook.py` runs the hook against the Kanban layer of the installed Hermes, and that run is still to be made on a live install.

## Settings

Set both in the implementer's profile, in `config.yaml`:

```yaml
plugins:
  entries:
    conveyor:
      settings:
        review_model: gpt-x
        review_provider: openai-codex
```

- `review_model`: the model every review runs on. Empty (the default) means each reviewer runs on its own profile's model.
- `review_provider`: the provider for that model. Optional. Ignored when `review_model` is empty.

The implementer's profile is the only one that reads these settings. The conveyor plugin must be enabled in the implementer's profile and in the reviewer's profile: the reviewer's profile restores the implementer's model, and it does not need `review_model` for that.

## Why the change happens before the tool call

Hermes reads a card's model override once, when it admits a run. After `kanban_request_review` commits, the dispatcher may claim the card within seconds. A change made after the commit can lose that race. So conveyor changes the override in the `pre_tool_call` hook, before the tool commits, and uses `post_tool_call` only to undo the change when the tool failed. Hermes allows a `pre_tool_call` callback 30 seconds by default and blocks the tool call when it runs out. The hook gives the board 12 seconds to answer, opening the database included (Hermes's `connect` waits for a lock for up to 120 seconds by default, so the call runs on its own thread). Inside the write transaction, a last gate sits before the commit: a call that has not reached it when the 12 seconds are up is rolled back and writes nothing, no card change, no event and no state file, even if the database answers later. A call that has passed the gate is committing, ends in milliseconds, and gets 5 more seconds. If the commit is still not confirmed after those, the hook reports it and arms the undo with the override the card carried before, so a failed tool call puts it back; a commit that stalls for longer than the tool call itself is the one window left. After the connection is open, each wait for a lock is 1.5 seconds, and Hermes retries the start and the end of a write transaction five times. The comment about a failure waits for the board as long as Hermes does (120 seconds by default), so it is posted from a thread of its own: the hook waits for it 3 seconds at most, and when the board is still busy the comment lands once, later, and the warning line is already in the log. A hook call takes 20 seconds at most, which is inside the 30.

## Why the hook writes the board itself and not through the terminal tool

The hook runs inside the worker's own process and reaches the board's database through the Kanban layer of the installed Hermes: it opens the worker's board with `hermes_cli.kanban_db_connect.connect(board=...)` and writes inside `hermes_cli.kanban_db.write_txn`. It does not use the `terminal` tool and starts no `hermes kanban` command. Hermes starts the children of a worker's terminal tool with `HERMES_DELEGATED_CHILD_CONTEXT` in their environment, and Hermes then refuses every Kanban write they make: `hermes kanban set-model` exits 1 with "delegate_task child contexts cannot mutate Kanban tasks or boards", while `show` still works. The worker's own process has no such marker, so the same write succeeds there. A `delegate_task` child shares that process, so the hook does nothing when `ctx.in_delegated_child()` says it runs for one (a context that cannot answer counts as a child), and the Kanban layer itself refuses the write when the marker is in the process.

Those modules are not a public plugin API (`docs/upstream.md`, items 12 and 15). The hook imports them only when it needs them. A Hermes that moved or changed one of them makes the change fail in the way described under "When a model change fails", and nothing else in conveyor depends on them.

Keep `plugins.hook_callback_timeout` at 30 seconds or more. When the callback runs past a shorter timeout, Hermes blocks the handoff while conveyor's write may still be running. A shorter budget also leaves no time to post the failure comment described below.

## The write

One write transaction (`BEGIN IMMEDIATE`) does all of this, so a run that has lost the card cannot change it:

1. Read the card's `status`, `current_run_id`, `model_override` and `provider_override`. A missing card is a failure.
2. An archived card is a failure, checked first: Hermes archives a running card and ends its run in one transaction, so an archived card has no active run and would otherwise look like a run that ended. If `current_run_id` is not the worker's `HERMES_KANBAN_RUN_ID`, stop: the run is stale or has ended. Nothing is written, no state file is stored, and no comment is posted.
3. A provider without a model is a failure (`_validate_model_override`). A card that already carries the target is left alone: no write, no event, no state file.
4. `UPDATE tasks SET model_override = ?, provider_override = ? WHERE id = ? AND current_run_id = ?`, then the `model_override_set` event, the same one `hermes kanban set-model` records. Clearing the override clears the model and the provider.
5. On the first handoff, the state file is written here, next to its place, after the write and before the commit. When it cannot be written, the transaction rolls back and the card is as it was.
6. The commit. When it fails, the card is as it was, the event is not there and the file is deleted, so no file records a change that did not happen. When it raises after it went through (Hermes checks the file length after a commit), the hook sees that the card carries the target and goes on as written.
7. After the commit, the state file is put in place and Hermes is told that the card was updated (`notify_task_updated`), as `set_model_override` does. When the file cannot be put in place, the card is put back to what it carried and the failure is reported, so the implementer's override is never lost.

Only a write that happened arms the undo, and the undo puts back the override the card carried right before that write, which the transaction read, and not what the state file remembers. A refused, stale or unneeded change leaves the undo unarmed, so a failed tool call after it cannot overwrite an override that the hook never changed.

## What happens at each step

1. The implementer calls `kanban_request_review`. Before it commits, the hook checks that this is the worker's own card, then runs the write above with the review override. If no state file exists, the write stores the implementer's override (possibly empty) and the review override, which is empty when `review_model` is empty. With `review_model` empty and no override on the card, nothing is written and no state file is stored.
2. The tool commits. The reviewer's run is admitted after that, so it runs on the review model.
3. The reviewer calls `kanban_request_changes`. Before it commits, the hook runs the same write with the implementer's override from the state file, or with no override if the card had none. It reads no setting, because the reviewer's profile usually has no `review_model`. With no state file it does nothing. The state file stays, because the card will enter review again.
4. A later review request finds the state file and switches to the review override stored in it, with the same write.
5. If a tool call fails, the `post_tool_call` hook undoes step 1 or step 3 by putting back the override the card carried right before that step, with the same write, so it too changes nothing when the run is no longer the card's active run. A successful call changes nothing there.
6. When the card is completed, the hook deletes the state file. The card keeps its last override. This is harmless: the card is done.

The hook acts only for the worker's own card (a call with no `task_id`, or a `task_id` equal to the worker's own) and only in a Kanban worker session. A model change never decides whether the tool call goes ahead. The review chain check (`review_chain`) runs first: when it refuses the call, no model changes.

## Doctor warning

`hermes conveyor doctor` checks the model of each reviewer against the implementer's. It reports this warning:

- `same-model-review`: the implementer's `model.default` and `model.provider` equal those of a `review_chain` entry while `review_model` is empty (the warning names the entry), or `review_model` equals the implementer's `model.default` (reported once). The review then runs on the model that wrote the code.

## When a model change fails

A Kanban layer that cannot be loaded or that lacks a function the hook calls, a board that cannot be opened (missing, invalid slug, unreadable) or that does not answer within the time limit, a refused write (the fence marker in the hook's own process), an archived or missing card (a card archived by Hermes included), a model or provider that Hermes rejects, a write that fails halfway or a commit that fails (the transaction rolls back and no state file is left), a state file that cannot be stored, and a board or card name that cannot be used never stop the tool call. In each case the hook changes nothing more, writes one warning line to the log, and posts one `kanban_comment` on the card that says which change failed, because the review may then run on the implementer's model. The log line holds a category (for example `the board could not be opened` or `the card is archived`) and never a card id, model name or text from the board. A run that is not the card's active run changes nothing and posts nothing: that is a stale run, not a failure. If the comment cannot be posted either, the hook stays silent. A return that finds no state file does nothing, and a failed undo after a failed tool call posts its own comment.

## Requirements and limits

- **The reviewer profile needs credentials for the review provider.** The review run uses the reviewer profile's credentials, not the implementer's.
- **A fallback chain in the reviewer profile can hide missing credentials.** If the reviewer profile lacks credentials for the review provider and has a fallback provider chain configured, Hermes may silently run the review on another provider. Check the card's run to see which model ran.
- **The comment about a failure waits for the board too.** `kanban_comment` opens the same database with Hermes's own wait for a lock (120 seconds by default), outside conveyor's time limit. On a board that stays locked that long, the comment can arrive after Hermes cut the hook off, and the log line is the only trace in time.
- **Reasoning effort is not set.** No `hermes kanban` command or Kanban tool sets a card's reasoning effort after the card exists, so conveyor leaves it alone.
- **`plugins.hook_callback_timeout` must stay at 30 seconds or more.** See "Why the change happens before the tool call".
- A card keeps one override for all runs. Any change you make to the card's model by hand while it is in review is overwritten when the card is returned.

## Where the state files are

One file per card, shared by every profile in the Hermes home:

```
<hermes root>/plugin-data/conveyor/cards/<board>--<task_id>.json
```

It holds `{"implementer": {"model": "...", "provider": "..."}, "review": {"model": "...", "provider": "..."}}`, with empty strings when the card had no override. A file in the first version's shape (`{"model": ..., "provider": ...}`) is treated as missing. It exists from the first review request until the card is completed. If a card is archived or deleted without being completed, delete its file by hand.
