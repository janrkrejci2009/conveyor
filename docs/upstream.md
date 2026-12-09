# Upstream gaps in Hermes Agent for conveyor

This document lists what Hermes Agent does not provide for the conveyor plugin. Each item gives the gap, the evidence, the workaround in conveyor, and the smallest upstream change that would remove the workaround.

## Sources and conventions

- Hermes Agent source: a checkout that `git describe` reports as `canary.20261205T064525Z-v0.23.6-344-gabf1b7d79d`. Evidence paths are relative to the Hermes repository root.
- conveyor: version 0.1.0, branch `upstream-notes`, commit `6fa88a3` before this document was added.
- Issue and pull request states were read with read-only `gh` commands on 2026-12-06.
- Function body ranges were checked with a script over `hermes_cli/kanban_db.py`. Runtime behavior was not executed; items say where a claim rests on code reading alone.

## Items

### 1. Review requests and changes fire no Kanban hook

Gap: No native Kanban hook fires when a card moves to review through `kanban_request_review`, or back to the implementer through `kanban_request_changes`. The generic `pre_tool_call` and `post_tool_call` hooks do fire for both tools, and conveyor uses those two.

- Evidence: the Kanban hook names are listed at `hermes_cli/plugins.py:174` and `:188-189`. The bodies of `request_review` (`hermes_cli/kanban_db.py:3218`) and `request_changes` (`:3367`) contain no call to `_fire_task_hook` or `notify_task_updated`. The card-lifecycle hook calls are at `kanban_db.py:2161` (claim), `:2702` (complete) and `:3170` (block).
- Generic `pre_tool_call` and `post_tool_call` do run for these tool names (`agent/tool_executor.py`, `tools/calls.py:192-196`). They receive the tool name and arguments, not the card transition, and they fire before the tool commits, so conveyor cannot see whether the transition happened.
- Conveyor workaround: `reviewer.py` and the `on_pre_tool_call` hook in `__init__.py` rewrite the reviewer argument of `kanban_request_review` before the handler runs. `stage_model.py` writes the card's model override from the same `pre_tool_call` hook before `kanban_request_review` and `kanban_request_changes` commit, and from `post_tool_call` when the call failed. It writes the board's database from the worker's own process, not through the terminal tool (item 15).
- Smallest upstream change: fire `on_kanban_review_requested` and `on_kanban_changes_requested` after commit, with `task_id`, `run_id`, `implementer`, `reviewer` and `status`.

### 2. `claim_review_task` fires no `kanban_task_claimed`

Gap: A review claim does not fire `kanban_task_claimed`, so observers of claims never see review runs.

- Evidence: `claim_task` fires the hook at `hermes_cli/kanban_db.py:2161`. `claim_review_task` (`:2165-2194`) and `_claim_and_open_run` (`:2083-2129`) contain no hook call. The dispatcher enumerates review rows at `hermes_cli/kanban_db_dispatch.py:2190` (`review_rows`).
- Conveyor workaround: none. conveyor does not observe claims. It uses `pre_tool_call`, `post_tool_call`, and `kanban_task_completed`.
- Smallest upstream change: fire `kanban_task_claimed` from `claim_review_task` too, with a `lane` or `source_status` kwarg so observers can tell a review claim from an implementation claim.

### 3. A review run reuses the card's model override

Gap: The model, provider and reasoning values on the card apply to the review run as well as the implementation run. Only an unpinned card uses the reviewer profile's configuration.

- Evidence: `gateway/session_kanban.py:52` calls `kanban_launch_policy` for every claimed run, with no lane check. `kanban_launch_policy` (`:65-72`) copies `task.model_override`, `task.provider_override` and `task.reasoning_effort` from the card row. `hermes_cli/kanban_worker_preflight.py` `task_model` resolves the profile model only when no override is set.
- The override persists after the review. A later implementer run on the same card uses it too (same code path; `set_model_override` at `hermes_cli/kanban_db.py:1446`).
- Conveyor workaround: `stage_model.py` sets the card's override to `review_model` before `kanban_request_review` commits and restores the implementer's override before `kanban_request_changes` commits. It writes the card's override from the worker's own process, through Hermes's Kanban modules in one transaction that also checks the run (items 12, 14 and 15), because the terminal tool cannot write the board. Do not switch the model by hand while a card is in review, because the restore overwrites the change. See `docs/review-model.md`. Without `review_model`, conveyor clears the card's model and provider override for the review, so each reviewer runs on the model of its own profile.
- Smallest upstream change: a per-lane override, for example a `kanban.review_model` key, read in `kanban_launch_policy` when `_retry_status_for_run` (`hermes_cli/kanban_db.py`, `_retry_status_for_run`) returns `review` (the same test used at `gateway/session_kanban.py:45-47`).
- Related open items: #138109, #128256, #128276.

