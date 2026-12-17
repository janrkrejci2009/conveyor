# Merge approved pull requests

When a reviewer completes a card, conveyor can queue a merge request. On each Kanban dispatch tick, code with no LLM merges the pull request at the commit the reviewer approved. A `gh` failure stays queued and the next tick tries again, so nothing is scheduled outside Hermes.

conveyor merges only when a human turned `merge_enabled` on, listed the repository in `merge_repos`, and named the CI checks it must wait for in `merge_required_checks`. The pass runs in the gateway process and needs `gh` already logged in on that machine, and `gitleaks` on the `PATH` unless `merge_secret_scan` is `false`. conveyor never logs in for you.

## Merge queue

When a reviewer completes a card, conveyor queues a merge request. On each Kanban dispatch tick of the gateway, conveyor starts one pass of the queue on a background thread, and the pass merges the pull request at the commit the reviewer approved. A GitHub failure stays queued, and the next tick tries again. It does nothing until a human sets `merge_enabled` and lists the repository in `merge_repos`. The queue also requires the chain proof: the last reviewer's completion must carry `conveyor_chain`, which conveyor adds only to a card that went through a `review_chain` or a named reviewer. A card whose proof does not match the required chain is rejected with `chain-incomplete`. After a merge, conveyor fetches the card's repository and fast-forwards its local base branch when that branch is checked out, clean, and holds no commit of its own. Otherwise it comments on the card why it did not. See [Turn it on](#turn-it-on).

The merge goes out only when the checks listed in `merge_required_checks` for the repository passed on the approved commit, and the protection of `main` on GitHub requires them. For example, with `acme/shop` listed as `test` and `validate`, a merge waits for both checks to pass on the approved commit. Checks still pending wait up to `merge_ci_wait_minutes` without using an attempt. The gate ends a request with these codes: `ci-not-configured`, when no checks are listed for the repository; `ci-not-enforced`, when the protection of `main` does not require them from everyone, or a merge queue is on (a repository in `merge_unprotected_repos` with an unprotected `main` never gets this code); `ci-failed`, when one of them is red; `ci-timeout`, when they are still pending after the wait; `ci-query-failed`, when a GitHub read fails and the next tick retries; `wrong-base`, when the pull request targets a branch other than `main`; and `pr-closed`, when it was closed without a merge. The details are in [merge.md](#required-checks-ci). A private repository on a free plan cannot protect `main`: [merge.md](merge.md#unprotected-main) explains how `merge_unprotected_repos` lets its request merge on green checks without that protection, and `ci_policy` in its `done/` file records it.

## Turn it on

In the `config.yaml` of every profile that can complete a card (the last reviewer at least), which queues the request, and of the profile that launched the gateway, whose dispatch tick runs the pass, set:

```yaml
plugins:
  entries:
    conveyor:
      settings:
        merge_enabled: true
        merge_repos:
          - acme/shop
        merge_required_checks:
          acme/shop:
            - test
            - validate
        merge_ci_wait_minutes: 60
        merge_method: squash
        merge_max_attempts: 5
        merge_secret_scan: true
        merge_delete_branch: true
```

| Setting | Meaning | Default |
| --- | --- | --- |
| `merge_enabled` | The completion hook queues a merge request only when this is `true`. | `false` |
| `merge_repos` | Allow-list of `owner/repo`. A pull request in any other repository is rejected. An empty list rejects everything. | empty |
| `merge_required_checks` | Map of `owner/repo` to the names of the GitHub Actions checks that must pass on the approved commit. The key is read in lower case, each name is trimmed, and an empty or non-text name is dropped. A value that is not a list, or a list left empty, means the repository has no entry. A repository with no entry never merges (`ci-not-configured`). There is no setting that turns the requirement off. | empty |
| `merge_unprotected_repos` | List of `owner/repo` names whose `main` may have no protection, for a private repository on a free GitHub plan. It is not a way around the checks: each name still needs `merge_required_checks` and a green GitHub Actions check run on the approved commit, and it must be in `merge_repos`. Empty grants no exception. See [Unprotected main](#unprotected-main). | empty |
| `merge_ci_wait_minutes` | How long a request may wait for the required checks to finish, counted from the first wait. A whole number of 1 or more; anything else keeps the default. | `60` |
| `merge_method` | `squash`, `merge`, or `rebase`. Any other value falls back to `squash`. | `squash` |
| `merge_max_attempts` | Failed `gh` calls before the request moves to `failed/`. | `5` |
| `merge_secret_scan` | Scan the pull request patch with `gitleaks` before merging. Anything other than a clear true or false keeps the default. | `true` |
| `merge_delete_branch` | Delete the head branch on GitHub after a verified merge. Anything other than a clear true or false keeps the default. | `true` |

The card must follow the conveyor handoff: the implementer's review request carries `metadata.pr` and `metadata.head_sha`, plus `metadata.conveyor_required`, which conveyor adds, and the reviewer's completion carries `metadata.review_outcome: approved` and `metadata.approved_head_sha`. The card must also go through a review chain (see [review-chain.md](review-chain.md)): the last reviewer's completion carries `metadata.conveyor_chain`, which conveyor adds. A card whose implementer profile sets no `review_chain` and whose handoff names no `reviewer` has no chain, and the queue rejects it.

## Where it runs

The gateway's dispatcher fires the `on_kanban_dispatch_tick` hook once per tick, on every board it serves (about every 60 seconds). The hook loads from the plugin manager of the home that launched the gateway: with `hermes gateway run` and no `-p`, that is the default profile, so conveyor must be in that profile's `plugins.enabled`, with `merge_enabled`, `merge_repos` and the other settings. Restart the gateway after enabling it. When `merge_enabled` is not `true`, or no request waits in `pending/`, the hook does nothing. Otherwise it starts one pass on a background thread, so a slow `gh` never holds the Kanban tick. One pass works at a time: it takes an exclusive, non-blocking `flock` on `<queue>/.lock`, and a pass that cannot take it ends at once. A pass that fails logs one warning line, and the tick goes on.

`hermes conveyor merge` only reads:

```sh
hermes conveyor merge dry-run   # print each decision, run no gh, move no file
hermes conveyor merge dry-run --json
hermes conveyor merge status    # counts and entries of pending, done, failed
```

Run them with the profile that has `merge_enabled` (`hermes -p <profile> conveyor merge ...`). With `merge_enabled` off, `dry-run` prints that merging is disabled and exits 0, and a rejection in a dry run does not change the exit code, because the run moves no file.

For a pull request that passes every check, on a repository whose `main` is protected or that is not in `merge_unprotected_repos`, the runner runs, in order:

```sh
hermes kanban --board <board> show <task_id> --json
gh pr view https://github.com/acme/shop/pull/7 --json state,mergeCommit,headRefName,headRefOid,baseRefName,isCrossRepository
gh api repos/acme/shop/branches/main
gh api repos/acme/shop/rules/branches/main
gh api --paginate --slurp "repos/acme/shop/commits/<approved_head_sha>/check-runs?per_page=100"
gh api repos/acme/shop/commits/<approved_head_sha>/status
gh pr diff https://github.com/acme/shop/pull/7 --patch
gitleaks stdin --no-banner --redact --exit-code 2
gh pr merge https://github.com/acme/shop/pull/7 --squash --match-head-commit <approved_head_sha>
gh pr view https://github.com/acme/shop/pull/7 --json state,mergeCommit,headRefName,headRefOid,baseRefName,isCrossRepository
gh api -X DELETE repos/acme/shop/git/refs/heads/<head branch>
hermes kanban --board <board> comment <task_id> "MERGE: <merge commit> (<head branch> -> <base branch>) <pr url>"
```

The `gh pr diff` and `gitleaks` lines run only when `merge_secret_scan` is `true`. The `gh api` line runs only when `merge_delete_branch` is `true`. On a repository in `merge_unprotected_repos` whose `main` is not protected, the policy reads are shorter; [Unprotected main](#unprotected-main) gives that sequence.

The `gh pr view`, `gh api` and `gh pr diff` reads before the merge are described in [Required checks](#required-checks-ci); `merge dry-run` runs none of them.

`--match-head-commit` makes GitHub refuse the merge if the branch moved after the review. The entry moves to `done/` only when `gh pr view` reports `state` `MERGED`. If the state is anything else, GitHub may have put the pull request on auto-merge or in a merge queue. The runner then runs `gh pr merge <url> --disable-auto`, ignores its result, and moves the entry to `failed/` with the reason `not merged directly`. If `gh pr view` itself fails, the entry moves to `failed/` with `view-failed` and the merge is not retried, because it may already have happened. Check the pull request by hand.

`gh pr merge` also exits 0 for a pull request that is already merged, without running the guarded merge. So the runner compares the `headRefOid` that `gh pr view` reports with the approved commit, and the `baseRefName` with `main`. When the head differs, the pull request merged at another commit, for example after a push and a merge outside conveyor: the entry moves to `failed/` with `head-changed`. When the base is not `main`, it moves to `failed/` with `wrong-base`. Either way the runner deletes no branch and posts no `MERGE:` comment. A pull request already merged at the approved commit on `main` is a success.

## Required checks (CI)

The runner merges only when the checks you listed for the repository passed on the approved commit, and when the protection of `main` on GitHub makes GitHub itself demand them from everyone. After the card checks pass and before the secret scan, it runs these steps in order, and stops at the first one that ends the request:

1. `gh pr view <url> --json state,mergeCommit,headRefName,headRefOid,baseRefName,isCrossRepository`. A failed or unreadable call is a retry with `ci-query-failed`. A `headRefOid` other than the approved commit is `head-changed`. A `baseRefName` other than `main` is `wrong-base`, also for a pull request that is already merged. State `MERGED` at the approved commit on `main` is a reconciliation: the entry moves to `done/` with `reconciled: true`, after the same branch deletion, comment and checkout update as a merge, and the runner reads no policy and no CI, runs no scan and calls no `gh pr merge`. It reuses this read. State `CLOSED` is `pr-closed`. Any state but `OPEN` after that is a retry with `ci-query-failed`.
2. A repository with no names in `merge_required_checks` is `ci-not-configured`.
3. The policy: `gh api repos/<owner>/<repo>/branches/main` and, unless the exception below applies, `gh api repos/<owner>/<repo>/rules/branches/main`. The first must say `protected` is `true`, `protection.required_status_checks.enforcement_level` is `everyone` (which covers administrators and the account the gateway uses), and, for each configured name, every `protection.required_status_checks.checks` entry with that `context` has `app_id` 15368 (GitHub Actions), and there is at least one. The second is a list, and no rule in it may have `type` `merge_queue`. Anything missing is `ci-not-enforced`: the runner reads no CI, scans nothing and does not merge. A failed call or a reply of another shape is a retry with `ci-query-failed`. For a repository in `merge_unprotected_repos`, only a first reply that says `protected: false` takes the exception path, and then the rules are not read. A failed read or an odd reply of the first call is never read as unprotected: it is a retry with `ci-query-failed`. See [Unprotected main](#unprotected-main).
4. The checks of the approved commit: `gh api --paginate --slurp "repos/<owner>/<repo>/commits/<sha>/check-runs?per_page=100"` (a list of pages, which the runner joins) and `gh api repos/<owner>/<repo>/commits/<sha>/status` (only its `statuses` list counts, because the combined `state` says `pending` when there is no status at all). A call that fails, or a reply of another shape, is a retry with `ci-query-failed`.
5. The verdict. Only a check run whose `name` is configured, whose `app.id` is 15368 and whose `head_sha` is the approved commit counts; runs of other names, of other apps and of other commits, including the commit GitHub builds to test a merge, are ignored. The runner groups the runs by name and `check_suite.id` and keeps the run with the highest `id` of each group, so a rerun replaces the run before it, while two suites of one name (a `push` and a `pull_request` run) both have to pass. Per name: a kept run that completed with any `conclusion` but `success` (`skipped`, `neutral`, `cancelled`, `timed_out`, any new value) is red; otherwise a kept run that has not completed, or no kept run at all, is pending; otherwise it passes. A commit status whose `context` is a configured name is red for `failure` or `error`, and pending for anything else. A `success` status never passes a name: a name passes only through a check run. Red wins over pending, and pending wins over a pass.
6. Red: `failed/` with `ci-failed` and the reason `required checks failed: <names in the order of the config, separated by a comma and a space>`. The reason holds configured names only, never text from GitHub. Pending: the entry stays in `pending/` with the same `attempts` and no comment on the card. The first time it waits, the runner writes `ci_waiting_since` (UTC, like `enqueued_at`) and keeps it on every later pass, including a pass that ends in a retry. When `merge_ci_wait_minutes` or more have passed since then, the entry moves to `failed/` with `ci-timeout`. A commit with no check published yet is also pending. Green: the scan and the merge go on.

After the merge, the final `gh pr view` also compares `baseRefName` with `main`. A different base moves the entry to `failed/` with `wrong-base`, and the runner deletes no branch and posts no `MERGE:` comment. That is a race the runner detects after the fact and cannot prevent.

The guarantee holds only while the protection of `main` on GitHub stays on. For a repository in `merge_unprotected_repos` without that protection, the guarantee is the green check run on the approved commit and nothing more. The runner checks the policy on every pass, but GitHub is what refuses a merge whose checks are not green, and what keeps a pull request from being retargeted. Set `merge_enabled: false` before you change the protection, the rules or the required checks of a repository, and turn it back on afterwards. The runner never writes to the protection.

`merge dry-run` stays offline: it runs only `hermes kanban show` and prints the merge command followed by `; ci: not checked (dry-run)`.

To run the same reads by hand, without the queue, call `merge.ci_probe("<owner>/<repo>", "<40-character sha>", ("test", "validate"))` from Python. It runs only the four `gh api` reads above (always all four) and returns `{"policy": "ok" | "ci-not-enforced" | "ci-query-failed", "ci": "pass" | "fail" | "pending" | "ci-query-failed"}`. It reads the default way even for a repository in `merge_unprotected_repos`: on an unprotected `main` it reports `ci-not-enforced` or `ci-query-failed`, not the exception path.

## Unprotected main

A private repository on the free GitHub plan cannot protect `main`: its rules read answers `403`. Without this exception each merge of that repository is retried and then fails with `ci-query-failed`. To let such a repository merge, list it in `merge_unprotected_repos`:

```sh
hermes config set plugins.entries.conveyor.settings.merge_unprotected_repos '["acme/shop"]'
```

Set it in the profile that launched the gateway, with the other merge settings, and restart the gateway. The value is a list of `owner/repo` names, read in lower case with each name trimmed. Names of another shape are dropped, a single string counts as a list of one, and any other type grants nothing. The repository must also be in `merge_repos`, and it must have names in `merge_required_checks`, or its request ends in `ci-not-configured`.

The runner reads `branches/main` first, and decides by that reply and by whether the repository is listed:

| Case | Reads | Result |
| --- | --- | --- |
| Not listed, or listed with `protected: true` | `branches/main`, then `rules/branches/main` | The full policy in step 3 of [Required checks](#required-checks-ci). When it holds, the merge goes on. When it does not, `ci-not-enforced`. A failed read is `ci-query-failed`, retried. |
| Listed, `protected: false` | `branches/main` only | The exception path below. Every configured name needs a green GitHub Actions check run on the approved commit, and then the merge goes on with `ci_policy: "unprotected"`. A red name is `ci-failed`. A pending name waits, then `ci-timeout`. |
| Not listed, `protected: false` | `branches/main`, then `rules/branches/main` | Still refused. Rules that answer `200` with `[]` give `ci-not-enforced`. Rules that answer `403` on the free plan give `ci-query-failed`, retried until `merge_max_attempts`. |
| Listed, a failed `branches/main` read, or a reply without a boolean `protected` | `branches/main` | `ci-query-failed`, retried. An error or an odd reply never counts as unprotected. |

On the exception path the policy step reads one call. After the `gh pr view` of step 1 in [Required checks](#required-checks-ci), the runs are:

```sh
gh api repos/acme/shop/branches/main
gh api --paginate --slurp "repos/acme/shop/commits/<approved_head_sha>/check-runs?per_page=100"
gh api repos/acme/shop/commits/<approved_head_sha>/status
```

The exception path never reads `rules/branches/main`. A protected `main` reads `branches/main` and then `rules/branches/main`, before the same two check reads. On both paths the verdict is step 5 of [Required checks](#required-checks-ci): a check run of GitHub Actions (app 15368) with a configured name, on exactly the approved commit. A commit status can only block a name on this path, never pass it.

A merge that took the exception path records `ci_policy: "unprotected"` in its `done/` file. It is a record of the pass's decision, not proof of authorship: the exception branch ran, the checks were green, and `gh pr merge` was called and `MERGED` was confirmed at the expected head and base. It does not prove who merged the pull request, nor that `main` was protected at the moment of the merge. The field never appears on a reconciled entry or on the protected path.

Before you list a repository, its install needs a workflow: a GitHub Actions job whose name is stable and matches a name in `merge_required_checks`, running on the head commit of the pull request. A `push` trigger on the branch is enough. Without that job the check never appears, the request waits, and it ends in `ci-timeout` after `merge_ci_wait_minutes`. A private repository spends the Actions minutes of its plan.

Limits of this path:

- `--match-head-commit` guards only the head. Without protection, GitHub does not stop a direct push to `main`, a merge made in the GitHub web interface, or a change of the base after the read. The runner reads the policy and the checks once per pass, so a check that turns red after that read is not seen, and the merge goes on as read. A base change is detected after the merge only (`wrong-base`).
- A check run proves that GitHub Actions reported the name on that commit. It does not prove which workflow definition ran. Without protection, GitHub does not block a pull request that changes `.github/workflows` either, so review such a change in the pull request as code.
- `merge dry-run` makes no GitHub call and checks no readiness: it prints `ci: not checked (dry-run)`.
- `ci_probe` reads the default way, with two reads, even for a listed repository, so it does not show the result of the exception path.
- The exception reads `branches/main` and never the rules. A ruleset on `main` that requires a check is not read on this path, so list only a repository whose `main` has no rules, as on the free plan.

## The Architect's tests

A card with a `TESTS` field is proved against the Architect's tests before `gh pr merge`, after the secret scan. The queue reads the sha of `main` on GitHub (`gh api repos/<owner>/<repo>/commits/main`) and never trusts a local `origin/main`, which the implementer can forge. It then fills the queue's mirror (`plugin-data/conveyor/mirrors/<owner>/<name>.git` under the queue's root, see [The local checkout](#the-local-checkout)) by sha: one fetch of two commits, `main` and the approved head, written as no ref and no `FETCH_HEAD`. Both shas must be 40 lowercase hex characters before any git command runs. The queue checks that both commits are in the mirror, and only then compares the Architect's tests (the clean three-way merge of a file that `main` changed is accepted). Every local git command of the proof (the checks that both commits are in the mirror and the comparison of the tests) runs on the mirror with the minimal environment of `safegit` (no token, no hooks, no fsmonitor, no replacement objects, no grafts, protocols off). The fetch itself reaches GitHub over HTTPS in production, through the mirror module, with the same minimal environment. Nothing runs in the card's workspace or in the repository its worktree shares, so a card with no workspace is proved the same way.

- `tests-changed`: a file of the Architect's tests differs at the approved head. A comment names the file on the card and the request is rejected.
- `main-read-failed`: the read of `main` on GitHub failed or came back in an unknown shape. Retried.
- `mirror-failed`: a sha is not 40 lowercase hex characters, the mirror cannot be trusted, the fetch failed, or a commit is missing from the mirror afterwards. Retried, with the exit code of the fetch when it is not zero. It posts no comment on the card, not even when the attempts run out: the request still moves to `failed/` with `commented: false`.

A card without a `TESTS` field skips the proof only: the queue makes no fetch for it and merges as before. The sync of the local checkout after the merge is a separate step and still uses the mirror (see [The local checkout](#the-local-checkout)). `merge dry-run` and a pull request that is already merged skip the proof.

The piece `handoff_acceptance_v2` of `v31` (off by default), read from the gateway's config, adds two codes after the decision and before any GitHub read, with no retry: `acceptance-diverge`, when the count of the live ACCEPTANCE section differs from the number of proofs of the implementer's handoff, and `acceptance-ilegivel`, when that section is empty, missing, has no item or has two headers. In shadow the queue merges as before and writes a line to the shadow file for each of these, for `contagem-v1-v2` (the count of today's rule differs from the v2 count) and for `leitura-falhou` (the card body came back empty). A dry run reads and writes nothing.

The piece `merge_guard` of `v31` (off by default) runs for a same-repository pull request of a repository in `merge_unprotected_repos`, after `ci-not-configured` and before any policy or check read: it reads the sha of main (`main-read-failed` is a retry), fetches main and the head by sha into the queue's mirror (`mirror-failed` is a retry) and reads the mirror with `git` only. It refuses with `toca-github` when a commit of the pull request, or the diff from the merge base, changes the `.github` folder (a merge commit counts when its folder is the one of no parent), with `workflow-diferente` when the folder of the head is not the one of main, and with `leitura-falhou` (terminal) when the mirror is shallow or an answer is truncated, empty for commits that exist or of an unknown shape. In shadow, a read that fails and each refusal that would have happened is one line in the shadow file, with no retry and no refusal. One pass of the queue reads the mirror once for the same head and main.

After `toca-github` and before `workflow-diferente`, the same piece refuses with `toca-verificador` when the diff from the merge base touches a path whose last component is `verificar_criterios.py` (any folder, compared with NFD and casefold; a deletion or a rename out counts), with or without a TESTS field. When the card's TESTS field names a commit T, the piece reads the manifest `.criterio/<card>.json` of T (never the one of the head) and refuses with `toca-superficie` when a path of the surface (`SUPERFICIE_PADRAO` of `verificador/manifesto.py`) in that diff is a path of the manifest, or the manifest itself, whose entry (mode and blob) at the head is not the one of T, is outside the manifest and is not a new `test_*.py` or `*_test.py`, or when a merge commit of the pull request holds a surface entry that none of its parents holds. What main brought is out, and a middle edit that a later commit puts back is accepted. A T with no manifest of the card is `sem-manifesto`: the merge goes on, and in shadow it is one line. A T that the mirror does not hold, a card id that is not an id, or a manifest that is empty, truncated, not JSON, not a mapping, of a `versao` other than 1 or with `arquivos` that is not a mapping is `leitura-falhou`. A card with no TESTS field reads no manifest and writes no line. With a TESTS field, the cache of one pass is per card.

The piece `merge_check_run` of `v31` (off by default) runs for a same-repository pull request of a repository in `merge_unprotected_repos`, only after the CI verdict is `pass` (a red or pending verdict reads no run) and before the secret scan. It reads the sha of main (`main-read-failed` is a retry) and fetches main and the head by sha into the queue's mirror (`mirror-failed` is a retry); it refuses with `commit-pula-ci` when the message of the approved commit (only that commit, any case) holds `[skip ci]`, `[ci skip]`, `[no ci]`, `[skip actions]`, `[actions skip]` or `skip-checks: true`. Then it reads `gh api --paginate --slurp repos/<owner>/<repo>/actions/runs?head_sha=<head>&per_page=100`: a run is accepted when its event is `pull_request`, its `head_sha` is the approved head, it completed with `success` and its `path` is a file under `.github/workflows/` that main holds with the blob of the head (read in the mirror); runs of other events or heads are ignored, and such a pull_request run whose `path` is not valid is `workflow-diferente`. For each accepted run it reads `gh api --paginate --slurp repos/<owner>/<repo>/actions/runs/<run id>/jobs?per_page=100`, and refuses with `check-sem-run-do-workflow` when no run is accepted, when the jobs read answers 404 (no retry), or when a name of `merge_required_checks` has no check accepted by the verdict whose id is the id of a job of an accepted run. A 5xx, a 429, a timeout or any other failed call of these two reads is the retry `ci-query-failed`; an answer that is not JSON, not a non-empty list of pages, a page without `workflow_runs` or `jobs`, an item that is not an object, an accepted run or a job without an integer `id`, or a mirror answer of an unknown shape is `leitura-falhou` (terminal). In shadow, each refusal that would have happened is one line in the shadow file, and any failed read (main, mirror or GitHub) is the line `leitura-falhou`, with no retry and no refusal.

The piece `merge_base_moved` of `v31` (off by default) runs for a same-repository pull request of a repository in `merge_unprotected_repos`, right after the step of `merge_guard` and before any read of the protection or of a check, so a red or pending card whose base moved is `base-moved` and reads no check. It reads the sha of main (`main-read-failed` is a retry), fetches main and the head by sha into the queue's mirror (`mirror-failed` is a retry) and asks the mirror `git merge-base --is-ancestor <main> <head>`: exit code 0 goes on, exit code 1 refuses with `base-moved` (the card says: bring main in with `git merge` and run the proofs again; the Architect opens the fix card), and any other exit code is the retry `mirror-failed`. It never reads `base.sha` of the run or `actions/runs`. It keeps one merge per repository per pass (one `run_queue` call): once a card of a repository was merged by the pass (a reconciled card, a refusal, a retry and a wait do not count), another card of that repository waits with the detail `repo-merged-this-pass`, with its attempts unchanged and no move to `failed/`, and the next pass reads main again. In shadow, each refusal that would have happened is one line in the shadow file, any failed read (main, mirror or the ancestor check) is the line `leitura-falhou`, with no retry and no refusal, the merge goes on and nothing waits; measure in shadow how many cards `base-moved` would refuse before turning it on.

## Secret scan

Before `gh pr merge`, the runner runs `gh pr diff <url> --patch` and gives its output to `gitleaks stdin --no-banner --redact --exit-code 2` on standard input. The patch lives in memory only. Nothing of it is written to a file. `--exit-code 2` makes gitleaks exit 2 for a leak, so the runner can tell a leak from a gitleaks error, which exits 1.

- Exit 0: the merge goes on.
- Exit 2: a leak. The entry is rejected with `secret-found`, never retried, and no merge runs. Nothing about the leak is written to a file or to the log.
- Any other exit, a missing `gitleaks` binary (exit 127), or a failing `gh pr diff`: a retry with `scan-failed`, counted like a failed `gh pr merge`.

The scan runs on the patch GitHub serves for the pull request at that moment. `--match-head-commit` still decides whether the merge happens. `--dry-run` runs no scan.

## After a verified merge

When `gh pr view` reports `MERGED`, the entry is `done`. Two follow-up steps then run, and neither can change that outcome. Each result is recorded in the `done/` file.

- Delete the branch (`merge_delete_branch`): `gh api -X DELETE repos/<owner>/<repo>/git/refs/heads/<head branch>`. The runner skips it, and records `branch_deleted: false`, when the pull request comes from a fork or the view does not say it comes from the same repository, when the head branch is the base branch, or when the branch name has an empty, `.` or `..` part. A failed call also records `false`. The branch name is percent-encoded in the path.
- Comment on the card: `hermes kanban --board <board> comment <task_id> "MERGE: <merge commit> (<head branch> -> <base branch>) <pr url>"`. The head and base branches come from the same `gh pr view` call that checked the state. The runner skips the comment when the view gives no merge commit, head branch, or base branch. A skipped or failed comment records `commented: false`.

## The local checkout

After a verified merge, the pass also updates the local checkout, and the result goes in the `done/` file as `local_checkout`. The checkout is the repository that owns the card's workspace: `task.workspace_path` in `hermes kanban show --json`, which is a worktree, and `git rev-parse --git-common-dir` there names the checkout (a normal checkout only). The checkout's config is written by the implementer, so conveyor runs every git command of the sync through `safegit` (a minimal environment: no token, no hooks, no fsmonitor) and checks the checkout before it writes anything: the local and worktree config may hold only the keys of the closed list of `safegit.py`, and the raw `remote.origin.url` must be exactly one value, a GitHub URL (`https://`, `git@github.com:` or `ssh://git@github.com/`) of the pull request's repository. conveyor then fetches the base branch from GitHub into the queue's mirror (`plugin-data/conveyor/mirrors/<owner>/<name>.git` under the queue's root, outside the checkout), and from the mirror into the checkout over the `file` transport as `refs/remotes/origin/<base>`. The checkout's own origin and credentials are never used to fetch, and its `origin` is not rewritten. conveyor runs `git merge --ff-only` only when the base branch is the one checked out, has no commit that the fetched base lacks, and has no uncommitted change to tracked files. In any other case it changes nothing and posts one `hermes kanban comment` on the card that names the reason: `no-workspace`, `not-a-checkout`, `unsafe-config`, `wrong-remote`, `fetch-failed`, `not-on-base` (also a base name outside letters, digits, `.`, `_` and `-`), `dirty`, `local-commits`, `status-failed`, or `ff-failed`. A card with no workspace path is skipped. None of this changes the merge. See [limits.md](limits.md) for what this does not cover.

## What the runner checks

The runner merges only when every check passes. Each failed check rejects the entry at once and never retries it. The reason names the field and never repeats the rejected value, except a pull request URL that matched the GitHub pattern and a 40-character hex sha.

- Same card: `task.id` in the `show` output equals the queued task id, and `task.status` is `done`.
- Same run: when the hook gave a `run_id`, it equals the id of the last run with outcome `completed`.
- A real review run: the last completed run has both a `claimed` and a `worker_bound` event under its run id. A dispatched worker leaves both. A completion made with `hermes kanban complete` on a card nobody claimed gets a synthesized run with neither, so it is rejected.
- Reviewer: the profile of that run has review as its one role, `review_outcome` is `approved`, and `approved_head_sha` is 40 hex characters.
- One handoff: the newest run with outcome `review_requested` whose metadata has `conveyor_required` and whose profile is not in the chain that key names. The rule reads only the card, so it does not depend on a profile's current role. The pull request URL comes from that run's `pr`, and the head from its `conveyor_required.head_sha`, never from the completion or a later run. `approved_head_sha` equals that head, and the handoff must come before the approval.
- The full chain: `conveyor_required.chain` of that handoff is not empty, and the last completed run's `metadata.conveyor_chain` has `chain` and `approvals` both equal to it, in the same order, a `head_sha` equal to the handoff's head, and the profile that completed the card as the last entry of the required chain. Each reviewer before the last also has a run on the card, with `claimed` and `worker_bound` events and outcome `changes_requested`, whose summary is that reviewer's return reason `conveyor: approved by <reviewer> at <head>; the implementer hands the card to <next reviewer>`. Anything else, including no `conveyor_chain` at all, a missing return run, or a malformed `conveyor_required`, is `chain-incomplete`. The reviewer role check above stays, because `conveyor_chain` is completion metadata that a model can also write: conveyor adds it, but a profile without conveyor could write one by hand.
- The URL is `https://github.com/<owner>/<repo>/pull/<number>` and the repository is in `merge_repos`.

## The notice on the card

Every request that moves to `failed/` first tries to post one comment on the card, then writes the file. This covers each rejection, each failure that is never retried and a retry that ran out of attempts, and it skips `unreadable-entry` (the file names no card), `mirror-failed` (see [The Architect's tests](#the-architects-tests)) and `dry-run`. The command is `hermes kanban --board <board> comment <task_id> <message>`. The message is `merge queue stopped: <code>`, then a space, an em dash (U+2014) and a space, then the fixed text of the code (written here in words because the docs use plain punctuation). It holds no URL, no sha, no repository, no check name and no text from GitHub, so the reason in the file can be longer than the notice (`ci-failed` names the checks in the file only). A retry that stays in `pending/` and a wait for the checks post nothing, and a merge never posts `merge queue stopped:`: it posts the `MERGE:` comment, plus the checkout notice when the local checkout could not move. The `failed/` file records `commented: true` when the comment went through and `commented: false` when it did not. A failed comment changes neither the code nor the result. The same completion is never queued again, so it never posts a second notice.

## What each outcome means

| Outcome | Cause | What happens to the file |
| --- | --- | --- |
| `skip` | No run on the card has `metadata.pr`, and there is no review handoff required by conveyor (no implementer handoff carries `conveyor_required`). | Removed, with no notice. |
| `reject` | Any check above fails, or `gh pr merge` says the head branch was modified. | Moved to `failed/` with a code and a reason. Never retried. |
| `merge` | Every check passes. | The required checks (see above) either end it in `failed/`, keep it in `pending/` as `waiting`, or let the merge go on. `gh` exit code 0 and `state` `MERGED` move it to `done/`. A nonzero `gh` exit adds 1 to `attempts` and keeps it in `pending/`, until `attempts` reaches `merge_max_attempts`. Then it moves to `failed/`. |

GitHub signals a moved head with the message `Head branch was modified`. The runner matches that text in the `gh` error, ignoring case, and treats it as a reject at once. This text comes from the GitHub API, not from the `gh` source. A live test against a private repository on the free plan returned `GraphQL: Head branch was modified. Review and try the merge again. (mergePullRequest)`. If GitHub changes the wording, the entry retries until `merge_max_attempts`, and `--match-head-commit` still stops the merge.

If `hermes kanban show` fails or prints no card, that counts as a failed attempt in the same way.

To retry a request that is in `failed/`, move its file back to `pending/` and set `attempts` to `0`. For `ci-failed` or `ci-timeout` after you reran the checks on the same commit, also delete `ci_waiting_since` from the file. A new commit needs a new review: a request for the old commit never merges it.

## Codes

Entry files hold only these fixed codes, plus the `gh` exit code for `gh-failed` and `gh-timeout`. Raw `gh` and `hermes` error text is never written to a file.

| Code | Meaning |
| --- | --- |
| `gh-failed` | `gh pr merge` exited nonzero. Retried. |
| `gh-timeout` | `gh pr merge` timed out (exit code 124). Retried. |
| `show-failed` | `hermes kanban show` failed or printed no card. Retried. |
| `head-changed` | GitHub said the head branch was modified, or `gh pr view` reports a head other than the approved commit, before or after the merge. Rejected, with no branch deletion and no `MERGE:` comment. |
| `wrong-base` | `gh pr view` reports a base other than `main`, before the merge, or after it. Rejected, with no branch deletion and no `MERGE:` comment. |
| `pr-closed` | The pull request is closed and not merged. Rejected. |
| `ci-not-configured` | `merge_required_checks` has no names for the repository. Rejected. |
| `ci-not-enforced` | The protection of `main` or its rules do not make GitHub require every configured check from everyone, from GitHub Actions, or a merge queue is on. Rejected. A repository in `merge_unprotected_repos` whose `main` is not protected never gets this code. |
| `ci-failed` | A required check completed without `success`, or a commit status with that name is `failure` or `error`. Rejected; the reason is `required checks failed: <names>`. |
| `ci-timeout` | The required checks were still pending `merge_ci_wait_minutes` after the first wait. Rejected. |
| `ci-query-failed` | One of the reads before the merge failed, or its reply had an unknown shape or state. A `branches/main` reply without a boolean `protected` counts too. Retried, counted like a failed `gh pr merge`, and with the exit code when `gh` gave one. |
| `secret-found` | `gitleaks` found a secret in the pull request patch. Rejected, never retried, no merge. |
| `scan-failed` | `gh pr diff` failed, or `gitleaks` is missing or failed without reporting a leak. Retried. |
| `not-merged` | The merge call succeeded but the state was not `MERGED`. Rejected, auto-merge disabled. |
| `view-failed` | `gh pr view` failed or printed unreadable output after the merge call. Rejected. |
| `unreadable-entry` | The queue file is not valid. Rejected. |
| `tests-changed` | A file of the Architect's tests differs at the approved head from the tests commit and from `main` on GitHub. Rejected, with a comment on the card. |
| `main-read-failed` | The read of `main` on GitHub failed or came back in a shape conveyor does not know. Retried. |
| `mirror-failed` | The queue's mirror could not be trusted, or could not fetch `main` and the approved head by sha, or a sha is not 40 lowercase hex characters. Retried. |
| `chain-incomplete` | The last completed run's `metadata.conveyor_chain` does not show every reviewer of the chain that the implementer's handoff requires approving the handed-off commit, in order, the last one being the completing profile. Rejected. |
| `no-handoff` | No review request carries `conveyor_required` from a profile outside the chain it names. A card with no `review_chain` and no named reviewer, or one handed over before conveyor wrote that key, has none. Rejected. |
| `no-pr` | The implementer's handoff carries `conveyor_required` but no `metadata.pr`. Rejected, with no `gh` call. A `pr` that is present but is not a GitHub pull request URL is `bad-pr-url`. |
| `card-mismatch`, `not-done`, `no-completed-run`, `run-mismatch`, `no-worker-evidence`, `not-reviewer`, `not-approved`, `approved-sha-missing`, `approved-sha-malformed`, `handoff-after-approval`, `head-sha-malformed`, `sha-mismatch`, `bad-pr-url`, `repo-not-allowed` | One failed check from the list above. Rejected. |

## Limits

The window between the last check and the call to GitHub is not closed: the card, the base branch and the checks can change after the runner reads them. `--match-head-commit` is the only guard of the runner that holds at the moment of the merge, and it covers the head, not the base. The protection of `main` on GitHub is what holds the rest. A merge on another base is detected after the fact (`wrong-base`), not prevented.

## Where the files are

```
<hermes root>/plugin-data/conveyor/merge-queue/
  .lock
  pending/<board>--<task_id>--<run_id>.json
  done/<board>--<task_id>--<run_id>.json
  failed/<board>--<task_id>--<run_id>.json
```

`<run_id>` is the run that completed the card, from the hook. When the hook gave none, the part and its dashes are left out. The hook never overwrites a file, and never queues a completion again when a file for it is already in `pending/`, `done/`, or `failed/`. `<hermes root>` is the Hermes home with any `profiles/<name>` part removed, so every profile shares one queue. Each file is a small JSON object: `board`, `task_id`, `run_id`, `profile_name`, `enqueued_at`, and `attempts`. After a failed attempt it also holds `last_error` (a code) and `last_exit_code`. While it waits for the required checks it holds `ci_waiting_since`. A file in `failed/` adds `code`, `reason`, `failed_at`, and `commented` (whether the "merge queue stopped:" notice reached the card; `unreadable-entry` has none). A file in `done/` adds `pr`, `merged_head_sha`, `merged_at`, `merge_commit` when `gh` reported one, `reconciled` when the pull request was already merged, `ci_policy` when the merge took the unprotected path (see [Unprotected main](#unprotected-main)), `branch_deleted`, and `commented`. A file in `done/` also holds `tests_check` in two cases: `no-tests-field` when the card has no `TESTS` field, so the queue proved no tests, and `proven` when the proof of the Architect's tests passed before the merge. When the card has a `TESTS` field and the pull request was already merged when the queue found it (`reconciled`), the queue does not run the proof again and the file has no `tests_check` key.
