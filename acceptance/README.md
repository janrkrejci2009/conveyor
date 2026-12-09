# Acceptance checks

These scripts check that conveyor did what it promises on your own install. They read what Hermes and GitHub recorded (card runs, events, session models, pull requests), never conveyor's code paths. They need Python 3.10 or newer, the `hermes` CLI, and `gh` logged in for the merge checks. They use no other package, and they write nothing.

## Live checks

```bash
python3 acceptance/check_live.py chain --board <board> [--card <id>]
python3 acceptance/check_live.py merge --board <board> [--card <id>] [--refused <id>]
python3 acceptance/check_live.py board --board <board>
```

Each prints one line per fact (`ok` or `FAIL`) and stops at the first fact that does not hold.

| Exit code | Meaning |
|---|---|
| 0 | Every fact holds. |
| 1 | A fact does not hold. The last line names it. |
| 2 | There is no card to check, or Hermes or GitHub data could not be read. |

`chain` checks a done card. With no `--card` it takes the newest done card that ran under two or more reviewer profiles. It passes when:

- The implementer never completed or approved the card.
- Two or more distinct reviewers approved the same head commit, and the final run's `approved_head_sha` is that commit.
- The approvals came in review order, each `conveyor: approved by` return naming the next reviewer.
- Every return records the original implementer, and the run after a reviewer's return belongs to the implementer.
- No review run's session model appears among the implementation runs' session models. conveyor reads each model from the `sessions` table of the profile's `state.db`, opened read-only, for the session named in the run's `owner_admitted` event.

`merge` checks that the card's pull request is `MERGED` on GitHub and that the merged head equals the last reviewer's `approved_head_sha`. With no `--card` it takes the newest done card that records a pull request. With `--refused <id>` it also checks that card's pull request is not merged and that `<hermes root>/plugin-data/conveyor/merge-queue/failed/` holds an entry for it with code `head-changed`. The Hermes root is `HERMES_HOME` without a trailing `profiles/<name>`.

`board` is the end-to-end check: the newest done card was created by a person (a `created` event with no `creator_task_id`), went through the chain, and its pull request was merged.

## Install and release checks

`acceptance/fresh_install.sh` follows the README quick start in a temporary home. It sets `HOME` and `HERMES_HOME` to one temporary directory, so the README's `~/.hermes/...` paths land there and your real Hermes home is untouched. It removes the directory when it ends. After the quick start it also runs `acceptance/check_model_hook.py` in the Python of the Hermes install, on a throwaway board (see below). It exits with the code of `hermes conveyor doctor`, or with the code of that check when doctor passes. When a README step cannot be followed as written, it prints that step and exits 1.

`acceptance/check_model_hook.py` runs the model hook of this checkout against the Kanban layer of the installed Hermes. It has to run with the Python that imports `hermes_cli`, so run it as `python3 acceptance/run_in_hermes.py acceptance/check_model_hook.py`: `run_in_hermes.py` asks the `hermes` launcher for the command that starts that Python (`hermes --print-runtime-command`) and runs the script in it. It prints `not run:` and exits 2 when the launcher cannot be asked or answers in a shape it does not know. It refuses to run unless `HERMES_KANBAN_HOME` names a directory of its own, and when `HERMES_KANBAN_DB` or `HERMES_DELEGATED_CHILD_CONTEXT` is set in the process, so that it can never write to the board you work on. It creates a board and a card there, claims the card as a worker would, registers the plugin of this checkout with a context whose `terminal` tool is fenced (its commands carry `HERMES_DELEGATED_CHILD_CONTEXT`, and `hermes kanban set-model` run through it must be refused), and calls the hooks as Hermes does, from a process that has no marker. After each call it reads the card's `model_override`, `provider_override` and `model_override_set` events from the board's database. It checks that: `kanban_request_review` puts the review model and provider on the card; a failed `kanban_request_review` puts the implementer's back; `kanban_request_changes` restores them; an empty `review_model` clears both; a run that is not the card's active run changes nothing and posts nothing; a hook that finds its own process fenced writes nothing and posts one comment; a run that has ended (the card blocked through Hermes) changes nothing; an archived card (archived through Hermes) is not written and gets one comment; and no hook used the terminal tool. Exit code 0 means every check holds, 1 that one does not, and 2 that the checks could not run. The first Hermes call in a new home may install Hermes's own dependencies, which takes a minute and needs the network.

`acceptance/publish_ready.sh` runs every release check and exits 0 only when all pass: the test suite, `hermes plugins validate .`, `gitleaks git`, no tracked file with an absolute home path or an e-mail address, and a README whose first paragraph mentions pstack. The home path and e-mail checks scan tracked files only, so commit first.

## Tests

`tests/test_model_hook_check.py` runs `check_model_hook.py` against a stand-in of Hermes's Kanban layer (`tests/hermes_stub`), and against two broken copies of the hook, which it must fail. It also runs `run_in_hermes.py` against a `hermes` launcher that prints the command it expects. `tests/test_acceptance.py` tests the decisions of `check_live.py` on cards shaped like real `hermes kanban show --json` output. The two-reviewer fixture follows `docs/review-chain.md`. A live card went through two reviewers on three different models, with a return by the second reviewer, a relay at the same commit, and a merge at the approved commit, and `chain` and `merge` pass on it.
