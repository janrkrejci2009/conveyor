# conveyor

conveyor is for people who run Hermes agents on their repositories and want each change delivered with no human in the session. It runs software work through the Hermes Agent Kanban: one card per delivery, written with its tests and its proofs before work starts, reviewed in order by different profiles on different models, and merged at the approved commit when you turn the merge queue on. Each step starts when the one before it ends, from a Kanban event, with no cron. Where pstack teaches one agent how to work inside a session, conveyor runs that work between agents, so a reviewer on a different model can check what the implementer built.

## Quick start

Status: `acceptance/fresh_install.sh` runs steps 2 to 7 and 9 in a throwaway Hermes home on Hermes Agent 0.23.6, and doctor reports no error. Steps 1, 8, 10 and 11, and the three sign-in checks of step 3, need a network, a sign-in, or a live card, so the script skips them. They ran on a signed-in install instead: cards created on the default board went through two reviewers on different models and were merged by the queue, and a commit pushed after approval made the queue refuse the merge.

You need Hermes Agent 1.0.0 or newer (`hermes --version` prints it), the oldest release conveyor has been proven on ([docs/hermes-floor.md](docs/hermes-floor.md) has the proof), a git repository with its base branch checked out, and a default profile signed in to Anthropic (Claude Max with extra usage credits) and to OpenAI Codex (a ChatGPT subscription). `hermes model` signs you in. Commands that take `-p <profile>` act on that profile. The others act on the default profile.

Hermes keeps its files in `"${HERMES_HOME:-$HOME/.hermes}"`: the value of `HERMES_HOME` when you set it, `~/.hermes` when you do not. This README calls that directory the Hermes home. A profile lives in `profiles/<name>` under it. No command below needs the path, because `hermes` finds it. conveyor keeps its state under the Hermes root, which is the Hermes home without a trailing `profiles/<name>`. `<hermes root>` below means that directory.

The first `hermes` command in a new Hermes home prepares Hermes's own dependencies. It needs the network and can take a minute. A command that runs before the preparation is done can stop with a message that tells you to run `hermes pm repair`. Run it, wait for it to finish, then run the command again. A home where `hermes` has already run does not need this.

The example uses one big subscription and one small one. Claude, the big one, runs the implementer and the second reviewer. ChatGPT, the small one, runs the first reviewer, so a model from a different family checks the work first. The second reviewer is Opus rather than a security-focused Sonnet, because conveyor ships no security skill and the last check should use the strongest Claude model you have.

1. Get conveyor and go to the checkout. If you already have a local checkout, skip the clone and `cd` into it.

   ```bash
   git clone https://github.com/janrkrejci2009/conveyor
   cd conveyor
   ```

2. Create the three profiles. `--clone` copies the config, the `.env` file, the skills, the installed plugins, and the `SOUL.md` of the default profile. It also shares the default profile's logins and subscriptions, so the new profiles are signed in when the default profile is, and not signed in when it is not.

   ```bash
   hermes profile create implementer --clone
   hermes profile create reviewer-gpt --clone
   hermes profile create reviewer-opus --clone
   ```

3. Set each profile's provider and model. The card names no model, so each run uses the model of the profile that runs it. Then ask each profile's model for one reply. This chat check is the sign-in check. `hermes conveyor doctor` in step 9 reads configuration files only and never checks sign-in or model access.

   ```bash
   hermes -p implementer config set model.provider anthropic
   hermes -p implementer config set model.default claude-sonnet-5-5
   hermes -p reviewer-gpt config set model.provider openai-codex
   hermes -p reviewer-gpt config set model.default gpt-6.2-sol
   hermes -p reviewer-opus config set model.provider anthropic
   hermes -p reviewer-opus config set model.default claude-opus-5-5
   hermes -p implementer chat -Q -q "Reply with: ok"
   hermes -p reviewer-gpt chat -Q -q "Reply with: ok"
   hermes -p reviewer-opus chat -Q -q "Reply with: ok"
   ```

   Each command prints a short reply that contains `ok`. When one fails or reports a login error, run `hermes -p <profile> model` and sign in to that profile's provider. It asks questions, so run it in a terminal where you can type. Then run the check again. `hermes auth --help` lists the other credential commands, and `hermes -p <profile> auth status <provider>` shows one provider's state.

