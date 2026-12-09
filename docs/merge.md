# Merge approved pull requests

When a reviewer completes a card, conveyor can queue a merge request. On each Kanban dispatch tick, code with no LLM merges the pull request at the commit the reviewer approved. A `gh` failure stays queued and the next tick tries again, so nothing is scheduled outside Hermes.

conveyor merges only when a human turned `merge_enabled` on and listed the repository in `merge_repos`. The pass runs in the gateway process and needs `gh` already logged in on that machine, and `gitleaks` on the `PATH` unless `merge_secret_scan` is `false`. conveyor never logs in for you.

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
        merge_method: squash
        merge_max_attempts: 5
        merge_secret_scan: true
        merge_delete_branch: true
```

| Setting | Meaning | Default |
| --- | --- | --- |
| `merge_enabled` | The completion hook queues a merge request only when this is `true`. | `false` |
| `merge_repos` | Allow-list of `owner/repo`. A pull request in any other repository is rejected. An empty list rejects everything. | empty |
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

For a pull request that passes every check, the runner runs, in order:

```sh
hermes kanban --board <board> show <task_id> --json
gh pr diff https://github.com/acme/shop/pull/7 --patch
gitleaks stdin --no-banner --redact --exit-code 2
gh pr merge https://github.com/acme/shop/pull/7 --squash --match-head-commit <approved_head_sha>
gh pr view https://github.com/acme/shop/pull/7 --json state,mergeCommit,headRefName,headRefOid,baseRefName,isCrossRepository
gh api -X DELETE repos/acme/shop/git/refs/heads/<head branch>
hermes kanban --board <board> comment <task_id> "MERGE: <merge commit> (<head branch> -> <base branch>) <pr url>"
```

The `gh pr diff` and `gitleaks` lines run only when `merge_secret_scan` is `true`. The `gh api` line runs only when `merge_delete_branch` is `true`.

`--match-head-commit` makes GitHub refuse the merge if the branch moved after the review. The entry moves to `done/` only when `gh pr view` reports `state` `MERGED`. If the state is anything else, GitHub may have put the pull request on auto-merge or in a merge queue. The runner then runs `gh pr merge <url> --disable-auto`, ignores its result, and moves the entry to `failed/` with the reason `not merged directly`. If `gh pr view` itself fails, the entry moves to `failed/` with `view-failed` and the merge is not retried, because it may already have happened. Check the pull request by hand.

`gh pr merge` also exits 0 for a pull request that is already merged, without running the guarded merge. So the runner compares the `headRefOid` that `gh pr view` reports with the approved commit. When they differ, the pull request merged at another commit, for example after a push and a merge outside conveyor: the entry moves to `failed/` with `head-changed`, and the runner deletes no branch and posts no comment. A pull request already merged at the approved commit is a success.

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

After a verified merge, the pass also updates the local checkout, and the result goes in the `done/` file as `local_checkout`. The checkout is the repository that owns the card's workspace: `task.workspace_path` in `hermes kanban show --json`, which is a worktree, and `git rev-parse --git-common-dir` there names the checkout. The checkout's `origin` must be the pull request's repository. conveyor runs `git fetch origin <base>`, then `git merge --ff-only origin/<base>` only when the base branch is the one checked out, has no commit that origin lacks, and has no uncommitted change to tracked files. In any other case it changes nothing and posts one `hermes kanban comment` on the card that names the reason: `no-workspace`, `not-a-checkout`, `wrong-remote`, `fetch-failed`, `not-on-base`, `dirty`, `local-commits`, or `ff-failed`. A card with no workspace path is skipped. None of this changes the merge.

## What the runner checks

The runner merges only when every check passes. Each failed check rejects the entry at once and never retries it. The reason names the field and never repeats the rejected value, except a pull request URL that matched the GitHub pattern and a 40-character hex sha.

- Same card: `task.id` in the `show` output equals the queued task id, and `task.status` is `done`.
- Same run: when the hook gave a `run_id`, it equals the id of the last run with outcome `completed`.
- A real review run: the last completed run has both a `claimed` and a `worker_bound` event under its run id. A dispatched worker leaves both. A completion made with `hermes kanban complete` on a card nobody claimed gets a synthesized run with neither, so it is rejected.
- Reviewer: the profile of that run has review as its one role, `review_outcome` is `approved`, and `approved_head_sha` is 40 hex characters.
- One handoff: the newest run with outcome `review_requested` whose metadata has `conveyor_required` and whose profile is not in the chain that key names. The rule reads only the card, so it does not depend on a profile's current role. The pull request URL comes from that run's `pr`, and the head from its `conveyor_required.head_sha`, never from the completion or a later run. `approved_head_sha` equals that head, and the handoff must come before the approval.
- The full chain: `conveyor_required.chain` of that handoff is not empty, and the last completed run's `metadata.conveyor_chain` has `chain` and `approvals` both equal to it, in the same order, a `head_sha` equal to the handoff's head, and the profile that completed the card as the last entry of the required chain. Each reviewer before the last also has a run on the card, with `claimed` and `worker_bound` events and outcome `changes_requested`, whose summary is that reviewer's return reason `conveyor: approved by <reviewer> at <head>; the implementer hands the card to <next reviewer>`. Anything else, including no `conveyor_chain` at all, a missing return run, or a malformed `conveyor_required`, is `chain-incomplete`. The reviewer role check above stays, because `conveyor_chain` is completion metadata that a model can also write: conveyor adds it, but a profile without conveyor could write one by hand.
- The URL is `https://github.com/<owner>/<repo>/pull/<number>` and the repository is in `merge_repos`.

