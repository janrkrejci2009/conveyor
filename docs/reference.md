# Reference

Doctor findings, what conveyor does on your machine, the improvement card, the commands, and what the skills tell a worker to do.

## Doctor findings

`hermes conveyor doctor [profile ...] [--json]` checks the profiles you name. With no names, it checks profiles that auto-load a conveyor skill, enable merging, or set `improvement`, plus the profiles in their `review_chain`. It exits with code 1 when any profile has an error, and when it finds no profile to check. Name your role profiles when you can: a role profile that lost its `skills.auto_load` might no longer be found.

A profile with `merge_enabled: true` or a nonempty `improvement` setting does not need a role skill; the plugin checks still apply. A missing `skills.auto_load` skill does not stop a Hermes worker. The worker starts without the skill and Hermes logs a warning. Doctor reports that case before a card runs.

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
| `improvement-invalida` | warning | An `improvement` field is invalid, the configured board database is missing or unreadable, or the backlog card is not on the board. Each warning names the affected field, not its value. |
| `improvement-card-parado` | warning | A card on the configured board has a key starting with `conveyor:improvement:<board>:` and is `blocked` or in `triage`. Each warning names the card ID, not its title or body. |
| `v31-forma-invalida` | error | `v31` is not a mapping from a piece name to a mode, so every piece is off. |
| `v31-valor-invalido` | error | A piece of `v31` has a value that is not `off`, `shadow` or `on`. The piece counts as on. The message names the piece. |
| `v31-chave-desconhecida` | error | `v31` has a key that is not one of the six pieces. The code ignores it. The message names the key. |
| `familia-desconhecida` | error | `model.default`, an entry of `fallback_providers` or an entry of `auxiliary` of a lineage profile (or the plan reviewer, or the implementer itself) belongs to no family of `families`, or is malformed. The message names the profile. That profile gets no other lineage finding; the other profiles are still checked. |
| `linhagem-familias-diferentes` | error | A lineage profile runs its `model.default` in another family than the implementer's (the implementer's family is the only comparison here). The message names the profile. |
| `fallback-fora-da-familia` | error | `fallback_providers` or `auxiliary` of a lineage profile has a filled entry outside the family of that profile's own `model.default` (not the implementer's: that comparison is `linhagem-familias-diferentes`, so a profile in another family with a fallback in its own family gets only that code). An empty `fallback_providers` and an `auxiliary` entry with an empty, `auto` or `main` provider and an empty model are fine. |
| `plan-reviewer-fora-de-judge` | error | The family of the plan reviewer is not in `judge_families` (an absent list lists none). |
| `plan-reviewer-na-linhagem` | error | The plan reviewer is in the lineage family. |
| `plan-reviewer-nao-definido` | warning | `lineage` is set, and neither `lineage.plan_reviewer` nor the `reviewer` of `plan_review` names a profile. |
| `linhagem-sem-config` | error | A lineage profile, or the plan reviewer, has no `config.yaml`. A name that is not a plain profile name counts as having none. |
| `families-invalida` | error | `families` is not a mapping of names to `providers` and `model_prefixes` lists. It is the only lineage finding then, and it comes before any listed profile is read; a `review_chain` or lineage profile whose `config.yaml` cannot be read does not hide it. |
| `judge-families-invalida` | error | `judge_families` is not a list of names that are keys of `families`. It is the only lineage finding then, and it comes before any listed profile is read; a `review_chain` or lineage profile whose `config.yaml` cannot be read does not hide it. |

Doctor checks `v31` on every profile that has a `config.yaml`, also on the gateway profile that has no role and sets `merge_enabled`. A finding of these three codes names only a piece or a key, never a value.

The `v31` setting (`plugins.entries.conveyor.settings.v31`) gives each guard piece one mode: `off`, `shadow` or `on`. The pieces are `handoff_acceptance_v2`, `handoff_surface`, `criterio_lock`, `merge_guard`, `merge_check_run` and `merge_base_moved`. Every piece is off when `v31` is absent, empty or has no key for it. The value is read after the text is trimmed and lowercased; unquoted `off` and `on` in YAML 1.1 read as `false` and `true` and mean off and on. Any other value (a number, a list, an unknown word) counts as on, because a typo must not switch a guard off, and the doctor reports it. In `shadow` a piece refuses nothing and appends one JSON line with the keys `peca`, `card`, `codigo` and `sha` (never card text) to `<hermes root>/plugin-data/conveyor/v31/shadow.jsonl`, in a folder only the owner can open (0700) and a file only the owner can read (0600). A dry run writes no line, and a write error is swallowed. This version only reads the setting and writes the shadow; no piece refuses anything yet. The manifest also declares `families`, `judge_families` and `lineage` in the manifest; the doctor reads them as they are.