4. Install conveyor into the three profiles and enable it. `hermes plugins install` accepts a Git URL, and a `file://` URL works too, so this installs a copy of the last commit of your local checkout. Uncommitted edits are not in the copy. After a new commit, run the loop again with `--force` added to the install command. To install the published version instead, use its address: `hermes -p <profile> plugins install https://github.com/janrkrejci2009/conveyor --enable`.

   ```bash
   for profile in implementer reviewer-gpt reviewer-opus; do
     hermes -p $profile plugins install "file://$PWD" --enable
   done
   ```

5. Give each profile its role skills. The implementer loads the implement skill, and each reviewer loads the review skill. All three load the worker contract.

   ```bash
   hermes -p implementer config set skills.auto_load '["conveyor:worker-contract", "conveyor:implement"]'
   hermes -p reviewer-gpt config set skills.auto_load '["conveyor:worker-contract", "conveyor:review"]'
   hermes -p reviewer-opus config set skills.auto_load '["conveyor:worker-contract", "conveyor:review"]'
   ```

6. Name the reviewers in the implementer profile, in review order. The first reviewer gets each new commit. Each approval but the last returns the card to the implementer, whose next handoff goes to the next reviewer. The last approval completes the card. See [docs/review-chain.md](docs/review-chain.md).

   ```bash
   hermes -p implementer config set plugins.entries.conveyor.settings.review_chain '["reviewer-gpt", "reviewer-opus"]'
   ```

7. Tell the dispatcher about the three profiles. Run these in the default profile, because the dispatcher reads that profile's config. `kanban.dispatch_profiles` limits which profiles this home starts, so add any other profile this home runs to the list.

   ```bash
   hermes config set kanban.dispatch_profiles '["implementer", "reviewer-gpt", "reviewer-opus"]'
   hermes config set kanban.review_dispatch true
   ```

8. Start the gateway, which runs the dispatcher. Keep this terminal open, and stop the gateway with Ctrl+C. To run it as a background service instead, use `hermes gateway install` and then `hermes gateway start`, and stop it with `hermes gateway stop`.

   ```bash
   hermes gateway run
   ```

   A working gateway prints the `Hermes Gateway Starting...` box and then waits. A line `No messaging platforms enabled` is a warning you can ignore, because conveyor needs no chat platform. In a second terminal, `hermes gateway status` prints `Gateway is running`. The gateway's built-in dispatcher (`kanban.dispatch_in_gateway`, on by default) looks for ready cards every 60 seconds (`kanban.dispatch_interval_seconds`), so a new card starts within about a minute.

9. Check the setup from the implementer profile. The `conveyor` command exists only in profiles that have the plugin enabled, so the `-p` flag is required. Doctor exits 1 and names the fix for any profile with an error. A pass means the configuration is right. It does not mean the models answer: the chat check in step 3 does that.

   ```bash
   hermes -p implementer conveyor doctor implementer reviewer-gpt reviewer-opus
   ```

   Expected output:

   ```text
   OK   implementer (implement)
   OK   reviewer-gpt (review)
   OK   reviewer-opus (review)
   ```

10. Create the first card. Write the brief to a file, then create the card. Replace the example brief with your own, and replace the path with the absolute path of your repository.

    ```bash
    cat > brief.md <<'EOF'
    GOAL           apply_discount rejects a percent outside the range 0 to 100.
    SCOPE          pricing.py
    OUT OF SCOPE   Every other file, and the tests in tests/.
    ACCEPTANCE
    - apply_discount(200, 101) raises ValueError. Proof: python3 -c "from pricing import apply_discount; apply_discount(200, 101)"; expect a ValueError traceback and exit code 1.
    - apply_discount(200, 25) still returns 150. Proof: python3 -c "from pricing import apply_discount; print(apply_discount(200, 25))"; expect 150.
    FAKES          None: the function calls no outside service.
    TESTS          <sha of the first commit of the branch, which holds the failing tests>
    VERIFY         python3 -m unittest discover -s tests -v
    CONTEXT        A 150 percent coupon produced a negative price. The base branch is main.
    EOF

    hermes kanban create "Reject discounts outside 0 to 100" \
      --body-file brief.md --assignee implementer \
      --workspace "worktree:/absolute/path/to/your/repo" --branch card/discount-guard
    ```

    Hermes creates the worktree and the branch at the repository's current HEAD, not at the base the brief names, so check out the base branch first. Before the card runs, the Architect commits the failing tests in that worktree as the first commit of the branch, and puts that commit's sha in `TESTS`. To use a worktree you already created, pass `--workspace "dir:/absolute/path/to/worktree"` and leave out `--branch`. Follow the card with `hermes kanban list`, and read one card with `hermes kanban show <task_id>`. The card goes to reviewer-gpt first. After it approves, conveyor returns the card to the implementer for a short relay run, which hands it to reviewer-opus. That approving run shows the outcome `changes_requested` on the card, because it is a return; its reason starts with `conveyor: approved by`. The card is done when reviewer-opus approves.

