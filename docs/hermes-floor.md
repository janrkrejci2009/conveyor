# Hermes floor: conveyor on Hermes v1.0.0

Release under test: the public tag `v1.0.0` of Hermes Agent, commit `2e0157dd930767521e3f9ed1a7f61a7b59a0576d`.

The table lists every Hermes interface conveyor uses, the place in the tag that emits or serves it (`file.py:line` at that commit), and how it is proven:

- `probe:<check>` is an **executed proof**. `acceptance/floor_probe.sh` loads conveyor in the tag, in a throwaway root, and the named check of `acceptance/floor_probe.py` watched conveyor act through that interface.
- `static` is a **static check**. The probe does not drive the interface. The emitter at the pinned commit was read for its keyword fields, its condition and its order against what conveyor reads, and the named unit test proves conveyor's effect with a fake emitter.

| Interface | Emitter at the tag | Proof | What was checked |
|---|---|---|---|
| `pre_tool_call` | `hermes_cli/plugins.py:1308`, called by `tools/calls.py:266` | probe:veto | Inside the reviewer's Kanban policy, `handle_function_call("kanban_request_review")` returned conveyor's block message and the final handler did not run. The handoff and dispatch checks also go through it. |
| `post_tool_call` | `tools/calls.py:131` | probe:handoff | The same handoff went twice through `handle_function_call`, and the handler was entered with no chain file both times. After the handler's refusal, conveyor wrote no chain file and kept the escalation model. After its acceptance, conveyor wrote the card's chain file and cleared the escalation model. |
| `kanban_task_completed` | `hermes_cli/kanban_db.py:2710` | static: `tests/test_plugin.py::test_completion_enqueues_a_merge_only_when_enabled`, `tests/test_escalated_model.py::test_a_completed_card_forgets_its_escalation` | Fired after the completion commits, with `task_id`, `profile_name`, `board` and `run_id`, the fields conveyor reads. |
| `on_kanban_dispatch_tick` | `hermes_cli/kanban_db.py:272`, called by `hermes_cli/kanban_db_dispatch.py:1854` and `:1865` | static: `tests/test_plugin.py::test_a_dispatch_tick_does_nothing_when_merging_is_off_nothing_waits_or_it_is_a_dry_run` | Fired after the dispatch lock is released, with `dry_run`, the field conveyor reads. |
| `kanban_task_claimed` | `hermes_cli/kanban_db.py:2169` | probe:claim | `claim_task` of a card assigned to the implementer delivered the hook to conveyor once, and the override read back from the board was the prepared escalation model. |
| `kanban_task_blocked` | `hermes_cli/kanban_db.py:3178` | static: `tests/test_escalated_model.py::test_a_card_the_implementer_blocks_loses_the_override_until_the_next_claim` | Fired after the block commits, with `task_id` and `board`, the fields conveyor reads. |
| `on_kanban_task_updated` | `hermes_cli/kanban_db.py:227`, called by `set_model_override` at `hermes_cli/kanban_db.py:1480` | static: `tests/test_escalated_model.py::test_an_escalated_card_runs_the_implementer_on_the_new_model_and_every_reviewer_on_its_own` | Fired after a model change commits, with `task_id`, `board` and `changed_fields` naming `model_override`. |
| `on_kanban_worker_spawned` | `hermes_cli/kanban_db.py:205`, called by `hermes_cli/kanban_db_dispatch.py:1985` | static: `tests/test_escalated_model.py::test_a_reviewer_that_spawns_with_an_override_is_reported` | Fired after the worker's PID is stored, with `task_id`, `board` and `assignee`, the fields conveyor reads. |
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

## How the probe runs

```bash
TMPDIR=<a directory outside ~/.hermes> acceptance/floor_probe.sh --hermes-repo <Hermes git clone> v1.0.0
```

1. The script refuses, with exit code 2 and before it creates anything, a tag that is not pinned, a clone that does not exist, a tag whose commit is not the pinned one, a `TMPDIR` inside `~/.hermes`, a `git`, a `uv` or a uv directory (managed Pythons, cache) inside `~/.hermes`, and a local change to `acceptance/floor_probe.sh` or `acceptance/floor_probe.py`. The annotated tag is peeled with `refs/tags/<tag>^{commit}` before the compare. The summary names conveyor's `HEAD` commit, so the probe that runs must be that commit's.
2. It prepares a throwaway root with `mktemp -d` under `TMPDIR`: a uv-managed Python 3.14, a virtual environment on it, a clone of the clone checked out at the pinned commit (with `.git`, so Hermes reads its version from git), Hermes installed in the environment as an editable package, and a copy of conveyor's `HEAD` commit. This is the only step that uses the network. `git` and `uv` run under `env -i` with `HOME` and `TMPDIR` inside the root, `UV_NO_CONFIG=1`, `GIT_CONFIG_GLOBAL=/dev/null` and `GIT_CONFIG_NOSYSTEM=1`: no credential, index, proxy or config of the user's reaches them. The interpreter uv found is checked by its resolved path, inside uv's managed directory and outside `~/.hermes`, before the environment links to it; the environment's `python` must resolve to that same file before it runs. uv keeps its download cache and its managed Pythons in their usual places outside `~/.hermes`.
3. It runs the copy's `acceptance/floor_probe.py` with that Python under `env -i`: `HOME`, `HERMES_HOME`, the XDG homes and `TMPDIR` inside the root, a fake `gh` first on `PATH`, `UV_OFFLINE=1`, and no `HERMES_KANBAN_*` variable. The probe writes a default profile with conveyor enabled and merging off, the role profiles `developer`, `qa-reviewer` and `security-reviewer`, an active board, and a small git repository for the card.
4. The trap removes the root, and only the root, on exit, interrupt and termination.

The summary on stdout carries `tag`, `tag_commit`, `conveyor_commit`, `python`, `runtime` (the `base_version`, the `commit` and the module origin that Hermes reports from inside the probe; the origin is checked with its resolved path and printed relative to the root, as `<root>/hermes`), one `ok` or `fail` per check, and `result`. The script exits 0 only when `result` is `ok`. A `register` check fails when the runtime does not report the tag's version and commit.

Only four final tool handlers are fakes: `kanban_request_review`, `kanban_request_changes`, `kanban_complete` and `terminal`. The fake terminal starts no process; it answers `hermes kanban --board <board> show <card> --json` with the tag's own `show --json`, run in the probe's process. The policy, the dispatcher, the hooks, the plugin manager and the Kanban database are the tag's.
