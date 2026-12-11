# Hermes floor: conveyor on Hermes v1.0.0

Release under test: the public tag `v1.0.0` of Hermes Agent, commit `2e0157dd930767521e3f9ed1a7f61a7b59a0576d`.

The table lists every Hermes interface conveyor uses, the place in the tag that emits or serves it (`file.py:line` at that commit), and how it is proven:

- `probe:<check>` is an **executed proof**. `acceptance/floor_probe.sh` loads conveyor in the tag, in a throwaway root, and the named check of `acceptance/floor_probe.py` watched conveyor act through that interface.
- `static` is a **static check**. The probe does not drive the interface. The emitter at the pinned commit was read for its keyword fields, its condition and its order against what conveyor reads, and the named unit test proves conveyor's effect with a fake emitter.

| Interface | Emitter at the tag | Proof | What was checked |
|---|---|---|---|
| `pre_tool_call` | `hermes_cli/plugins.py:1308`, called by `tools/calls.py:266` | probe:veto | Inside the reviewer's Kanban policy, `handle_function_call("kanban_request_review")` returned conveyor's block message and the final handler did not run. A `kanban_comment` with a pull request URL reached the final handler rewritten to `owner/repo#number`, and the tag's respawn guard regex does not match the rewritten comment. The handoff and dispatch checks also go through it; the handoff check proves the same rewritten comment inside the implementer's policy. |
| `post_tool_call` | `tools/calls.py:131` | probe:handoff | The same handoff went twice through `handle_function_call`, and the handler was entered with no chain file both times. After the handler's refusal, conveyor wrote no chain file and kept the escalation model. After its acceptance, conveyor wrote the card's chain file and cleared the escalation model. |
| `kanban_task_completed` | `hermes_cli/kanban_db.py:2710` | static: `tests/test_plugin.py::test_completion_enqueues_a_merge_only_when_enabled`, `tests/test_escalated_model.py::test_a_completed_card_forgets_its_escalation` | Fired after the completion commits, with `task_id`, `profile_name`, `board` and `run_id`, the fields conveyor reads. |
| `on_kanban_dispatch_tick` | `hermes_cli/kanban_db.py:272`, called by `hermes_cli/kanban_db_dispatch.py:1854` and `:1865` | static: `tests/test_plugin.py::test_a_dispatch_tick_does_nothing_when_merging_is_off_nothing_waits_or_it_is_a_dry_run` | Fired after the dispatch lock is released, with `dry_run`, the field conveyor reads. |
| `kanban_task_claimed` | `hermes_cli/kanban_db.py:2169` | probe:claim | `claim_task` of a card assigned to the implementer delivered the hook to conveyor once, and the override read back from the board was the prepared escalation model. |
| `kanban_task_blocked` | `hermes_cli/kanban_db.py:3178` | static: `tests/test_escalated_model.py::test_a_card_the_implementer_blocks_loses_the_override_until_the_next_claim` | Fired after the block commits, with `task_id` and `board`, the fields conveyor reads. |
| `on_kanban_task_updated` | `hermes_cli/kanban_db.py:227`, called by `set_model_override` at `hermes_cli/kanban_db.py:1480` | static: `tests/test_escalated_model.py::test_an_escalated_card_runs_the_implementer_on_the_new_model_and_every_reviewer_on_its_own` | Fired after a model change commits, with `task_id`, `board` and `changed_fields` naming `model_override`. |
| `on_kanban_worker_spawned` | `hermes_cli/kanban_db.py:205`, called by `hermes_cli/kanban_db_dispatch.py:1985` | static: `tests/test_escalated_model.py::test_a_reviewer_that_spawns_with_an_override_is_reported` | Fired after the worker's PID is stored, with `task_id`, `board` and `assignee`, the fields conveyor reads. |
| `pre_api_request` | `agent/turn_api_request.py:85`, in `_fire_pre_api_request_hook` (`agent/turn_api_request.py:62`), called at `agent/turn_api_request.py:205` | static: `tests/test_plan_review_receipt.py::test_a_failed_attempt_on_another_family_stays_in_the_receipt` | Fired once for each model attempt of a turn, with `provider` and `model`, the fields conveyor reads to keep the attempt in memory for the plan-review receipt. A plugin session fork never fires it; it reaches conveyor through `pre_auxiliary_call`. The hook only observes: Hermes swallows an error in it, so a failure is silent. |
| `pre_auxiliary_call` | `agent/auxiliary_hooks.py:137`, in `_AuxCallHooks.pre` (`agent/auxiliary_hooks.py:124`) | static: `tests/test_plan_review_receipt.py::test_round_one_completion_writes_a_receipt_with_the_attempts` | Fired once for each physical attempt of an auxiliary call (and of a plugin session fork), with `provider` and `model` in the payload, the fields conveyor reads to keep the attempt in memory for the plan-review receipt. The hook only observes: a failing subscriber is logged and never propagated, so a failure is silent. |
| `pre_llm_call` | `agent/turn_context.py:945`, in `_collect_pre_llm_call_context` (`agent/turn_context.py:931`) | static: `tests/test_plan_review_gate.py::test_pre_llm_call_is_registered` | Fired before each model turn. A hook that returns a veto ends the turn with no inference (`PRE_LLM_BLOCK_EXIT_REASON`, `agent/turn_context.py:880`). conveyor uses it to deny the implementer's turn when there is no plan-review receipt. |
| `session_source` | `hermes_cli/plugins_context.py:477`, reading `hermes_cli/plugin_session.py:144` | probe:session_source | `ctx.session_source()` was `kanban` inside the tag's `policy_scope` of a Kanban worker policy and empty outside it. The veto check also saw conveyor let the same call through outside the scope. |
| `dispatch_tool terminal` | `hermes_cli/plugins_context.py:577`, into `tools/registry.py:1014` | probe:dispatch | `ctx.dispatch_tool("terminal")` and conveyor's own `hermes kanban show --json` reads reached the terminal handler, and conveyor's `pre_tool_call` and `post_tool_call` did not run again for them. |
| `dispatch_tool relay` | `hermes_cli/plugins_context.py:577`, into `tools/registry.py:1014` | probe:dispatch | A non-last reviewer's approval made conveyor call `kanban_request_changes` with the relay reason through `ctx.dispatch_tool`; the completion handler did not run. |
| `kanban_db` | `hermes_cli/kanban_db.py:1366` (`get_task`), `hermes_cli/kanban_db.py:1451` (`set_model_override`) | probe:kanban_db | conveyor's escalation module imported the tag's `kanban_db` and read the card on the temporary board by its slug. The claim and handoff checks saw it write and clear the override. |
| `kanban_db_connect` | `hermes_cli/kanban_db_connect.py:737` (`connect`) | probe:kanban_db | `connect(board=<slug>)`, the call conveyor's adapter makes, opened the temporary board's SQLite file under the root, where the claim wrote the card. |
| `claim_task` | `hermes_cli/kanban_db.py:2138` | probe:claim | The claim fired `kanban_task_claimed` after its transaction. |
| `claim_review_task` | `hermes_cli/kanban_db.py:2173` | probe:claim | The card was first claimed from review (a new run with `source_status` review), then conveyor received zero `kanban_task_claimed` deliveries. |
| `get_config` | `hermes_cli/plugins_context.py:80` | probe:handoff | conveyor read `review_chain` from the implementer profile's `plugins.entries.conveyor.settings` and sent the card to its first reviewer. |
| `profile_name` | `hermes_cli/plugins_context.py:215` | probe:veto | The refusal named the reviewer profile the worker ran as. |
| `register_skill` | `hermes_cli/plugins_content.py:32` | probe:register | The three skills resolve as `conveyor:implement`, `conveyor:review` and `conveyor:worker-contract` from the plugin copy. |
| `register_cli_command` | `hermes_cli/plugins_context.py:523` | probe:register | The manager holds the `conveyor` CLI command, owned by the plugin. |
| `register_system_prompt_section` | `hermes_cli/plugins_context.py:865`, rendered by `hermes_cli/plugins_dispatch.py:738` through `hermes_cli/plugins.py:1163`, called at `agent/system_prompt.py:132`; the worker builds its prompt inside `policy_scope` (`agent/managed_worker.py:442`) | probe:prompt_section | Inside the implementer's Kanban policy scope with `HERMES_KANBAN_TASK` set, `ctx.session_source()` was `kanban` and `_frozen_plugin_prompt_sections` returned one `conveyor-contract` section at `after_memory`, with the implementer contract and no reviewer text. With no card in the environment, and outside the policy scope, the section was absent. Hermes calls the content with one read-only mapping that carries `profile_name`. |