11. Optional: merge approved pull requests. The merge runs on the Kanban dispatch tick of the gateway, so conveyor must be enabled in the profile that launched the gateway (the default profile in this example), and a reviewer's completion queues the request, so the last reviewer needs `merge_enabled` too. Nothing is scheduled. It needs `gh` logged in and `gitleaks` on the `PATH`. `merge_required_checks` names the CI checks that must pass on the approved commit before a merge, and `merge_ci_wait_minutes` (default `60`) is how long a request waits for them to finish. Before you turn the merge on, turn on the protection of `main` on GitHub so that it requires those checks, as GitHub Actions checks, from everyone, administrators included, with no merge queue on `main`. Without that protection the request ends in `ci-not-enforced`, unless the repository is a private one on a free GitHub plan, which cannot protect `main`. List such a repository in `merge_unprotected_repos` (for example `hermes config set plugins.entries.conveyor.settings.merge_unprotected_repos '["acme/shop"]'`, in the profile that launched the gateway), and its request then merges once the listed checks are green on the approved commit, without that protection. [docs/merge.md](docs/merge.md#required-checks-ci) explains the gate, [docs/merge.md](docs/merge.md#unprotected-main) the exception, and [docs/merge.md](docs/merge.md) gives the settings.

    ```bash
    hermes plugins install "file://$PWD" --enable
    hermes config set plugins.entries.conveyor.settings.merge_enabled true
    hermes config set plugins.entries.conveyor.settings.merge_repos '["acme/shop"]'
    hermes config set plugins.entries.conveyor.settings.merge_required_checks '{"acme/shop": ["test", "validate"]}'
    hermes -p reviewer-opus config set plugins.entries.conveyor.settings.merge_enabled true
    ```

    Restart the gateway after the change, so its dispatcher loads the plugin.

## How the parts fit

A profile is a role. A card is a task.

| Part | Holds |
|---|---|
| Profile | The role skills, in `skills.auto_load`. Tools and permissions. |
| Card | The brief in the card body. No model: each run uses its profile's model. |
| Plugin | The skills, the doctor check, the review chain, the handoff checks, the escalation, and the merge queue. |

One card goes through both roles. The implementer profile works the card and calls `kanban_request_review`. Hermes moves the card to the reviewer profile, and the reviewer approves with `kanban_complete` or returns the card with `kanban_request_changes`.

The role lives in the profile, not on the card. Hermes passes a card's `skills` to every run on that card, the review run included, so a card that listed `implement` would give the implementer's instructions to its own reviewer.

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

## From card to merge

Each step starts from an event of the Kanban, never from a timer.

1. The Architect writes the brief and commits the failing tests as the first commit of the branch.
2. The implementer checks the brief, makes the tests pass, and runs each proof on this Mac, with a mock or fake for what it cannot reach. It hands the card over with the proof of every criterion. conveyor refuses the handoff when a proof is missing, when `not_verified` holds an acceptance criterion, or when a file of the Architect's commit changed. A wrong test is not edited: the implementer blocks the card back to the Architect with the reason.
3. Each reviewer runs the same proofs again and checks that the Architect's files are untouched. See [docs/review-chain.md](docs/review-chain.md).
4. The third real return of a card (a return that is not the relay between two reviewers) is not made: the reviewer blocks the card for the Architect, who decides to raise the model or to rewrite the brief, the tests, or the split of the card. To raise the model, the Architect runs `hermes kanban set-model <card> <model> --provider <provider>`, once per card. conveyor keeps that model and applies it to the implementer's rounds only: it sets it when the dispatcher claims the card for an implementer, and clears it when the card leaves the implementer, so every reviewer runs on its own profile's model. The Architect needs conveyor enabled in its profile, so the hook sees the change.
5. When the last reviewer approves, the next dispatch tick merges the pull request, retries a GitHub failure on the tick after, and fast-forwards the local checkout. See [docs/merge.md](docs/merge.md).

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

