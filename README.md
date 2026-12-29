# conveyor

conveyor is a Hermes Agent plugin that runs software work through the Hermes Kanban, with no human in the session. Each card is one change: it is written with its failing tests and the proof of every criterion before work starts, built by one agent, reviewed in order by agents on different models, and merged at the approved commit when you turn the merge queue on. Delivery steps start from Kanban events. The optional [improvement card](docs/reference.md#improvement-card) is the time-based exception: the Kanban dispatch tick checks for inactivity, without cron. Where pstack teaches one agent how to work inside a session, conveyor runs that work between agents, so a reviewer on a different model checks what the implementer built.

## Concepts

| Term | Meaning |
|---|---|
| Profile | A Hermes Agent identity with its own model, skills, tools and permissions. In conveyor each one holds a single role, implement or review, through the role skills in its `skills.auto_load`. |
| Card | One task on the Hermes Kanban board, and one delivery. It names no model: each run on it uses the model of the profile that runs it. |
| Brief | The body of a card: the goal, the scope, each acceptance criterion with the command that proves it, and the commit that holds the failing tests. A worker cannot ask a question, so the brief has to answer it. |
| Implementer | The profile that works a card: it makes the failing tests pass, runs every proof, and hands the card over with the evidence. |
| Reviewer | A profile that runs the proofs of a card again, on its own model, changes no file, and approves the commit or returns the card to the implementer. |
| Review chain | The ordered list of reviewers, set in the implementer profile. Each approval but the last sends the card back to the implementer for a relay to the next one; the last approval completes the card. |
| Merge queue | Off until you turn it on. It merges the pull request of a completed card at the commit the last reviewer approved, after a secret scan and once the required CI checks are green. |
| Hermes home | The directory where Hermes keeps its files: `$HERMES_HOME`, or `~/.hermes` when that is not set. Each profile lives in `profiles/<name>` under it. |

## How it works

```mermaid
flowchart LR
    card["Card: brief and failing tests"]
    impl["Implementer"]
    rev1["First reviewer"]
    rev2["Last reviewer"]
    queue["Merge queue"]
    main["main"]
    card --> impl
    impl -->|"handoff to the first reviewer"| rev1
    rev1 -->|"return, or approval to relay"| impl
    impl -->|"relay to the last reviewer"| rev2
    rev2 -->|"return"| impl
    rev2 -->|"approval by the last reviewer"| queue
    queue -->|"green checks, approved commit"| main
```

The implementer hands the card over with the proof of every acceptance criterion, and conveyor refuses a handoff with a missing proof or a changed tests commit.
With the piece `handoff_acceptance_v2` of the `v31` setting on, the handoff needs exactly one proof for each criterion of the v2 ACCEPTANCE section (an indented item and a `- CSV:` line count), and the merge queue refuses a different count ([docs/merge.md](docs/merge.md)); with the piece `handoff_surface` on, the handoff also refuses a change of the frozen test surface (pytest configuration, `conftest.py`, `pyproject.toml` and the other paths of `verificador.manifesto.SUPERFICIE_PADRAO`) that the manifest `.criterio/<card>.json` of the tests commit does not freeze with the same blob; a change that came from main, a clean three-way merge included, is accepted, and a tests commit with no manifest is accepted (in shadow, with the line `sem-manifesto`).
Each reviewer runs the proofs again on its own model. A return sends the card back to the implementer, and a new commit starts the chain again at the first reviewer.
The chain holds as many reviewers as you list; the drawing shows two. A third real return is not made: the card is blocked for whoever wrote the brief, to raise the model or rewrite the card.
[docs/concepts.md](docs/concepts.md) follows a card from the brief to the merge, and [docs/review-chain.md](docs/review-chain.md) covers the chain.

## Requirements

- Hermes Agent 1.0.0 or newer, the oldest release conveyor has been proven on ([docs/hermes-floor.md](docs/hermes-floor.md) has the proof). `hermes --version` prints yours.
- `plugins.hook_callback_timeout` set to 30 seconds or more, so the hooks have time to read the card and run the `git` commands of the handoff check.
- A git repository with its base branch checked out.
- A default profile signed in to two model families, so the first reviewer checks the work on a family other than the implementer's. The example signs in to Anthropic (Claude Max with extra usage credits) and to OpenAI Codex (a ChatGPT subscription) with `hermes model`.
- For the optional merge queue only: `gh` logged in and `gitleaks` on the `PATH`.

## Quick start

1. Get conveyor and go to the checkout.

   ```bash
   git clone https://github.com/janrkrejci2009/conveyor
   cd conveyor
   ```

2. Create the three profiles and give each one its model. The implementer and the last reviewer run on Claude, and the first reviewer runs on GPT, a model from another family.

   ```bash
   hermes profile create implementer --clone
   hermes profile create reviewer-gpt --clone
   hermes profile create reviewer-opus --clone
   hermes -p implementer config set model.provider anthropic
   hermes -p implementer config set model.default claude-sonnet-5-5
   hermes -p reviewer-gpt config set model.provider openai-codex
   hermes -p reviewer-gpt config set model.default gpt-6.2-sol
   hermes -p reviewer-opus config set model.provider anthropic
   hermes -p reviewer-opus config set model.default claude-opus-5-5
   ```

3. Install the plugin in the three profiles, give each one its role skills, and name the reviewers in review order.

   ```bash
   for profile in implementer reviewer-gpt reviewer-opus; do
     hermes -p $profile plugins install "file://$PWD" --enable
   done
   hermes -p implementer config set skills.auto_load '["conveyor:worker-contract", "conveyor:implement"]'
   hermes -p reviewer-gpt config set skills.auto_load '["conveyor:worker-contract", "conveyor:review"]'
   hermes -p reviewer-opus config set skills.auto_load '["conveyor:worker-contract", "conveyor:review"]'
   hermes -p implementer config set plugins.entries.conveyor.settings.review_chain '["reviewer-gpt", "reviewer-opus"]'
   ```

4. Tell the dispatcher about the profiles, then start the gateway, which runs the dispatcher. Keep that terminal open.

   ```bash
   hermes config set kanban.dispatch_profiles '["implementer", "reviewer-gpt", "reviewer-opus"]'
   hermes config set kanban.review_dispatch true
   hermes gateway run
   ```

5. Check the setup. Each profile prints `OK`, or doctor exits 1 and names the fix. Doctor reads configuration files and, when `improvement` is set, opens the existing board database read-only. It does not check sign-in or model access.

   ```bash
   hermes -p implementer conveyor doctor implementer reviewer-gpt reviewer-opus
   ```

6. Create the first card from a brief in `brief.md`. A complete brief, and where its failing tests go, are in step 10 of [docs/install.md](docs/install.md#steps).

   ```bash
   hermes kanban create "Reject discounts outside 0 to 100" \
     --body-file brief.md --assignee implementer \
     --workspace "worktree:/absolute/path/to/your/repo" --branch card/discount-guard
   ```

The full install, with the sign-in check, the output of each step and the optional merge queue, is in [docs/install.md](docs/install.md).

## Status and limits

Version 0.1.0 is the first version and is not published yet. It needs Hermes Agent 1.0.0 or newer. `acceptance/fresh_install.sh` proved install steps 2 to 7 and 9 on Hermes Agent 1.0.0, with doctor reporting no error. Cards on a signed-in install went through two reviewers on different models and were merged by the queue, and a commit pushed after approval made the queue refuse the merge.

conveyor merges only when you set `merge_enabled` and list the repository. Otherwise the last reviewer records `approved_head_sha`, and you merge that commit yourself.

The guard pieces of the `v31` setting are off until you set them. Each one has its test in §13 of the v31 spec:

| Piece | Test |
|---|---|
| `handoff_acceptance_v2` | T15 |
| `handoff_surface` | T26 and T28 |
| `criterio_lock` | no T in §13; turn on after the shadow |
| `merge_guard` | no T in §13; turn on after the shadow |
| `merge_check_run` | T18 |
| `merge_base_moved` | T22 |

Measure in shadow how many cards `base-moved` would refuse before turning it on.

Turn `criterio_lock` on for new cards only: the handoff and the merge queue then read TESTS and ACCEPTANCE from the card's lock in the criterion registry, and a card already in flight has no lock, so the merge queue refuses it as `lock-ausente`.

On your machine:

- It keeps its state in `<hermes root>/plugin-data/conveyor/`, where `<hermes root>` is the Hermes home without a trailing `profiles/<name>`, so every profile reads the same files.
- Its only network access is `gh` and `git fetch`. The `gh` calls use the `gh` login already on the machine. The `git fetch` goes to the merge queue's own bare mirror of the repository (under `plugin-data/conveyor/mirrors/`, never in the checkout); from the mirror to the checkout the base is copied locally, over the `file` transport. Every local `git` command of the queue runs with the minimal environment of `safegit`. [docs/merge.md](docs/merge.md#the-local-checkout) has the details.
- In a worker session, its hooks read the card read-only before each handoff and completion, and refuse the call when the read fails.
- In a worker session of a profile with the `implement` or `review` role, a repeated `kanban_block` on the worker's own card does not send that card to `triage`, where nothing in the factory takes a card out: conveyor blocks it with `needs_input` or `capability` instead. [docs/reference.md](docs/reference.md#what-conveyor-does-on-your-machine) says how.

[docs/reference.md](docs/reference.md#what-conveyor-does-on-your-machine) lists every file, command and hook, and [docs/limits.md](docs/limits.md) lists what version 0.1 does not cover.

## Documentation

- [docs/install.md](docs/install.md): the install, step by step, and what the install script proves.
- [docs/concepts.md](docs/concepts.md): how the parts fit and the path of a card from the brief to the merge.
- [docs/cards.md](docs/cards.md): how to write a card, choose a method, and what a handoff carries.
- [docs/review-chain.md](docs/review-chain.md): the chain of reviewers on one card.
- [docs/merge.md](docs/merge.md): the merge queue, its settings and its codes.
- [docs/plan-review.md](docs/plan-review.md): a reviewer on another model family checks the briefs before they are built.
- [docs/reference.md](docs/reference.md): doctor findings, what conveyor does on your machine, and the commands.
- [docs/limits.md](docs/limits.md): what version 0.1 does not cover.
- [docs/hermes-floor.md](docs/hermes-floor.md): the proof that conveyor runs on Hermes Agent 1.0.0.
- [docs/upstream.md](docs/upstream.md): what conveyor relies on in Hermes Agent, and the gaps found while building it.
- [docs/v31-deteccao-objetivo.md](docs/v31-deteccao-objetivo.md): how many disguised substitutes the objective check catches on a labeled batch, with its false positive and its paraphrase limit.

[acceptance/README.md](acceptance/README.md) describes the scripts that check an install, a live card and a release, and [CHANGELOG.md](CHANGELOG.md) lists what each version changed.

## Run the tests

```bash
uv run --no-project --python 3.12 --with pytest --with "ruamel.yaml==0.18.16" python -m pytest tests -q
hermes plugins validate .
```

The same two commands run in CI.

## Credits and license

conveyor is MIT licensed. Its skills adapt ideas from pstack by Lauren Tan and from Matt Pocock's skills. [NOTICE.md](NOTICE.md) lists what came from where.