## What each outcome means

| Outcome | Cause | What happens to the file |
| --- | --- | --- |
| `skip` | No run on the card has `metadata.pr`. It is not a pull-request card. | Removed. |
| `reject` | Any check above fails, or `gh pr merge` says the head branch was modified. | Moved to `failed/` with a code and a reason. Never retried. |
| `merge` | Every check passes. | `gh` exit code 0 and `state` `MERGED` move it to `done/`. A nonzero `gh` exit adds 1 to `attempts` and keeps it in `pending/`, until `attempts` reaches `merge_max_attempts`. Then it moves to `failed/`. |

GitHub signals a moved head with the message `Head branch was modified`. The runner matches that text in the `gh` error, ignoring case, and treats it as a reject at once. This text comes from the GitHub API, not from the `gh` source. A live test against a private repository on the free plan returned `GraphQL: Head branch was modified. Review and try the merge again. (mergePullRequest)`. If GitHub changes the wording, the entry retries until `merge_max_attempts`, and `--match-head-commit` still stops the merge.

If `hermes kanban show` fails or prints no card, that counts as a failed attempt in the same way.

To retry a request that is in `failed/`, move its file back to `pending/` and set `attempts` to `0`.

## Codes

Entry files hold only these fixed codes, plus the `gh` exit code for `gh-failed` and `gh-timeout`. Raw `gh` and `hermes` error text is never written to a file.

| Code | Meaning |
| --- | --- |
| `gh-failed` | `gh pr merge` exited nonzero. Retried. |
| `gh-timeout` | `gh pr merge` timed out (exit code 124). Retried. |
| `show-failed` | `hermes kanban show` failed or printed no card. Retried. |
| `head-changed` | GitHub said the head branch was modified, or `gh pr view` reports a merged head other than the approved commit. Rejected, with no branch deletion and no comment. |
| `secret-found` | `gitleaks` found a secret in the pull request patch. Rejected, never retried, no merge. |
| `scan-failed` | `gh pr diff` failed, or `gitleaks` is missing or failed without reporting a leak. Retried. |
| `not-merged` | The merge call succeeded but the state was not `MERGED`. Rejected, auto-merge disabled. |
| `view-failed` | `gh pr view` failed or printed unreadable output after the merge call. Rejected. |
| `unreadable-entry` | The queue file is not valid. Rejected. |
| `chain-incomplete` | The last completed run's `metadata.conveyor_chain` does not show every reviewer of the chain that the implementer's handoff requires approving the handed-off commit, in order, the last one being the completing profile. Rejected. |
| `no-handoff` | No review request carries `conveyor_required` from a profile outside the chain it names. A card with no `review_chain` and no named reviewer, or one handed over before conveyor wrote that key, has none. Rejected. |
| `card-mismatch`, `not-done`, `no-completed-run`, `run-mismatch`, `no-worker-evidence`, `not-reviewer`, `not-approved`, `approved-sha-missing`, `approved-sha-malformed`, `handoff-after-approval`, `head-sha-malformed`, `sha-mismatch`, `bad-pr-url`, `repo-not-allowed` | One failed check from the list above. Rejected. |

## Limits

The base branch of the pull request is not checked. A pull request retargeted after approval, at the same commit, still merges. The window between the last check and the call to GitHub is not closed: the card can change after the runner reads it. `--match-head-commit` is the only guard that holds at the moment of the merge.

## Where the files are

```
<hermes root>/plugin-data/conveyor/merge-queue/
  .lock
  pending/<board>--<task_id>--<run_id>.json
  done/<board>--<task_id>--<run_id>.json
  failed/<board>--<task_id>--<run_id>.json
```

`<run_id>` is the run that completed the card, from the hook. When the hook gave none, the part and its dashes are left out. The hook never overwrites a file, and never queues a completion again when a file for it is already in `pending/`, `done/`, or `failed/`. `<hermes root>` is the Hermes home with any `profiles/<name>` part removed, so every profile shares one queue. Each file is a small JSON object: `board`, `task_id`, `run_id`, `profile_name`, `enqueued_at`, and `attempts`. After a failed attempt it also holds `last_error` (a code) and `last_exit_code`. A file in `failed/` adds `code`, `reason`, and `failed_at`. A file in `done/` adds `pr`, `merged_head_sha`, `merged_at`, `merge_commit` when `gh` reported one, `branch_deleted`, and `commented`.