## How the probe runs

```bash
TMPDIR=<a directory outside ~/.hermes> acceptance/floor_probe.sh --hermes-repo <Hermes git clone> v1.0.0
```

1. The script refuses, with exit code 2 and before it creates anything, a tag that is not pinned, a clone that does not exist, a tag whose commit is not the pinned one, a `TMPDIR` inside `~/.hermes`, a `git`, a `uv` or a uv directory (managed Pythons, cache) inside `~/.hermes`, a system uv config, and a local change to `acceptance/floor_probe.sh` or `acceptance/floor_probe.py`. The annotated tag is peeled with `refs/tags/<tag>^{commit}` before the compare. The summary names conveyor's `HEAD` commit, so the probe that runs must be that commit's.
2. It prepares a throwaway root with `mktemp -d` under `TMPDIR`: a uv-managed Python 3.14, a virtual environment on it, a clone of the clone checked out at the pinned commit (with `.git`, so Hermes reads its version from git), Hermes installed in the environment as an editable package, and a copy of conveyor's `HEAD` commit. This is the only step that uses the network. `git` and `uv` run under `env -i` with `HOME` and `TMPDIR` inside the root, `GIT_CONFIG_GLOBAL=/dev/null` and `GIT_CONFIG_NOSYSTEM=1`: no credential, index, proxy or config of the user's reaches them. Every uv step runs with `UV_NO_CONFIG=1` except the install, which runs inside the checkout so uv reads the tag's `[tool.uv]` (its dependency overrides) and stops there; the script refuses to start when a system uv config (`/etc/uv/uv.toml`, `/etc/xdg/uv/uv.toml`) exists. The interpreter uv found is checked by its resolved path, inside uv's managed directory and outside `~/.hermes`, before the environment links to it; the environment's `python` must resolve to that same file before it runs. uv keeps its download cache and its managed Pythons in their usual places outside `~/.hermes`.
3. It runs the copy's `acceptance/floor_probe.py` with that Python under `env -i`: `HOME`, `HERMES_HOME`, the XDG homes and `TMPDIR` inside the root, a fake `gh` first on `PATH`, `UV_OFFLINE=1`, and no `HERMES_KANBAN_*` variable. The probe writes a default profile with conveyor enabled and merging off, the role profiles `developer`, `qa-reviewer` and `security-reviewer`, an active board, and a small git repository for the card.
4. The trap removes the root, and only the root, on exit, interrupt and termination.