The nine lineage codes come from the `lineage` setting of the implementer profile (`profiles`: the profiles that must run in one model family, and the optional `plan_reviewer`). Only the doctor of the profile whose one role is `implement` emits them, in its own report, also for a listed profile that loads no conveyor skill, such as the Architect; `doctor <another profile>` emits none. The family of the implementer is the lineage family, and a model, provider pair gets its family from `families` the way the plan review does. Without `lineage` the doctor adds no finding. A finding names a profile and a code, never a value of a setting. A `lineage` that is not a mapping with a `profiles` list counts as having no profiles.

Doctor reads configuration files. For a nonempty `improvement` setting it also opens the existing board database read-only, without creating or migrating it. It checks for stuck cards even if another field is invalid. An empty setting, including the default `{}`, does not trigger the check. Doctor does not start a worker, so it cannot see a skill that fails to load for a reason outside the configuration files.

## What conveyor does on your machine

- In a Kanban worker session, on the worker's own card, conveyor's hooks read the card in process before `kanban_request_review`, `kanban_request_changes`, and every `kanban_complete`, to get its brief, its runs, and whether the run is still the active one. They open the board's SQLite file read-only, with a 20 second deadline for each hook call. When the read fails, the hook blocks the worker's call with a message in the form `conveyor: could not read the card (<reason>)`, for example `conveyor: could not read the card (deadline)`; the worker should then repeat the call. On a handoff they also run `git` in the card's workspace, read-only, to compare the Architect's tests commit with the commit handed over.
- When a reviewer that is not the last in a `review_chain` approves, conveyor calls the native `kanban_request_changes` tool through the plugin API to return the card to the implementer, and blocks that approval.
- conveyor keeps state under `<hermes root>/plugin-data/conveyor/`: one chain file per card (`chains/`) and one escalation model per card that got one (`escalations/`), both deleted when the card completes, and merge requests (`merge-queue/`) when the merge queue is on, and `plan-reviews/` (one receipt per completed plan-review round and one slot file per round of a series), which is never deleted, and `mirrors/` (one bare mirror of each repository the queue merges into, at `mirrors/<owner>/<name>.git`, see [The local checkout](merge.md#the-local-checkout)), which is never deleted either. It uses the Hermes root and not `plugin_data_dir`, because `plugin_data_dir` follows the active profile and the implementer and the reviewers are different profiles that must read the same files.
- In a Kanban worker session, `kanban_complete` on the worker's own card by a profile with the implement role and without the review role is blocked: the implementer never completes a card, and the message, which starts `conveyor: the implementer never completes a card`, tells it to call `kanban_request_review`. The hook reads only that profile's `config.yaml`, runs no command and dispatches no tool, and leaves the call to the completion check when the file cannot be read.
- In a Kanban worker session of a profile whose `skills.auto_load` lists `conveyor:implement` or `conveyor:review`, conveyor adds one system prompt section, `conveyor-contract`, after the memory. It holds the `prompt-core` blocks of the worker contract and of the role's skill, and reads that profile's `config.yaml` and those `SKILL.md` files and nothing else ([the contract in the system prompt](cards.md#the-contract-in-the-system-prompt)).
- In a Kanban worker session of a profile with the implement role that sets `plan_review`, the `pre_llm_call` hook reads the worker's own card and the plan-review receipts before each model turn, and blocks the turn when the card has no valid plan review. It writes nothing ([plan review](plan-review.md)).
- The hooks `kanban_task_claimed`, `kanban_task_blocked`, `on_kanban_task_updated` and `on_kanban_worker_spawned` read and write a card's model override through the Hermes Kanban Python API, in the process that fires them, and only for a card that has an escalation model. A failed write is logged, and the next claim or exit repeats it.
- `hermes conveyor doctor` reads the `config.yaml` and the `plugins` directory of every profile under the Hermes home. It changes neither.
- Each merge pass runs, on approved pull requests, `hermes kanban show` and `hermes kanban comment`, `gh pr view`, `gh api` calls that only read the protection of `main` and the checks of the approved commit (`repos/<owner>/<repo>/branches/main`, `rules/branches/main` except for a repository in `merge_unprotected_repos` whose `main` is not protected, `commits/<sha>/check-runs`, `commits/<sha>/status`), `gh pr diff` piped to `gitleaks`, `gh pr merge`, `gh pr view`, and `gh api -X DELETE` to delete the merged branch. For a card with a `TESTS` field it also reads the sha of `main` (`gh api repos/<owner>/<repo>/commits/main`) and fetches the commits by sha into the queue's mirror under `plugin-data/conveyor/mirrors/`, where it proves the tests, before it tries to merge an open pull request; `merge dry-run` and a pull request that is already merged skip the read, the fetch and the proof. After a merge it fetches the base branch into that mirror and from the mirror into the card's checkout, and does a fast-forward only when it is safe. Every local `git` command of the pass (`fetch` into the mirror, and the reads and the fast-forward in the checkout) runs with the minimal environment of `safegit` (no token, no hooks, no fsmonitor), and the checkout's own `origin` and credentials are never used to fetch. The pass is started by the dispatch tick hook, on a thread of the gateway. It does so only when `merge_enabled` is true and the repository is in `merge_repos`, and it uses the `gh` login already on the machine. The `gh` calls and `git fetch` into the mirror are the only network access conveyor makes.
- In a Kanban worker session of a profile with the implement or review role, the `pre_tool_call` hook rewrites each GitHub pull request URL in the body of a kanban_comment into owner/repo#number. The Hermes respawn guard holds a card out of the ready lane for 24 hours after a comment with such a URL, and a worker must not trip it. The hook changes only the `body` of the comment, on any card, runs and writes nothing, and never refuses the call. `metadata.pr` and the other Kanban calls keep the URL.
- The skills tell an implementer to run the `VERIFY` commands, to commit on the card's branch, and to push that branch and open a pull request. Every code card goes through a pull request: conveyor refuses a handoff with `metadata.head_sha` and without `metadata.pr`, in the exact form `https://github.com/<owner>/<repo>/pull/<number>`, a relay included. No skill tells a worker to merge.
- In a Kanban worker session of a profile with the `implement` or `review` role, on the worker's own card and only on the worker's own board, `triage_guard.py` (the `pre_tool_call` hook of `kanban_block`) keeps a repeated block out of `triage`: Hermes sends a card blocked again with the same kind there, and nothing in the factory takes it out. The hook acts only when Hermes' `owned_kanban_task()` names that card. It leaves alone a call the tool refuses (a blank reason, an invalid kind), a card or profile role it cannot read, and a `dependency` block whose parent is still open, which waits in `todo` and is not counted. Without `goal_mode`, the hook changes the call to the first of `needs_input` and `capability` that differs from the stored kind, puts the prefix `conveyor: repeated block:` in the reason, and the tool blocks the card normally. With `goal_mode`, the tool accepts only `dependency` and `needs_input`, so the hook writes the block itself with `capability` through `kanban_db.block_task`, with the worker's run id and a redacted reason, and vetoes the tool call. If that write raises but a re-read shows the card blocked with that kind, the hook vetoes the call as well; otherwise it lets the call go to the tool. The CLI `hermes kanban block` and a profile with no conveyor role still reach `triage` through Hermes' own loop breaker ([upstream item 15](upstream.md#15-a-workers-repeated-kanban_block-sends-its-card-to-triage-which-nothing-in-the-factory-empties)).

## Improvement card

Set `plugins.entries.conveyor.settings.improvement` in the profile that launches the gateway. The default, `{}`, is off. When set, it must contain exactly the required keys below, plus the optional `idle_minutes`:

| Key | Meaning |
|---|---|
| `board` | An existing Kanban board slug. Only a dispatch tick of this board can create the card. |
| `planner` | An existing profile with `config.yaml` that does not have the conveyor `implement` role. |
| `workers` | A nonempty list of existing profiles with `config.yaml`. Along with the planner, these are the profiles whose assigned cards count as factory work. |
| `backlog_card` | The ID of an existing card on that board. The planner reads its items and comments. |
| `idle_minutes` | Optional positive integer, not a boolean. Defaults to `60`. |

An invalid setting leaves the feature off. It does not create missing boards. The check runs in the dispatch tick, not in cron, and skips dry runs and ticks that did not acquire the dispatch lock. It creates the card only when all of the following hold:

- No card assigned to the planner or a worker is `ready`, `running`, `review`, or `scheduled` with a deadline.
- No such `todo` can advance on its own. That means every parent is `done`, `archived`, already able to progress, or itself a `todo` that can advance; a `todo` with no parents also counts. A parent can be assigned to any profile. `blocked`, `triage` and `scheduled` without a deadline cannot advance.
- The merge queue has no pending requests, if `merge_enabled` is on in the gateway profile. With merging off, the queue does not hold up an improvement.
- The factory has recorded activity and at least `idle_minutes` have elapsed since the latest event or run end across cards assigned to the planner or a worker, whichever is newer.
- No card with a key starting `conveyor:improvement:` is open on that board (`done` and `archived` are closed), and no card in any status has today's key, `conveyor:improvement:<board>:<YYYY-MM-DD>`, using the gateway's local calendar date. The title does not identify an improvement card.

The tick checks both key conditions again in the same SQLite write transaction that creates the scratch card for the planner with priority `-1`. A tick failure logs a warning with the error category and does not stop an otherwise eligible merge pass.

After the fixed instructions, `Números dos últimos 7 dias` covers the last 7 x 24 hours for cards assigned to the planner or a listed worker:

- `devoluções`: `changes_requested` events, except reviewer relays whose reason starts with `conveyor: approved by`.
- `bloqueios`: `blocked` events except `initial_status`, `block_loop_detected` events, and `dependency_wait` events with kind `dependency`. The types are `dependency`, `needs_input`, `capability`, `transient`, and `sem tipo` for a missing or unrecognized type.
- `espera antes da 1ª rodada`: median and maximum time from the last event that left the card ready to its first `claimed` event. Only first claims in the window count; the preceding ready event can be older. Ready events are `created` with status `ready`, or `promoted`, `promoted_manual` and `unblocked` with no status to override `ready` or with status `ready`.
- `quedas`: runs with outcome `crashed`, `timed_out`, `stale`, `gave_up`, or `spawn_failed`, dated by `ended_at`.
- `quedas crashed`
- `quedas timed_out (prazo ou limite de iterações)`
- `quedas stale`
- `quedas spawn_failed (falha ao iniciar)`
- `quedas gave_up (sem gatilho registrado)`

The five lines add up to `quedas` and are not additional events. When Hermes records a run as `gave_up` at the failure limit, the run's metadata can hold its original cause in `trigger_outcome`. A cause of `crashed`, `timed_out`, `stale`, or `spawn_failed` counts on that line. Only a run recorded as `gave_up` without a readable `trigger_outcome` (one of those four causes) counts on the last line, which is expected to be zero.

Each count covers all eligible cards. Each line lists at most 5 card IDs, highest count or longest wait first, with ties broken by ascending ID. Durations are shown in whole minutes, discarding fractions. The numbers never include a card's title, body, comments, reasons, or run summaries. If the calculation fails, the card is still created with `Números dos últimos 7 dias: indisponíveis (falha ao calcular).` instead of partial numbers. See [limits](limits.md#improvement-card).

## Command reference

| Command | Does |
|---|---|
| `hermes conveyor doctor [profile ...] [--json]` | Checks that role profiles load their skills. Exits 1 on an error or when it finds no profile. |
| `hermes conveyor merge dry-run [--json]` | Prints what the next merge pass would do. Runs no `gh` and moves no file. |
| `hermes conveyor merge status [--json]` | Lists pending, done, and failed merge requests. |
| `hermes conveyor waits --board <board> [--json]` | Lists open waits and their ages for cards currently blocked or in triage. Reads one board without changing it. |

`hermes conveyor` with no subcommand prints a usage line and exits 2.

### Open waits

`hermes conveyor waits --board <board> [--json]` reads the event history of cards currently in `blocked` or `triage`. It lists waits that have not been released, oldest first, with their age in seconds. An unknown age is shown last as `?` (or `null` in JSON). JSON puts the rows under `esperas`. Neither format includes event payload text. Both formats report three counts:

- `indeterminados`: indeterminate episodes, including older ones in the selected cards' histories, not a count of cards.
- `rejeitados`: event records rejected because they do not identify a card.
- `sem_linha`: distinct cards in the event history with no row to show. For example, a card may have been created blocked or in triage, or moved there from the dashboard without an event that starts a measurable wait.

An empty report succeeds (exit 0). If the requested board cannot be resolved, opened, or read, the command prints only `indisponível` and exits 1, even with `--json`. In a worker, Hermes can resolve a request to the file pinned by `HERMES_KANBAN_DB` regardless of the board name. If the resolved file is that pinned file, the command reads it only when `HERMES_KANBAN_BOARD` matches `--board`; a missing or different board name is unavailable.

When a claim is rejected because a parent is still open, `claim_rejected` does not split out the time spent waiting for the parent in the queue. The derived `liberacao_ate_fim_s` includes that time. `hermes kanban gc` prunes old events only for `done` and `archived` cards (30 days by default). History for completed cards is therefore incomplete; this pruning does not target cards that are currently `blocked` or `triage`.

## What the skills tell a worker to do

The skills are instructions, and a worker acts on them with the tools and permissions of its profile. They tell an implementer to run the `VERIFY` commands, to commit on the card's branch, and to push that branch and open a pull request. Every code card goes through a pull request: conveyor refuses a handoff with `metadata.head_sha` and without `metadata.pr`, in the exact form `https://github.com/<owner>/<repo>/pull/<number>`, a relay included. They tell a reviewer to read and run, and to change no file. No skill tells a worker to merge.