## Doctor findings

`hermes conveyor doctor [profile ...] [--json]` checks the profiles you name. With no names, it checks each profile whose `skills.auto_load` names a conveyor skill, and each profile in the `review_chain` of one of them. It exits with code 1 when any profile has an error, and when it finds no profile to check. Name your role profiles when you can. A profile that lost its whole `skills.auto_load` and that no implementer names is invisible to the search.

A profile with no role skill passes when its `merge_enabled` is `true`: it is the profile that launched the gateway and only merges. A missing `skills.auto_load` skill does not stop a Hermes worker. The worker starts without the skill and Hermes logs a warning. Doctor reports that case before a card runs.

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
| `same-model-review` | warning | A `review_chain` entry has the implementer's model and provider, so that review runs on the model that implemented the card. |
| `no-review-chain` | warning | An implementer profile has no `review_chain`. Doctor checks `review_chain` only on a profile whose one role is `implement`. A `review_chain` that is not a YAML list is reported as `not-a-list`. |

Doctor reads configuration files. It does not start a worker, so it cannot see a skill that fails to load for a reason outside those files.

## The review chain

`review_chain` is a YAML list of reviewer profiles, set in the implementer profile. The hook acts only in a Kanban worker session. With `review_chain` set, in that session:

- A `kanban_request_review` call with no reviewer goes to the chain's next reviewer, the first one on a new commit.
- A call that names the worker's own profile is refused, with a message that tells the worker what to call instead.
- A call that names another profile than the next reviewer is refused, with a message that names the next reviewer.
- A call with no reviewer, when the first entry is the worker's own profile, is refused, with a message that tells the operator to set `plugins.entries.conveyor.settings.review_chain` to start with a different profile.
- A call whose chain lists the worker's own profile anywhere, or lists one reviewer twice, is refused, with a message that names that entry.
- A call from a profile with the `review` role, from a profile in the chain pinned for the card, or from a profile whose `config.yaml` is missing or cannot be read, is refused.
- A call that hands over the same commit as the last handoff, a relay, must carry `metadata.pr`. A relay without `metadata.pr` is refused, and so is a call that names another pull request than that handoff.
- A call whose `task_id` names another card than the worker's own (`HERMES_KANBAN_TASK`) passes unchanged.
- When a reviewer that is not the last in the chain completes the card with `review_outcome: "approved"`, conveyor returns the card to its implementer and blocks that completion. The implementer's next `kanban_request_review` goes to the next reviewer. The last reviewer's approval completes the card.

When the implementer profile sets no `review_chain`, a call that names a reviewer counts as a chain of that one reviewer.

A return by any reviewer goes to the implementer. A new `head_sha` at the next handoff starts the chain again at the first reviewer, and the same `head_sha` keeps the approvals already given. To keep a card with one specific reviewer, put `REVIEWER` in the brief. See [docs/review-chain.md](docs/review-chain.md).

## Merge queue

When a reviewer completes a card, conveyor queues a merge request. On each Kanban dispatch tick of the gateway, conveyor starts one pass of the queue on a background thread, and the pass merges the pull request at the commit the reviewer approved. A GitHub failure stays queued, and the next tick tries again. It does nothing until a human sets `merge_enabled` and lists the repository in `merge_repos`. The queue also requires the chain proof: the last reviewer's completion must carry `conveyor_chain`, which conveyor adds only to a card that went through a `review_chain` or a named reviewer. A card whose proof does not match the required chain is rejected with `chain-incomplete`. After a merge, conveyor fetches the card's repository and fast-forwards its local base branch when that branch is checked out, clean, and holds no commit of its own. Otherwise it comments on the card why it did not. See [docs/merge.md](docs/merge.md).

