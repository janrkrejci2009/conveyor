# Review on a different model

conveyor can run a card's review on a different model than the one that implemented it. No model decides this. A hook changes the card's model when the card enters review and puts the implementer's model back when the card is returned.

There are two modes, and the `review_model` setting picks one.

- **`review_model` set: one review model.** Every review in the chain runs on that model.
- **`review_model` empty (the default): each reviewer uses its own model.** A card that the implementer pinned to a model keeps that pin for the implementer only. When the card enters review, conveyor clears the pin, so each reviewer profile runs on the model in its own `config.yaml` (`model.default`, with `model.provider`). When the card is returned, conveyor puts the pin back. A card with no pin is left alone, because it already uses each profile's own model.

**Status: run on live cards.** Cards with an empty `review_model` and a two-reviewer chain ran each review on its reviewer profile's own model, different from the implementer's. A card with `review_model` set has run only under unit tests with a fake command runner.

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

Hermes reads a card's model override once, when it admits a run. After `kanban_request_review` commits, the dispatcher may claim the card within seconds, and one `hermes kanban show` takes several seconds. A change made after the commit can lose that race. So conveyor changes the override in the `pre_tool_call` hook, before the tool commits, and uses `post_tool_call` only to undo the change when the tool failed. Hermes allows a `pre_tool_call` callback 30 seconds by default and blocks the tool call when it runs out, so each `hermes kanban` command, which the hook runs through the `terminal` tool, has a 12 second timeout, and one `show` plus one `set-model` stay under it.

Keep `plugins.hook_callback_timeout` at 30 seconds or more. When the callback runs past a shorter timeout, Hermes blocks the handoff while conveyor's `set-model` call is still running. That call can finish late and leave the card on the review model with no review transition. A shorter budget also leaves no time to post the failure comment described below.

## What happens at each step

1. The implementer calls `kanban_request_review`. Before it commits, the hook checks that this is the worker's own card, then runs `hermes kanban show <task> --json` to check that the run is still the card's active run. If it is not, nothing else happens. If no state file exists, the hook reads the card's override from the same output. With `review_model` empty and no override on the card, it stops there: no state file, no `set-model`. Otherwise it writes the state file with the implementer's override (possibly empty) and the review override, which is empty when `review_model` is empty. Then it runs `hermes kanban --board <board> set-model <task> <review_model> --provider <review_provider>`, or `set-model <task> none` when the review override is empty.
2. The tool commits. The reviewer's run is admitted after that, so it runs on the review model.
3. The reviewer calls `kanban_request_changes`. Before it commits, and after the same active-run check, the hook runs `set-model` with the implementer's override from the state file, or `set-model <task> none` if the card had none. It reads no setting, because the reviewer's profile usually has no `review_model`. With no state file it does nothing. The state file stays, because the card will enter review again.
4. A later review request finds the state file and switches to the review override stored in it, after the same active-run check.
5. If a tool call fails, the `post_tool_call` hook undoes step 1 (sets the implementer's override back) or step 3 (sets the review override back), after checking again that the run is still active. A successful call changes nothing there.
6. When the card is completed, the hook deletes the state file. The card keeps its last override. This is harmless: the card is done.

The hook acts only for the worker's own card (a call with no `task_id`, or a `task_id` equal to the worker's own) and only in a Kanban worker session. A model change never decides whether the tool call goes ahead. The review chain check (`review_chain`) runs first: when it refuses the call, no model changes.

## Doctor warning

`hermes conveyor doctor` checks the model of each reviewer against the implementer's. It reports this warning:

- `same-model-review`: the implementer's `model.default` and `model.provider` equal those of a `review_chain` entry while `review_model` is empty (the warning names the entry), or `review_model` equals the implementer's `model.default` (reported once). The review then runs on the model that wrote the code.

## When a model change fails

A failed `set-model`, or a card whose override the hook cannot read, never stops the tool call. The hook posts one `kanban_comment` on the card that says which change failed, because the review may then run on the implementer's model. A failed `show`, or a `show` that says the run is no longer the card's active run, changes nothing and posts nothing: the hook cannot tell that the run is live, so it has no right to touch the card. Each command has a 12 second timeout. If the comment cannot be posted either, the hook stays silent.

## Requirements and limits

- **The reviewer profile needs credentials for the review provider.** The review run uses the reviewer profile's credentials, not the implementer's.
- **A fallback chain in the reviewer profile can hide missing credentials.** If the reviewer profile lacks credentials for the review provider and has a fallback provider chain configured, Hermes may silently run the review on another provider. Check the card's run to see which model ran.
- **Reasoning effort is not set.** No `hermes kanban` command or Kanban tool sets a card's reasoning effort after the card exists, so conveyor leaves it alone.
- **`plugins.hook_callback_timeout` must stay at 30 seconds or more.** See "Why the change happens before the tool call".
- A card keeps one override for all runs. Any change you make to the card's model by hand while it is in review is overwritten when the card is returned.

## Where the state files are

One file per card, shared by every profile in the Hermes home:

```
<hermes root>/plugin-data/conveyor/cards/<board>--<task_id>.json
```

It holds `{"implementer": {"model": "...", "provider": "..."}, "review": {"model": "...", "provider": "..."}}`, with empty strings when the card had no override. A file in the first version's shape (`{"model": ..., "provider": ...}`) is treated as missing. It exists from the first review request until the card is completed. If a card is archived or deleted without being completed, delete its file by hand.
