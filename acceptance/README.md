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

`acceptance/fresh_install.sh` follows the steps of `docs/install.md` in a temporary home. It sets `HOME` and `HERMES_HOME` to one temporary directory, so the `~/.hermes/...` paths of `docs/install.md` land there and your real Hermes home is untouched. It removes the directory when it ends. It exits with the code of `hermes conveyor doctor`. When a step of `docs/install.md` cannot be followed as written, it prints that step and exits 1. The first Hermes call in a new home may install Hermes's own dependencies, which takes a minute and needs the network.

`acceptance/publish_ready.sh` runs every release check and exits 0 only when all pass: the test suite, `hermes plugins validate .`, `gitleaks git`, no tracked file with an absolute home path or an e-mail address, and a README whose first paragraph mentions pstack. The home path and e-mail checks scan tracked files only, so commit first.

## Hermes floor probe

`acceptance/floor_probe.sh --hermes-repo <Hermes git clone> v1.0.0` proves that conveyor's `HEAD` commit loads and acts in the pinned Hermes release, with no model, no gateway and no credential. It clones the tag at its pinned commit into a throwaway root under `TMPDIR`, installs it in a Python 3.14 environment that uv manages (the only step that uses the network, run under `env -i` with no credential and no git or uv config of the user's; the install reads only the tag's `[tool.uv]`), runs the `HEAD` copy of `acceptance/floor_probe.py` offline under `env -i` with every home inside that root, prints one JSON summary, and removes the root. Point `TMPDIR` outside `~/.hermes`: the script refuses a `TMPDIR` inside it. `docs/hermes-floor.md` lists each Hermes interface conveyor uses and the check that proves it.

| Exit code | Meaning |
|---|---|
| 0 | Every check is `ok`. |
| 1 | A check failed, or a step stopped the probe; the summary says which. |
| 2 | Refused before anything was created: a tag that is not pinned, a missing clone, a tag at another commit, a `TMPDIR`, `git`, `uv` or uv directory inside `~/.hermes`, a system uv config, or a local change to either half of the probe. |

`tests/test_hermes_floor_live.py` runs the probe when `CONVEYOR_HERMES_REPO` names a Hermes clone with the tag.

## smoke.sh

```bash
bash acceptance/smoke.sh [--out <absolute path of a new file>]
```

`smoke.sh` is the standard check for a conveyor change. In a Hermes home that lives in one temporary directory, it clones the checkout's commit, runs `hermes plugins validate`, creates three synthetic profiles (`developer`, `qa-reviewer`, `security-reviewer`), loads the commit as the plugin of each, runs `hermes conveyor doctor` on the three, and creates a card on a throwaway board. It then checks with `hermes kanban dispatch --dry-run` that the dispatcher would start that card for `developer`. The real Hermes home, profiles and boards are not written, and no model, credential or gateway is used.

It refuses to start (exit 2) when the checkout has uncommitted changes, when `--out` is empty or not a new absolute path, or when the Hermes install tree holds a dotenv file (Hermes would load it). It needs `git`, `jq` and `hermes` on `PATH`. A new Hermes home has no Python environment, so the first call is `hermes pm repair` inside the temporary directory: it needs the network, a few hundred MB and a few minutes (the repair failing makes the script exit 2). Nothing is linked or copied from the real Hermes home.

stdout is a safe summary only: `sha:`, `hermes:`, one `step <name>: <code>` line per step (`validate`, `profiles`, `install`, `revision`, `doctor`, `board`, `card`, `dispatch`), `roles:`, `card:` and a last line, `SMOKE OK` or `SMOKE FAIL at <step>`. Raw command output goes to a log inside the temporary directory, which is deleted. With `--out`, the same text is written to a new file (mode 600). The verdict is printed only after the temporary directory is confirmed gone: a cleanup that fails gives `SMOKE FAIL at cleanup`. The exit code is 0 on success, 1 when a step or the cleanup fails, 2 when a pre-check refuses, and 129, 130 or 143 when the script is stopped by HUP, INT or TERM (the running step and every process it started are stopped, with a bounded escalation to KILL, and the temporary directory is deleted).

**This is not a security boundary.** It runs only a trusted checkout of the factory and trusts the `hermes`, `git` and `jq` on `PATH`. The clean environment it gives Hermes keeps accidents out; it does not contain hostile code. `tests/test_smoke.py` tests the script against a fake `hermes`.

## Tests

`tests/test_acceptance.py` tests the decisions of `check_live.py` on cards shaped like real `hermes kanban show --json` output. The two-reviewer fixture follows `docs/review-chain.md`. A live card went through two reviewers on three different models, with a return by the second reviewer, a relay at the same commit, and a merge at the approved commit, and `chain` and `merge` pass on it.