The merge goes out only when the checks listed in `merge_required_checks` for the repository passed on the approved commit, and the protection of `main` on GitHub requires them. For example, with `acme/shop` listed as `test` and `validate`, a merge waits for both checks to pass on the approved commit. Checks still pending wait up to `merge_ci_wait_minutes` without using an attempt. The gate ends a request with these codes: `ci-not-configured`, when no checks are listed for the repository; `ci-not-enforced`, when the protection of `main` does not require them from everyone, or a merge queue is on (a repository in `merge_unprotected_repos` with an unprotected `main` never gets this code); `ci-failed`, when one of them is red; `ci-timeout`, when they are still pending after the wait; `ci-query-failed`, when a GitHub read fails and the next tick retries; `wrong-base`, when the pull request targets a branch other than `main`; and `pr-closed`, when it was closed without a merge. The details are in [docs/merge.md](docs/merge.md#required-checks-ci). A private repository on a free plan cannot protect `main`: [docs/merge.md](docs/merge.md#unprotected-main) explains how `merge_unprotected_repos` lets its request merge on green checks without that protection, and `ci_policy` in its `done/` file records it.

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

**Turn it on.** Set the key in the implementer profile. The command below writes the default profile, so for the implementer put `-p implementer` after `hermes`, as step 5 of the quick start does:

```bash
hermes config set plugins.entries.conveyor.settings.plan_review '{"reviewer": "plan-reviewer", "author_family": "anthropic"}'
```

- `reviewer` is the profile that runs both rounds.
- `author_family` is the family of the model that writes the plan: `anthropic`, `openai` or `google`. The rounds must run on a model of another family.
- An absent key changes nothing. An invalid value refuses every card of the profile.

Turn it on only after the cards already in flight for that profile finish. From then on, a card without the `PLAN REVIEW` line and without receipts is barred.

**The promise.** With conveyor loaded, an implementer card of a profile that sets the key, which lacks two receipts that approve its exact body (the hashes match) on a model family other than `author_family`, gets no model turn and no tool in its worker. The claim blocks it back to the Architect, it cannot call `kanban_request_review`, and the merge queue refuses it with the code `plan-review`.

**The Architect's routine.**

- Create round 2 blocked, and release it only after the bodies of the implementer's cards are final.
- `BRIEFS` lists only task ids, one per line, because conveyor stores the hash of each body when the round completes.
- Do not edit the body of an implementer's card after round 2 completes: any edit changes the hash, the card is blocked, and a changed card needs a new series.

## What conveyor does on your machine

- In a Kanban worker session, on the worker's own card, conveyor's hooks read the card in process before `kanban_request_review`, `kanban_request_changes`, and every `kanban_complete`, to get its brief, its runs, and whether the run is still the active one. They open the board's SQLite file read-only, with a 20 second deadline for each hook call. When the read fails, the hook blocks the worker's call with a message in the form `conveyor: could not read the card (<reason>)`, for example `conveyor: could not read the card (deadline)`; the worker should then repeat the call. On a handoff they also run `git` in the card's workspace, read-only, to compare the Architect's tests commit with the commit handed over.
- When a reviewer that is not the last in a `review_chain` approves, conveyor calls the native `kanban_request_changes` tool through the plugin API to return the card to the implementer, and blocks that approval.
- conveyor keeps state under `<hermes root>/plugin-data/conveyor/`: one chain file per card (`chains/`) and one escalation model per card that got one (`escalations/`), both deleted when the card completes, and merge requests (`merge-queue/`) when the merge queue is on, and `plan-reviews/` (one receipt per completed plan-review round and one slot file per round of a series), which is never deleted. It uses the Hermes root and not `plugin_data_dir`, because `plugin_data_dir` follows the active profile and the implementer and the reviewers are different profiles that must read the same files.
- The hooks `kanban_task_claimed`, `kanban_task_blocked`, `on_kanban_task_updated` and `on_kanban_worker_spawned` read and write a card's model override through the Hermes Kanban Python API, in the process that fires them, and only for a card that has an escalation model. A failed write is logged, and the next claim or exit repeats it.
- `hermes conveyor doctor` reads the `config.yaml` and the `plugins` directory of every profile under the Hermes home. It changes neither.
- Each merge pass runs, on approved pull requests, `hermes kanban show` and `hermes kanban comment`, `gh pr view`, `gh api` calls that only read the protection of `main` and the checks of the approved commit (`repos/<owner>/<repo>/branches/main`, `rules/branches/main` except for a repository in `merge_unprotected_repos` whose `main` is not protected, `commits/<sha>/check-runs`, `commits/<sha>/status`), `gh pr diff` piped to `gitleaks`, `gh pr merge`, `gh pr view`, and `gh api -X DELETE` to delete the merged branch, then `git` in the card's checkout (`fetch`, and a fast-forward only when it is safe). The pass is started by the dispatch tick hook, on a thread of the gateway. It does so only when `merge_enabled` is true and the repository is in `merge_repos`, and it uses the `gh` login already on the machine. The `gh` calls and `git fetch` are the only network access conveyor makes.
- In a Kanban worker session of a profile with the implement or review role, the `pre_tool_call` hook rewrites each GitHub pull request URL in the body of a kanban_comment into owner/repo#number. The Hermes respawn guard holds a card out of the ready lane for 24 hours after a comment with such a URL, and a worker must not trip it. The hook changes only the `body` of the comment, on any card, runs and writes nothing, and never refuses the call. `metadata.pr` and the other Kanban calls keep the URL.
- The skills tell an implementer to run the `VERIFY` commands, to commit on the card's branch, and to push that branch and open a pull request when the brief or the repository's `AGENTS.md` says so. No skill tells a worker to merge.

## Upstream notes

[docs/upstream.md](docs/upstream.md) records what conveyor relies on in Hermes Agent and the gaps found while building it.

## Command reference

| Command | Does |
|---|---|
| `hermes conveyor doctor [profile ...] [--json]` | Checks that role profiles load their skills. Exits 1 on an error or when it finds no profile. |
| `hermes conveyor merge dry-run [--json]` | Prints what the next merge pass would do. Runs no `gh` and moves no file. |
| `hermes conveyor merge status [--json]` | Lists pending, done, and failed merge requests. |

`hermes conveyor` with no subcommand prints a usage line and exits 2.

## What the skills tell a worker to do

The skills are instructions, and a worker acts on them with the tools and permissions of its profile. They tell an implementer to run the `VERIFY` commands, to commit on the card's branch, and to push that branch and open a pull request when the brief or the repository's `AGENTS.md` says that the repository works through pull requests. They tell a reviewer to read and run, and to change no file. No skill tells a worker to merge.

## Limits of version 0.1

- conveyor merges only when you turn the merge queue on. Otherwise a reviewer records `approved_head_sha`, and you merge that commit.
- The review chain ran end to end on three live cards with two reviewers each. On the last one, which ran with the required-chain check and the reviewer refusal, the second reviewer returned the card once, the implementer relayed it at the same commit, and the merge queue merged the pull request at the approved commit. The terminal-tool runner, the merge queue's check of each earlier approval's return run and of the merged head, and the refusal of a chain that lists its implementer or a reviewer twice came after that card and have run under tests only. See [docs/review-chain.md](docs/review-chain.md).
- conveyor does not set a card's reasoning effort. No Hermes command or tool changes it after the card is created.
- The hooks need `plugins.hook_callback_timeout` set to 30 seconds or more. Hermes cuts a `pre_tool_call` hook off at that limit, and the 20 second read deadline fits inside it, with room for the `git` commands of the handoff check.
- The escalation model reaches the worker because the worker reads the card from the database after the claim hook. The task object the dispatcher passes to the spawn is older, and only its model check before the spawn uses it. See [docs/upstream.md](docs/upstream.md).
- The merge queue checks the pull request's base branch before and after the merge, but it cannot prevent a merge on another base: that case is detected after the fact (`wrong-base`). A short window also stays open between its last check and the GitHub call. See [docs/merge.md](docs/merge.md).
- The merge queue was tested live against one private repository on the free GitHub plan: one approved pull request merged, and one whose head moved after approval was refused.
- An implementer profile whose `approvals.deny` blocks `git push` cannot open pull requests. The worker blocks the card, as the contract says. Allow pushing the card's branch; Hermes itself refuses an unattended push to `main` or `master`.
- Doctor checks the conveyor skills only. A method skill whose name is wrong is skipped without an error.
- Plan review does not stop a `hermes kanban` command that an operator runs in the CLI (such as `request-review` or `complete`), a direct merge on GitHub, a Hermes where conveyor is not loaded, a hook that Hermes cuts off at `plugins.hook_callback_timeout`, or a direct write to `kanban.db`, to `plugin-data` or to `config.yaml`.

## Run the tests

```bash
uv run --no-project --python 3.12 --with pytest --with "ruamel.yaml==0.18.16" python -m pytest tests -q
hermes plugins validate .
```

The same two commands run in CI. [CHANGELOG.md](CHANGELOG.md) lists what each version changed.

## Credits and license

conveyor is MIT licensed. Its skills adapt ideas from pstack by Lauren Tan and from Matt Pocock's skills. [NOTICE.md](NOTICE.md) lists what came from where.