### 4. No CLI, tool or public API sets reasoning effort after creation

Gap: A card's reasoning effort can be set only at creation through Python code or the dashboard HTTP API. The CLI and the agent tools cannot set it.

- Evidence: `hermes_cli/kanban_parser.py` has no reasoning option for `set-model` (`:253-258`), `create` or `edit`. `tools/kanban_tools_schemas.py` and `tools/kanban_tools.py` have no reasoning field. The setter `set_reasoning_effort` (`hermes_cli/kanban_db.py:1479`) and the creation parameter (`:1124`) have no CLI or tool caller.
- The dashboard HTTP handler is the one caller: `plugins/kanban/dashboard/plugin_api.py:629-630` and `:634-636`. This is a bundled plugin route, not part of `hermes_cli/data/plugin_api.json`.
- Conveyor workaround: none. conveyor does not manage reasoning effort (`README.md`, "Write a card").
- Smallest upstream change: add a `--reasoning` option to `hermes kanban set-model` and `hermes kanban create`, and a matching `reasoning` field in the `kanban_create` tool schema.

### 5. No CLI or tool sets a card's skills after creation

Gap: The skills of an existing card cannot be changed. Skills are fixed when the card is created.

- Evidence: `hermes_cli/kanban_parser.py` defines the `edit` options `--title`, `--body`, `--priority`, `--result` and `--kind` (`:307`) and no skills option. No SQL statement in `hermes_cli/kanban_db.py` updates the `skills` column (search for `skills = ?` returns no match). The agent tool list (`tools/kanban_tools.py:1326-1343`) has no skills setter. Skills are accepted only at creation: `hermes kanban create --skill` (`hermes_cli/kanban.py:371`), `create_task` (`hermes_cli/kanban_db.py:657`) and the `kanban_create` tool (`tools/kanban_tools.py:1170`).
- Conveyor workaround: conveyor keeps the role skills in each profile's `skills.auto_load` and not on the card. `README.md` ("How the parts fit") says the role lives in the profile, so no card needs a skill change.
- Smallest upstream change: a `hermes kanban set-skills <card> <skill>...` command, or a `--skill` option on `edit`, that writes the same `skills` column that `create` writes.

### 6. A reviewer that hands a card to a second reviewer becomes the implementer

Gap: When a review run hands the card to another reviewer, the first reviewer is recorded as the implementer. A later `kanban_request_changes` returns the card to the first reviewer, not to the original implementer.

- Evidence: `request_review` takes the implementer from the profile of the current run (`hermes_cli/kanban_db.py:3289-3296`). Setting `reviewer` assigns the card to that reviewer (`:3299`). `request_changes` (`:3397`) reads the implementer from the latest `review_requested` event. The reviewer run is the current run when it hands off, so its profile is recorded.
- Conveyor workaround: `reviewer.py` blocks a reviewer name that equals the worker's own profile. `chain.py` returns the card to the implementer between reviewers, refuses `kanban_request_review` from a profile with the review role, and pins the required chain in the implementer's handoff run, so the implementer is the only profile that calls `kanban_request_review` (see `docs/review-chain.md`).
- Smallest upstream change: when the current run was opened by `claim_review_task` (`source_status` is `review`), keep the implementer from the latest `review_requested` event, and record the reviewer run's profile only as the reviewer.
- Related open items: #159432, #156724.

### 7. A review request with no reviewer stays on the implementer's profile

Gap: `kanban_request_review` with no reviewer leaves the card assigned to the implementer, so the review run is claimed by the implementer's own profile. Hermes does not check that the reviewer and the implementer differ.

