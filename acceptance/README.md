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

`acceptance/fresh_install.sh` follows the README quick start in a temporary home. It sets `HOME` and `HERMES_HOME` to one temporary directory, so the README's `~/.hermes/...` paths land there and your real Hermes home is untouched. It removes the directory when it ends. After the quick start it also runs `acceptance/check_model_hook.py` on a throwaway board (see below). It exits with the code of `hermes conveyor doctor`, or with the code of that check when doctor passes. When a README step cannot be followed as written, it prints that step and exits 1.

`acceptance/check_model_hook.py` checks the two facts the model hook relies on, on the installed Hermes. It creates a board and a card under `HERMES_KANBAN_HOME` (the script refuses to run unless that directory is set, and when `HERMES_KANBAN_DB` or `HERMES_DELEGATED_CHILD_CONTEXT` is set, so that it can never write to the board you work on). Then it runs `hermes kanban set-model` three ways: from a child that carries `HERMES_DELEGATED_CHILD_CONTEXT`, as the children of a worker's terminal tool do, which Hermes must refuse; from a child without the marker, as the hook runs it from the worker's process, which must switch the card, and `show` must confirm it; and `set-model <card> none`, which must clear the model and the provider. Exit code 0 means every fact holds, 1 that one does not, and 2 that the check could not run. The first Hermes call in a new home may install Hermes's own dependencies, which takes a minute and needs the network.

`acceptance/publish_ready.sh` runs every release check and exits 0 only when all pass: the test suite, `hermes plugins validate .`, `gitleaks git`, no tracked file with an absolute home path or an e-mail address, and a README whose first paragraph mentions pstack. The home path and e-mail checks scan tracked files only, so commit first.

## Tests

`tests/test_model_hook_check.py` tests the decisions of `check_model_hook.py` against a stand-in for the `hermes kanban` commands. `tests/test_acceptance.py` tests the decisions of `check_live.py` on cards shaped like real `hermes kanban show --json` output. The two-reviewer fixture follows `docs/review-chain.md`. A live card went through two reviewers on three different models, with a return by the second reviewer, a relay at the same commit, and a merge at the approved commit, and `chain` and `merge` pass on it.
