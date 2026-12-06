# Merge approved pull requests

When a reviewer completes a card, conveyor can queue a merge request. A command with no LLM then merges the pull request at the commit the reviewer approved, and retries when `gh` fails.

Conveyor merges only when a human turned `merge_enabled` on and listed the repository in `merge_repos`. The runner needs `gh` already logged in on the machine that runs it. Conveyor never logs in for you.

## Turn it on

In the `config.yaml` of every profile that can complete a card (the reviewer profile at least) and of the profile that runs the command, set:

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
```

| Setting | Meaning | Default |
| --- | --- | --- |
| `merge_enabled` | The completion hook queues a merge request only when this is `true`. | `false` |
| `merge_repos` | Allow-list of `owner/repo`. A pull request in any other repository is rejected. An empty list rejects everything. | empty |
| `merge_method` | `squash`, `merge`, or `rebase`. Any other value falls back to `squash`. | `squash` |
| `merge_max_attempts` | Failed `gh` calls before the request moves to `failed/`. | `5` |

The card must follow the conveyor handoff: the implementer's review request carries `metadata.pr` and `metadata.head_sha`, and the reviewer's completion carries `metadata.review_outcome: approved` and `metadata.approved_head_sha`.

## Run it by hand

```sh
hermes conveyor merge run --dry-run   # print each decision, run no gh, move no file
hermes conveyor merge run             # merge, retry, or reject each pending request
hermes conveyor merge run --json      # machine-readable output
hermes conveyor merge status          # counts and entries of pending, done, failed
```

`merge run` exits 0 when nothing was rejected or failed for good in this pass. It exits 1 when any entry was rejected or moved to `failed/`. A retry that is not final does not make it exit 1.

For a pull request that passes every check, the runner runs exactly:

```sh
gh pr merge https://github.com/acme/shop/pull/7 --squash --match-head-commit <approved_head_sha>
```

`--match-head-commit` makes GitHub refuse the merge if the branch moved after the review.

## What each outcome means

| Outcome | Cause | What happens to the file |
| --- | --- | --- |
| `skip` | No run on the card has `metadata.pr`. It is not a pull-request card. | Removed. |
| `reject` | The profile that completed the card does not have review as its one role; `review_outcome` is not `approved`; `approved_head_sha` is missing or not 40 hex characters; it differs from the newest `head_sha` the implementer handed off; the URL is not `https://github.com/<owner>/<repo>/pull/<number>`; or the repository is not in `merge_repos`. | Moved to `failed/` with the reason. Never retried. |
| `merge` | Everything above holds. | `gh` exit code 0 moves it to `done/`. A nonzero exit adds 1 to `attempts` and keeps it in `pending/` with `last_error`, until `attempts` reaches `merge_max_attempts`. Then it moves to `failed/` with the last error. |

If `hermes kanban show` itself fails or prints no card, that counts as a failed attempt in the same way. `last_error` keeps at most the last 2000 characters of stderr, with GitHub tokens removed.

To retry a request that is in `failed/`, move its file back to `pending/` and set `attempts` to `0`.

## Where the files are

```
<hermes root>/plugin-data/conveyor/merge-queue/
  pending/<board>--<task_id>.json
  done/<board>--<task_id>.json
  failed/<board>--<task_id>.json
```

`<hermes root>` is the Hermes home with any `profiles/<name>` part removed, so every profile shares one queue. Each file is a small JSON object: board, task id, run id, the profile that completed the card, enqueue time, `attempts`, and the reason or error when there is one.

## Schedule it

The examples below were not executed. Check the paths and the `hermes` location on your machine first, and run the command by hand once.

### macOS: launchd

`QueueDirectories` starts the job whenever the directory has files in it. The job must empty the directory or launchd throttles it, so a pending request that keeps failing makes launchd restart the job repeatedly. Set `ThrottleInterval` to a value you accept.

Save as `~/Library/LaunchAgents/conveyor.merge.plist`, replacing the placeholders:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>conveyor.merge</string>
  <key>ProgramArguments</key>
  <array>
    <string>/path/to/hermes</string>
    <string>conveyor</string>
    <string>merge</string>
    <string>run</string>
  </array>
  <key>QueueDirectories</key>
  <array>
    <string>/path/to/hermes-root/plugin-data/conveyor/merge-queue/pending</string>
  </array>
  <key>ThrottleInterval</key>
  <integer>60</integer>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
</dict>
</plist>
```

Load it with `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/conveyor.merge.plist`. The `pending` directory must exist before you load it. Create it with `mkdir -p`.

### Linux: systemd path unit

`~/.config/systemd/user/conveyor-merge.path`:

```ini
[Unit]
Description=Watch the conveyor merge queue

[Path]
DirectoryNotEmpty=/path/to/hermes-root/plugin-data/conveyor/merge-queue/pending
Unit=conveyor-merge.service

[Install]
WantedBy=default.target
```

`~/.config/systemd/user/conveyor-merge.service`:

```ini
[Unit]
Description=Run the conveyor merge queue

[Service]
Type=oneshot
ExecStart=/path/to/hermes conveyor merge run
```

Enable with `systemctl --user enable --now conveyor-merge.path`. A pending request that keeps failing keeps the directory non-empty, so systemd may stop the path unit after repeated triggers. Check `systemctl --user status conveyor-merge.path`.