- Evidence: `request_review` sets `reviewer` from the latest changes-requested event only when the caller gave none (`hermes_cli/kanban_db.py:3273-3274`). The assignee is updated only when a reviewer is set (`:3299`). The review claim uses the assignee (`claim_review_task`, `:2165`). No check compares the reviewer with the implementer in `request_review`.
- Conveyor workaround: `reviewer.py` replaces an empty reviewer with the first entry of `review_chain` through a `pre_tool_call` directive (`{"action": "modify", "args": {"reviewer": ...}}`). If that entry equals the worker's profile, the call is blocked. This applies only in worker sessions of profiles that set `review_chain`. `chain.py` then picks the entry for later rounds.
- Smallest upstream change: a configured reviewer used when the caller names none and no changes were requested before, plus a refusal when the chosen reviewer equals the implementer.
- Related open item: #159432.

### 8. Partly missing card skills are dropped without an error

Gap: When some of a card's skills cannot be loaded, the run starts without them and nothing is reported. The run fails only when no card skill loads.

- Evidence: `gateway/session_kanban.py:413-414` raises `kanban_skills_unavailable` only when `missing and not loaded`. The `missing` list returned by `build_preloaded_skills_prompt` (`agent/skill_commands.py:859-884`) is not used for any other purpose. Disabled skills count as missing (`disabled_as_missing=True`).
- Conveyor workaround: `doctor.py` checks the skills named in each profile's `skills.auto_load`. It does not read card skills. conveyor cards carry no skills, so the gap does not reach its roles.
- Smallest upstream change: raise or record an event when any card skill is missing, not only when all are missing, and include the missing names in the card's events.

### 9. A skill in both the card and `skills.auto_load` is injected twice

Gap: A skill named both in the profile's `skills.auto_load` and in the card's `skills` is rendered twice in a Kanban run. The Kanban path does not exclude skills already loaded by `auto_load`.

- Evidence: the card skills are rendered into the first user message at `gateway/session_kanban.py:413`, with no `excluded_loaded_names` argument. The parameter exists (`agent/skill_commands.py:860`, `:865`, `:882`) and the CLI passes it, but not the Kanban path. The `auto_load` block is added to the system prompt by `agent/system_prompt.py:332-350` (`_auto_load_parts`), which skips agents with `skip_context_files` set. The Kanban owner agent is built with `skip_context_files=policy.ignore_rules` (`agent/managed_worker.py:452`), so `auto_load` applies unless the policy sets `ignore_rules`.
- Not executed: the duplicate was derived from these code paths and was not observed in a run.
- Conveyor workaround: conveyor does not list role skills on cards (`README.md`, "How the parts fit"), so the duplicate does not occur for conveyor roles.
- Smallest upstream change: pass the canonical `auto_load` names as `excluded_loaded_names` in `_run_task_turns` (`gateway/session_kanban.py:413`), or skip card skills already present in the system prompt.

### 10. User documentation describes dispatcher flags that the code does not send

Gap: The Kanban user guide says the dispatcher passes `--skills` and `--provider` to the worker. The code passes neither. The owner reads the skills and the provider from the card row.

- Documentation: `website/docs/user-guide/features/kanban.md:667` (`--skills <name>` per skill) and `:683` (`--provider <name>`).
- Code: `_worker_argv` (`hermes_cli/kanban_db_dispatch.py:2471-2474`) returns `[sys.executable, "-m", "hermes_cli.kanban_worker_client"]` with no flags. The RPC call `kanban.run` (`hermes_cli/kanban_worker_client.py:114`) and the parameters built from the environment (`:161`) carry only `board`, `task_id`, `run_id`, `claim_lock` and `db`. The owner reads the skills from the card (`gateway/session_kanban.py:44`) and the model and provider from the card row (`:65-72`).
- The test `tests/hermes_cli/test_kanban_core_functionality.py:681-682` asserts that no `--skills` flag is added.
- Conveyor workaround: conveyor does not use the flags. It sets the model through the card's native fields and the role through the profile.
- Smallest upstream change: correct the two lines in `kanban.md` to say that the owner reads the card's skills, model and provider from the card.

### 11. The plugin guide says plugin skills are not in the system prompt index; the code lists them

Gap: The plugin developer guide says plugin skills are not listed in the system prompt's `<available_skills>` index. The code lists skills of enabled plugins in that index.

