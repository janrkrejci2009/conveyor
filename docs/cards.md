# Cards

How to write a card, choose a method, and what a handoff carries.

## Write a card

The card body is the brief, and the Architect writes it with the tests. A card is ready only when the brief has every field below, and the implementer blocks the card back to the Architect when one is missing or empty. A worker cannot ask you a question, so the brief has to answer it.

```text
GOAL           apply_discount rejects a percent outside the range 0 to 100.
SCOPE          pricing.py
OUT OF SCOPE   Every other file, and the tests in tests/.
ACCEPTANCE
- apply_discount(200, 101) raises ValueError. Proof: python3 -c "from pricing import apply_discount; apply_discount(200, 101)"; expect a ValueError traceback and exit code 1.
- apply_discount(200, 25) still returns 150. Proof: python3 -c "from pricing import apply_discount; print(apply_discount(200, 25))"; expect 150.
FAKES          None: the function calls no outside service.
TESTS          3f9c2ab the first commit of the branch, with the failing tests
VERIFY         python3 -m unittest discover -s tests -v
CONTEXT        Bug report: a 150 percent coupon produced a negative price. The base branch is main.
```

| Field | Required | Meaning |
|---|---|---|
| `GOAL` | Yes | The outcome, in one sentence. |
| `SCOPE` | Yes | Paths the worker may write. |
| `OUT OF SCOPE` | Yes | Paths and behavior the worker must leave alone. |
| `ACCEPTANCE` | Yes | One criterion per line. Each has its proof: the command to run on this Mac and the result to expect. |
| `FAKES` | Yes | The mock or fake that stands in for each outside dependency (an account, a key, a service), or that building it is part of the card. `None` when there is no dependency. |
| `TESTS` | Yes | The sha of the Architect's commit with the failing acceptance tests: the first commit of the card's branch. |
| `VERIFY` | Yes, unless the repository's `AGENTS.md` names a verification command | Exact commands that prove the work. |
| `CONTEXT` | No | Pointers to files, pull requests, and parent cards. |
| `REVIEWER` | No | The profile that reviews this card. With `review_chain` set, it must be the chain's next reviewer. |
| `FORBIDDEN` | No | Bans for this card. |

The card names no model: each run uses the model of the profile that runs it. The card also has a reasoning effort field, but no `hermes kanban` command or Kanban tool sets it after the card exists, so conveyor does not manage it.

```bash
hermes kanban create "Reject discounts outside 0 to 100" \
	--body-file brief.md --assignee implementer \
	--workspace "worktree:/path/to/repo" --branch card/discount-guard
```

Replace `/path/to/repo` with the absolute path of the repository. Hermes starts a new worktree at that repository's current `HEAD`, not at the base the brief names, so check out the base in the repository first. Without a path, Hermes uses the board's `default_workdir`, and it fails to start the card when the board has none.

## Choosing a method

The conveyor skills are the Kanban contract: how to read the brief, which call ends a run, what evidence to hand off, when to block. The working method is your choice: how to write code, how to test, how to review. A **method skill** is any skill loaded in the same session that is not a conveyor skill. The role skills say that a method skill replaces the default steps it covers, and that the brief, then the repository's `AGENTS.md`, then the method skill, then the conveyor steps decide a conflict.

Load method skills in one of two native Hermes ways. The names below are examples. The pstack plugin's skills (such as `pstack:tdd`) and the skills of Matt Pocock's `mattpocock/skills` repository (such as `tdd`, under the name you installed it with) are candidates. conveyor does not install or test either.

For every run of a profile, add them to its `skills.auto_load`:

```yaml
skills:
  auto_load:
    - conveyor:worker-contract
    - conveyor:implement
    - pstack:tdd
    - pstack:principle-prove-it-works
```

For every run of one card, implementer and reviewer alike, repeat `--skill` when you create it:

```bash
hermes kanban create "Reject discounts outside 0 to 100" \
	--body-file brief.md --assignee implementer \
	--workspace "worktree:/path/to/repo" --branch card/discount-guard \
	--skill pstack:tdd --skill pstack:reflect
```

conveyor does not check method skills, and `hermes conveyor doctor` looks at the conveyor skills only. Hermes treats a card's `--skill` entries in two ways:

- If some entries cannot be loaded and at least one loads, Hermes skips the missing ones and the run continues. It does not stop the run, and the card gives no sign of the skipped skill.
- If every entry is missing or disabled, the run fails with `kanban_skills_unavailable`.

A skill missing from `skills.auto_load` is a separate case: the worker starts without it and Hermes logs a warning.

## What a handoff carries

Both role skills end with a Kanban call whose `metadata` a reader can check again.

| Key | Written by | Content |
|---|---|---|
| `branch`, `base`, `head_sha` | Implementer | The card's branch, its base, and the commit at handoff. |
| `verify` | Both | Each `VERIFY` command the worker ran, with its exit code. |
| `acceptance` | Implementer | One object per `ACCEPTANCE` criterion: `criterion`, `command` (the proof it ran on this Mac), `exit_code`, `output`. |
| `not_verified` | Both | Each thing the worker could not check, with the reason. It never holds an acceptance criterion. |
| `review_outcome`, `approved_head_sha` | Reviewer | The verdict and the commit the reviewer approved. |
