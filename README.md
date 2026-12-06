# conveyor

Skill packs such as pstack teach an agent how to work in a session with you. conveyor runs that work through the [Hermes Agent](https://github.com/NousResearch/hermes-agent) Kanban, where no human is in the session.

Version 0.1 contains:

- Three skills written for Kanban workers: `worker-contract`, `implement`, and `review`.
- `hermes conveyor doctor`, which checks that each role profile loads its skills.
- A default reviewer. A review request that names no reviewer goes to the profile you chose, where Hermes alone would send it to the profile that implemented the card.
- Optional: a review on a different model than the implementation, and a merge queue that merges an approved pull request with no LLM.

conveyor uses only the public plugin API and the native Kanban tools. It was built and tested against Hermes Agent 0.23.6.

## How the parts fit

A profile is a role. A card is a task.

| Part | Holds |
|---|---|
| Profile | The role skills, in `skills.auto_load`. Tools and permissions. |
| Card | The brief in the card body. The model and the provider, in the card's native fields. |
| Plugin | The skills, the doctor check, the default reviewer, the review model, and the merge queue. |

One card goes through both roles. The implementer profile works the card and calls `kanban_request_review`. Hermes moves the card to the reviewer profile, and the reviewer approves with `kanban_complete` or returns the card with `kanban_request_changes`.

The role lives in the profile, not on the card. Hermes passes a card's `skills` to every run on that card, the review run included, so a card that listed `implement` would give the implementer's instructions to its own reviewer.

## Set up two role profiles

Hermes loads a user plugin from the plugins directory of the profile that runs it. Install conveyor in each role profile.

1. Create the profiles. This example clones your active profile, so the new profiles keep its model login.

	```bash
	hermes profile create implementer --clone
	hermes profile create reviewer --clone
	```

2. Put the plugin in each profile and enable it. From a local checkout of this repository:

	```bash
	for profile in implementer reviewer; do
		mkdir -p ~/.hermes/profiles/$profile/plugins
		ln -s "$PWD" ~/.hermes/profiles/$profile/plugins/conveyor
		hermes -p $profile plugins enable conveyor
	done
	```

3. Give each profile its role. In `~/.hermes/profiles/implementer/config.yaml`:

	```yaml
	skills:
	  auto_load:
	    - conveyor:worker-contract
	    - conveyor:implement
	```

	In `~/.hermes/profiles/reviewer/config.yaml`, list `conveyor:worker-contract` and `conveyor:review`.

4. Name the reviewers in the implementer profile, in review order. One entry is one reviewer. More entries make a chain, see [docs/review-chain.md](docs/review-chain.md).

	```bash
	hermes -p implementer config set plugins.entries.conveyor.settings.review_chain '[reviewer]'
	```

5. In the config of the profile that runs your dispatcher, add both profiles to `kanban.dispatch_profiles` and set `kanban.review_dispatch: true`.

6. Check the result.

	```bash
	hermes -p implementer conveyor doctor implementer reviewer
	```

	```text
	OK   implementer (implement)
	OK   reviewer (review)
	```

## Write a card

The card body is the brief. A worker cannot ask you a question, so the brief has to answer it.

```text
GOAL        apply_discount rejects a percent outside the range 0 to 100.
SCOPE       pricing.py and tests/test_pricing.py. No other file.
ACCEPTANCE
- apply_discount(200, 101) raises ValueError.
- apply_discount(200, -1) raises ValueError.
- apply_discount(200, 25) still returns 150.
VERIFY      python3 -m unittest discover -s tests -v
CONTEXT     Bug report: a 150 percent coupon produced a negative price. The base branch is main.
```

| Field | Required | Meaning |
|---|---|---|
| `GOAL` | Yes | The outcome, in one sentence. |
| `ACCEPTANCE` | Yes | Checkable criteria, one per line. |
| `VERIFY` | Yes, unless the repository's `AGENTS.md` names a verification command | Exact commands that prove the work. |
| `SCOPE` | No | Paths the worker may write. |
| `CONTEXT` | No | Pointers to files, pull requests, and parent cards. |
| `REVIEWER` | No | The profile that reviews this card. Overrides the default reviewer. |
| `FORBIDDEN` | No | Bans for this card. |

A worker blocks a card whose brief has no `GOAL` or no `ACCEPTANCE`.

Create the card with the native command. The model is a field of the card, so one profile can run different models on different cards. The card also has a reasoning effort field, but no `hermes kanban` command or Kanban tool sets it after the card exists, so conveyor does not manage it.

```bash
hermes kanban create "Reject discounts outside 0 to 100" \
	--body-file brief.md --assignee implementer \
	--workspace "worktree:/path/to/repo" --branch card/discount-guard \
	--model <model> --provider <provider>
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
| `acceptance` | Implementer | One line per criterion, with the test or command that satisfies it. |
| `not_verified` | Both | Each thing the worker could not check, with the reason. |
| `review_outcome`, `approved_head_sha` | Reviewer | The verdict and the commit the reviewer approved. |

## Doctor findings

`hermes conveyor doctor [profile ...] [--json]` checks the profiles you name. With no names, it checks each profile whose `skills.auto_load` names a conveyor skill, and each profile in the `review_chain` of one of them. It exits with code 1 when any profile has an error, and when it finds no profile to check. Name your role profiles when you can. A profile that lost its whole `skills.auto_load` and that no implementer names is invisible to the search.

A missing `skills.auto_load` skill does not stop a Hermes worker. The worker starts without the skill and Hermes logs a warning. Doctor reports that case before a card runs.

| Code | Level | Meaning |
|---|---|---|
| `no-config` | error | The profile has no `config.yaml`. |
| `plugin-not-enabled` | error | `conveyor` is not in `plugins.enabled`. |
| `plugin-disabled` | error | `conveyor` is in `plugins.disabled`. |
| `plugin-not-installed` | error | The profile has no `plugins/conveyor` directory that holds both `plugin.yaml` and `__init__.py`. |
| `no-role` | error | `skills.auto_load` names neither role skill. |
| `two-roles` | error | `skills.auto_load` names both role skills. |
| `skill-not-loaded` | error | `skills.auto_load` does not list a required skill. |
| `skill-missing` | error | The installed plugin lacks a required skill. Doctor checks this only when the plugin is installed. |
| `skill-disabled` | error | A required skill is in `skills.disabled`. |
| `not-a-list` | error | `skills.auto_load` or another list key holds a value that is not a YAML list. Hermes ignores such a value. |
| `self-review` | error | An entry of `review_chain` is the implementer profile itself. |
| `reviewer-not-found` | error | An entry of `review_chain` names a profile that has no `config.yaml`. |
| `reviewer-without-role` | error | An entry of `review_chain` names a profile whose one role is not `review`. |
| `reviewer-broken` | error | An entry of `review_chain` names a review profile that has errors of its own. The message lists their codes. |
| `duplicate-reviewer` | error | `review_chain` lists the same profile twice. |
| `no-review-chain` | warning | An implementer profile has no `review_chain`. Doctor checks `review_chain` only on a profile whose one role is `implement`. A `review_chain` that is not a YAML list is reported as `not-a-list`. |

Doctor reads configuration files. It does not start a worker, so it cannot see a skill that fails to load for a reason outside those files.

## The review chain

`review_chain` is a YAML list of reviewer profiles, set in the implementer profile. It replaces the former single-reviewer setting: a list with one entry behaves as that setting did. The hook acts only in a Kanban worker session of a profile that sets `review_chain`. In that session:

- A `kanban_request_review` call with no reviewer goes to the chain's next reviewer, the first one on a new commit.
- A `kanban_request_review` call that names the worker's own profile is refused, with a message that tells the worker what to call instead.
- A call that names another profile passes unchanged, and counts as a chain of that one reviewer.
- A `kanban_request_review` call with no reviewer, when the first entry is the worker's own profile, is refused, with a message that tells the operator to set `plugins.entries.conveyor.settings.review_chain` to start with a different profile.
- A call whose `task_id` names another card than the worker's own (`HERMES_KANBAN_TASK`) passes unchanged.
- When a reviewer that is not the last in the chain completes the card with `review_outcome: "approved"`, conveyor returns the card to its implementer and sends it to the next reviewer, and blocks that completion. The last reviewer's approval completes the card.

A return by any reviewer goes to the implementer. A new `head_sha` at the next handoff starts the chain again at the first reviewer, and the same `head_sha` keeps the approvals already given. To keep a card with one specific reviewer, put `REVIEWER` in the brief. See [docs/review-chain.md](docs/review-chain.md).

## Review on a different model

Set `review_model` (and optionally `review_provider`) in the implementer profile, and conveyor changes the card's model override before `kanban_request_review` commits and puts the implementer's override back before `kanban_request_changes` commits. See [docs/review-model.md](docs/review-model.md).

## Merge queue

When a reviewer completes a card, conveyor can queue a merge request, and `hermes conveyor merge run` merges the pull request at the commit the reviewer approved. It does nothing until a human sets `merge_enabled` and lists the repository in `merge_repos`. See [docs/merge.md](docs/merge.md).

## Upstream notes

[docs/upstream.md](docs/upstream.md) records what conveyor relies on in Hermes Agent and the gaps found while building it.

## Command reference

| Command | Does |
|---|---|
| `hermes conveyor doctor [profile ...] [--json]` | Checks that role profiles load their skills. Exits 1 on an error or when it finds no profile. |
| `hermes conveyor merge run [--dry-run] [--json]` | Processes the pending merge requests. Exits 1 when one is rejected or failed. |
| `hermes conveyor merge status [--json]` | Lists pending, done, and failed merge requests. |

`hermes conveyor` with no subcommand prints a usage line and exits 2.

## What the skills tell a worker to do

The skills are instructions, and a worker acts on them with the tools and permissions of its profile. They tell an implementer to run the `VERIFY` commands, to commit on the card's branch, and to push that branch and open a pull request when the brief or the repository's `AGENTS.md` says that the repository works through pull requests. They tell a reviewer to read and run, and to change no file. No skill tells a worker to merge.

## Limits of version 0.1

- Without `review_model`, the review run uses the card's model.
- conveyor merges only when you turn the merge queue on. Otherwise a reviewer records `approved_head_sha`, and you merge that commit.
- The review chain has not run end to end on a live card. The merge queue checks only the last reviewer's approval. See [docs/review-chain.md](docs/review-chain.md).
- conveyor does not set a card's reasoning effort. No Hermes command or tool changes it after the card is created.
- The review model switch needs `plugins.hook_callback_timeout` at 30 seconds or more. See [docs/review-model.md](docs/review-model.md).
- The merge queue does not check the pull request's base branch, and a short window stays open between its last check and the GitHub call. See [docs/merge.md](docs/merge.md).
- The merge queue was tested live against one private repository on the free GitHub plan: one approved pull request merged, and one whose head moved after approval was refused. The launchd and systemd examples in [docs/merge.md](docs/merge.md) were not run.
- An implementer profile whose `approvals.deny` blocks `git push` cannot open pull requests. The worker blocks the card, as the contract says. Allow pushing the card's branch; Hermes itself refuses an unattended push to `main` or `master`.
- Doctor checks the conveyor skills only. A method skill whose name is wrong is skipped without an error.

## Run the tests

```bash
uv run --no-project --python 3.12 --with pytest --with "ruamel.yaml==0.18.16" python -m pytest tests -q
hermes plugins validate .
```

## Credits and license

conveyor is MIT licensed. Its skills adapt ideas from pstack by Lauren Tan and from Matt Pocock's skills. [NOTICE.md](NOTICE.md) lists what came from where.