- Documentation: `website/docs/developer-guide/plugins/index.md:1452` ("Plugin skills are **not** listed in the system prompt's `<available_skills>` index").
- Code: `agent/prompt_builder.py:1201` (`_plugin_skill_prompt_rows`, whose docstring says it is the "one path into `<available_skills>`"), called at `:1389`. Rows come from `list_plugin_skill_metadata()` for enabled plugins.
- Conveyor workaround: conveyor loads its skills by name through `skills.auto_load` (`README.md`, step 3), so it does not depend on the index either way.
- Smallest upstream change: correct `index.md:1452` to match the code, or, if the documented behavior is wanted, filter plugin rows out of `_plugin_skill_prompt_rows`.

### 12. No Kanban module is in the public plugin API

Gap: No Kanban module or name is in the public plugin API. A plugin that imports Kanban code is outside the public API. The import validator reports such an import as a warning (`hermes_cli/plugin_validate_private_imports.py:1`).

- Evidence: `hermes_cli/data/plugin_api.json` contains no match for `kanban` (case-insensitive). `website/docs/developer-guide/plugins/public-api.md` contains no match either. The bundled dashboard plugin imports `hermes_cli.kanban_db` directly (`plugins/kanban/dashboard/plugin_api.py:31`).
- Conveyor workaround: `stage_model.py` imports `hermes_cli.kanban_db` and `hermes_cli.kanban_db_connect` inside the one class that needs them (`HermesKanban`), when a hook calls it, and uses `connect`, `write_txn`, `get_task`, `list_runs`, `_validate_model_override`, `_append_event` and `notify_task_updated` from them. No other conveyor module imports a Kanban module; the rest uses `register_skill`, `register_hook`, `register_cli_command`, `dispatch_tool`, `get_config`, `session_source`, `in_delegated_child` and `profile_name` from the plugin context, and the `HERMES_KANBAN_TASK`, `HERMES_KANBAN_BOARD` and `HERMES_KANBAN_RUN_ID` environment variables (`__init__.py`). A Hermes that moves or changes one of those names makes a model change fail the way `docs/review-model.md` describes (a log line and one comment on the card, and the tool call goes ahead), and makes the completion check of the review chain refuse the completion and ask for a retry. `hermes plugins validate` warns about the two imports, as the page above says it does for any non-public module.
- Smallest upstream change: publish a small Kanban module (for example `hermes_cli.kanban_api`) with `request_review`, `request_changes`, `set_model_override` and `get_task`, and list it in `hermes_cli/data/plugin_api.json`.

### 13. Review runs force-load the bundled `sdlc-review` skill, with no config key

Gap: Every review run loads the bundled skill `sdlc-review` in addition to the card's skills. The skill name is fixed in code, and no configuration key changes it.

- Evidence: `hermes_cli/kanban_db_dispatch.py:1977-1980` adds `sdlc-review` to the claimed task's skills for the review lane. `gateway/session_kanban.py:45-47` adds it again when `_retry_status_for_run` returns `review`. The only related setting is the on-off switch `kanban.review_dispatch` (`hermes_cli/config_defaults.py:1841`).
- Conveyor workaround: none. conveyor's review role is `conveyor:review` in `skills.auto_load`, and `sdlc-review` is loaded alongside it without a conveyor reference.
- Smallest upstream change: a `kanban.review_skills` list, defaulting to `["sdlc-review"]`, read by both sites.

### 14. No model change is conditional on the active run

Gap: `hermes kanban set-model` and `set_model_override` change a card's override by task id alone. A plugin that must change the model only while its own run is the card's active run cannot ask Hermes for that, and has to do the check and the write itself.