The summary on stdout carries `tag`, `tag_commit`, `conveyor_commit`, `python`, `runtime` (the `base_version`, the `commit` and the module origin that Hermes reports from inside the probe; the origin is checked with its resolved path and printed relative to the root, as `<root>/hermes`), one `ok` or `fail` per check, and `result`. The script exits 0 only when `result` is `ok`. A `register` check fails when the runtime does not report the tag's version and commit.

Only four final tool handlers are fakes: `kanban_request_review`, `kanban_request_changes`, `kanban_complete` and `terminal`. The fake terminal starts no process; it answers `hermes kanban --board <board> show <card> --json` with the tag's own `show --json`, run in the probe's process. The policy, the dispatcher, the hooks, the plugin manager and the Kanban database are the tag's.

## The release below the floor: v0.23.5 refuses conveyor

conveyor declares `requires_hermes: ">=1.0.0"` in `plugin.yaml` and in `docs/catalog-entry.yaml`. The floor is v1.0.0, the release the table above was checked on. An older Hermes must leave conveyor out, with a diagnostic and with nothing half loaded. The probe proves that on the public tag `v0.23.5`, commit `a428f5344f777ccafe389c79d5b09384abef1437`:

```bash
TMPDIR=<a directory outside ~/.hermes> acceptance/floor_probe.sh --expect-reject --hermes-repo <Hermes git clone> v0.23.5
```

`--expect-reject` may come before or after `--hermes-repo`; given twice it is a usage error (exit code 2). The preparation, the identity of the tag (its pinned commit, and a `runtime.base_version` of `0.23.5` read inside the process, never `unknown`) and every refusal of step 1 are the same as in the normal mode. Then the probe writes a throwaway Hermes home that enables conveyor explicitly in `plugins.enabled`, copies conveyor's `HEAD` commit into its `plugins` directory, and asks the tag's own plugin manager to discover and load it. It passes only when all of this holds:

- `list_plugins()` of the tag lists conveyor once, disabled, with the error `requires hermes >=1.0.0, running 0.23.5`. A conveyor that is missing from the list, or listed with another error, is a fail, not a refusal.
- No conveyor module is in `sys.modules`: the version gate ran before the import. In v0.23.5 the gate is `hermes_fit_error` in `hermes_cli/plugins_loader.py:603-608`, with the message of `requires_hermes_error` in `hermes_cli/plugins_manifest.py:510`, and `list_plugins()` is in `hermes_cli/plugins.py:720-730`.
- The plugin manager holds no hook, no CLI command and no skill of conveyor.

The script exits 0 only when `result` is `ok`, and removes the root as in the normal mode. An error of conveyor that is not the version diagnostic is not copied into the summary; only its length is.

The summary on stdout is one JSON object (`<root>` is the throwaway root; `<conveyor commit>` is conveyor's `HEAD`):

```json
{"mode": "expect-reject", "tag": "v0.23.5", "tag_commit": "a428f5344f777ccafe389c79d5b09384abef1437", "conveyor_commit": "<conveyor commit>", "python": "3.14.9", "runtime": {"base_version": "0.23.5", "commit": "a428f5344f777ccafe389c79d5b09384abef1437", "module_origin": "<root>/hermes"}, "reject": {"enabled_in_config": true, "listed": true, "enabled": false, "error": "requires hermes >=1.0.0, running 0.23.5", "module_imported": false, "registered": {"hooks": [], "cli_commands": [], "skills": []}}, "result": "ok"}
```

A failed run has `"result": "fail"` and a `detail` in `reject` that names the fact that did not hold. Run on `v1.0.0` the mode must fail, because conveyor loads there.
