# Plan review

How conveyor checks the review of a plan before an implementer may start.

## Plan review

Plan review has a reviewer check the briefs of an implementer's cards before the implementer builds them, and the reviewer must run on a model family other than the one that wrote the plan. It is off until you set the key below in an implementer profile.

**How it works.** A round is a card of the reviewer profile. Its body has two fields: `PLAN SERIES` names the series, and `PLAN ROUND` names the round, 1 or 2. In round 1 the series is the round's own id:

```text
PLAN SERIES: t_00000001
PLAN ROUND: 1
```

Round 2 has round 1 among its parents. Its `PLAN SERIES` is round 1's id, it answers the author in an `AUTHOR RESPONSE` field, and it lists the cards it reviewed in a `BRIEFS:` field, with one task id per line on the lines below the field name (no text on the same line as the field name):

```text
PLAN SERIES: t_00000001
PLAN ROUND: 2
AUTHOR RESPONSE: The brief now names the tests commit.
BRIEFS:
t_00000003
```

When the reviewer completes a round, conveyor writes one receipt for it in `<hermes root>/plugin-data/conveyor/plan-reviews/`. A receipt is write-once: conveyor never overwrites it. It holds the round, the verdict, the hash of each brief's body, and the provider and model of each model attempt, which conveyor reads as a model family. The implementer's card carries one line with the two round ids:

```text
PLAN REVIEW: t_00000001 t_00000002
```

**Turn it on.** Set the key in the implementer profile. The command below writes the default profile, so for the implementer put `-p implementer` after `hermes`, as step 5 of [the install steps](install.md#steps) does:

```bash
hermes config set plugins.entries.conveyor.settings.plan_review '{"reviewer": "plan-reviewer", "author_family": "anthropic"}'
```

- `reviewer` is the profile that runs both rounds.
- `author_family` is the family of the model that writes the plan. It must be a name in the `families` setting of the implementer's profile (`{name: {providers: [...], model_prefixes: [...]}}`); without `families`, the names are `anthropic` and `openai`, and a name such as `google` needs an override of `families`. A model belongs to a family when its provider is listed by that family only (exact match) and its name starts with one of that family's prefixes only; anything else has no family and is refused. The rounds must run on a model of another family. An invalid `families` setting refuses the card.
- An absent key changes nothing. An invalid value refuses every card of the profile.
- `hermes conveyor doctor` reads the `plan_review` key of the profile but does not check it: it reports no finding for an invalid value, so the first sign of one is a refused card.

Turn it on only after the cards already in flight for that profile finish. From then on, a card without the `PLAN REVIEW` line and without receipts is barred.

**The promise.** With conveyor loaded, an implementer card of a profile that sets the key, which lacks two receipts that approve its exact body (the hashes match) on a model family other than `author_family`, gets no model turn and no tool in its worker. The claim blocks it back to the Architect, it cannot call `kanban_request_review`, and the merge queue refuses it with the code `plan-review`.

**The Architect's routine.**

- Create round 2 blocked, and release it only after the bodies of the implementer's cards are final.
- `BRIEFS` lists only task ids, one per line, because conveyor stores the hash of each body when the round completes.
- Do not edit the body of an implementer's card after round 2 completes: any edit changes the hash, the card is blocked, and a changed card needs a new series.