- Evidence: `set_model_override` (`hermes_cli/kanban_db.py:1446`) passes `UPDATE tasks SET model_override = ?, provider_override = ? WHERE id = ?` to `_set_task_override`, with no `current_run_id` condition. `_cmd_set_model` (`hermes_cli/kanban.py:581`) takes no run id. By contrast, `request_review` adds `AND current_run_id = ?` when it gets `expected_run_id`.
- Conveyor workaround: `stage_model.py` does the check and the write in one `write_txn` of the board: it reads `current_run_id`, stops when it is not the worker's `HERMES_KANBAN_RUN_ID`, and writes with `UPDATE tasks SET model_override = ?, provider_override = ? WHERE id = ? AND current_run_id = ?`, then appends the same `model_override_set` event that `set_model_override` appends and calls `notify_task_updated` after the commit. So there is no window between the check and the write. The hook gives that call 12 seconds, opening the database included: a call that has not reached its commit when the time is up is rolled back at a last gate before the commit and writes nothing, even if the database answers later, and a call that is already committing gets 5 more seconds. If the commit is still not confirmed after those, the hook reports it and arms the undo with the override the card carried before, so a failed tool call puts it back; a commit that stalls for longer than the tool call itself is the one window left. The cost is the dependence on the Kanban modules of item 12, and on the table and column names of the board.
- Smallest upstream change: an `expected_run_id` parameter on `set_model_override`, applied as `AND current_run_id = ?` in the same `UPDATE`, and a `--run-id` option on `hermes kanban set-model` that passes it and exits nonzero when no row changed.

### 15. The terminal tool of a worker cannot write the Kanban, and the plugin guide still says to use it

Gap: Hermes runs the children of a worker's `terminal` tool with `HERMES_DELEGATED_CHILD_CONTEXT` in their environment and refuses every Kanban write they make, but the plugin developer guide tells a hook to run `hermes <subcommand>` through `ctx.dispatch_tool("terminal", ...)`. A hook that follows the guide reads a card and cannot change it: `hermes kanban set-model` exits 1 with "delegate_task child contexts cannot mutate Kanban tasks or boards". No plugin API changes a card's model.

- Evidence (Hermes Agent v0.23.6+2657, upstream a15aacf7): `agent/delegation_context.py` (`scrub_kanban_env` removes the worker's identity variables and sets the marker to the fenced board root; `kanban_path_is_fenced`). `hermes_cli/kanban_db_connect.py` (`connect` opens a fenced board with `mode=ro`; `write_txn` calls `_assert_not_delegated_child_mutation`). The guide text is in the developer guide, plugins page, "Act from inside a hook (profile + tools)", read through Context7 (`/websites/hermes-agent_nousresearch_developer-guide`) on 2026-12-09. The same query on that day returned the public plugin API page, which lists the modules a plugin may import and says that `hermes plugins validate` warns, without failing, on any other Hermes module. The installed source read for the change is the checkout above.
- Conveyor workaround: the hooks reach the board's database in the worker's own process, which has no marker, and do nothing in a `delegate_task` child (`ctx.in_delegated_child()`). The Kanban layer itself refuses the write when the marker is in the process (`connect` opens the board read-only, `write_txn` raises `PermissionError`), and the hook then fails the way `docs/review-model.md` describes. `acceptance/check_model_hook.py` runs the hooks against the installed Hermes with a fenced terminal and checks the card's model in its database.
- Smallest upstream change: correct the guide to say that a worker's terminal cannot write the Kanban, and add a `ctx.kanban` call (or the module of item 12) that a hook can use to set a card's model for its own run, so that no hook needs the private modules.

## Not confirmed

None. All fifteen items were confirmed in the cited code. Item 15 was reproduced by the Hermes operator's compatibility audit and is covered by tests against a stand-in of Hermes's Kanban layer; `acceptance/check_model_hook.py` runs it against the installed Hermes and has not been run by the card that fixed it.

## Open upstream items

| Number | State | Title | Matched item |
|---|---|---|---|
| #138109 | OPEN | kanban: review respawn reuses implementer's model_override, defeating cross-provider review with no detection | 3 |
| #128256 | OPEN | [Feature]: kanban.review_routing: route auto-dispatched reviews to a different model/provider than the implementer | 3 |
| #128276 | OPEN | feat(kanban): route dispatched reviews to alternate models | 3 |
| #128751 | OPEN | Kanban: a pinned task's runtime can silently fall back to a different model maker, unrecorded at sign-off | none |
| #146566 | OPEN | feat(web): opt-in ordered fallback chain per capability | none |
| #156724 | OPEN | fix(kanban): cap review round trips so request_changes cannot ping-pong forever | 6 |
| #159432 | OPEN | fix(kanban): never route a review handoff back to its implementer | 6, 7 |
