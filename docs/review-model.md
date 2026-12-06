# Review on a different model

conveyor can run a card's review on a different model than the one that implemented it. No model decides this. A hook changes the card's model when the card enters review and puts the implementer's model back when the card is returned.

**Status: not yet run on a live card.** The behaviour below follows from the Hermes source and from unit tests with a fake command runner. Run one card through it before you rely on it.

## Settings

Set both in the **implementer's** profile, in `config.yaml`:

```yaml
plugins:
  entries:
    conveyor:
      settings:
        review_model: gpt-x
        review_provider: openai-codex
```

- `review_model`: the model the review runs on. Empty (the default) turns the feature off.
- `review_provider`: the provider for that model. Optional.

The hook runs in the implementer's worker session, so the implementer's profile is the one that reads these settings. The `kanban_task_completed` and `post_tool_call` hooks must be available in that profile, which means the conveyor plugin is enabled there.

## What happens at each step

1. The implementer calls `kanban_request_review` and it succeeds. The hook reads the card's current override with `hermes kanban show <task> --json`. If no state file exists yet, it saves that override (possibly empty) as the implementer's model. Then it runs `hermes kanban --board <board> set-model <task> <review_model> --provider <review_provider>`.
2. The reviewer's run starts. Hermes reads the card's override when the run is admitted, so the review runs on the review model.
3. The reviewer calls `kanban_request_changes` and it succeeds. The hook runs `set-model` with the saved implementer model and provider, or `set-model <task> none` if the card had no override. The state file stays, because the card will enter review again.
4. A later review request finds the state file, leaves it unchanged, and switches to the review model again.
5. When the card is completed, the hook deletes the state file. The card keeps the review model as its final override. This is harmless: the card is done.

The hook acts only for the worker's own card (a call with no `task_id`, or a `task_id` equal to the worker's own), only in a Kanban worker session, and only when the tool call succeeded.

## When a model change fails

A failed `set-model` or `show` never stops the card. The hook posts one `kanban_comment` on the card that says which change failed, because the review may then run on the implementer's model. Each subprocess has a 20 second timeout. If the comment cannot be posted either, the hook stays silent.

## Requirements and limits

- **The reviewer profile needs credentials for the review provider.** The review run uses the reviewer profile's credentials, not the implementer's.
- **A fallback chain in the reviewer profile can hide missing credentials.** If the reviewer profile lacks credentials for the review provider and has a fallback provider chain configured, Hermes may silently run the review on another provider. Check the card's run to see which model ran.
- **Reasoning effort is not set.** Hermes has no public way to set a card's reasoning effort, so conveyor leaves it alone.
- A card keeps one override for all runs. Any change you make to the card's model by hand while it is in review is overwritten when the card is returned.

## Where the state files are

One file per card, shared by every profile in the Hermes home:

```
<hermes root>/plugin-data/conveyor/cards/<board>--<task_id>.json
```

It holds `{"model": "...", "provider": "..."}`: the implementer's override, with empty strings when the card had none. It exists from the first review request until the card is completed. If a card is archived or deleted without being completed, delete its file by hand.
