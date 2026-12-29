# Install conveyor

How to install conveyor on a Hermes Agent, step by step, and what the install script checks.

## What the install script proves

Status: `acceptance/fresh_install.sh` runs steps 2 to 7 and 9 in a throwaway Hermes home on Hermes Agent 1.0.0, and doctor reports no error. Steps 1, 8, 10 and 11, and the three sign-in checks of step 3, need a network, a sign-in, or a live card, so the script skips them. They ran on a signed-in install instead: cards created on the default board went through two reviewers on different models and were merged by the queue, and a commit pushed after approval made the queue refuse the merge.

## Requirements

You need Hermes Agent 1.0.0 or newer (`hermes --version` prints it), the oldest release conveyor has been proven on ([hermes-floor.md](hermes-floor.md) has the proof), a git repository with its base branch checked out, and a default profile signed in to Anthropic (Claude Max with extra usage credits) and to OpenAI Codex (a ChatGPT subscription). `hermes model` signs you in. Commands that take `-p <profile>` act on that profile. The others act on the default profile.

## The Hermes home

Hermes keeps its files in `"${HERMES_HOME:-$HOME/.hermes}"`: the value of `HERMES_HOME` when you set it, `~/.hermes` when you do not. These docs call that directory the Hermes home. A profile lives in `profiles/<name>` under it. No command below needs the path, because `hermes` finds it. conveyor keeps its state under the Hermes root, which is the Hermes home without a trailing `profiles/<name>`. `<hermes root>` below means that directory.

The first `hermes` command in a new Hermes home prepares Hermes's own dependencies. It needs the network and can take a minute. A command that runs before the preparation is done can stop with a message that tells you to run `hermes pm repair`. Run it, wait for it to finish, then run the command again. A home where `hermes` has already run does not need this.

## Steps

The example uses one big subscription and one small one. Claude, the big one, runs the implementer and the second reviewer. ChatGPT, the small one, runs the first reviewer, so a model from a different family checks the work first. The second reviewer is Opus rather than a security-focused Sonnet, because conveyor ships no security skill and the last check should use the strongest Claude model you have.

1. Get conveyor and go to the checkout. If you already have a local checkout, skip the clone and `cd` into it.

   ```bash
   git clone https://github.com/janrkrejci2009/conveyor
   cd conveyor
   ```

2. Create the three profiles. `--clone` copies the config, the `.env` file, the skills, the installed plugins, and the `SOUL.md` of the default profile. It also shares the default profile's logins and subscriptions, so the new profiles are signed in when the default profile is, and not signed in when it is not.

   ```bash
   hermes profile create implementer --clone
   hermes profile create reviewer-gpt --clone
   hermes profile create reviewer-opus --clone
   ```

3. Set each profile's provider and model. The card names no model, so each run uses the model of the profile that runs it. Then ask each profile's model for one reply. This chat check is the sign-in check. `hermes conveyor doctor` in step 9 reads configuration files and, when `improvement` is set, opens the existing board database read-only. It never checks sign-in or model access.

   ```bash
   hermes -p implementer config set model.provider anthropic
   hermes -p implementer config set model.default claude-sonnet-5-5
   hermes -p reviewer-gpt config set model.provider openai-codex
   hermes -p reviewer-gpt config set model.default gpt-6.2-sol
   hermes -p reviewer-opus config set model.provider anthropic
   hermes -p reviewer-opus config set model.default claude-opus-5-5
   hermes -p implementer chat -Q -q "Reply with: ok"
   hermes -p reviewer-gpt chat -Q -q "Reply with: ok"
   hermes -p reviewer-opus chat -Q -q "Reply with: ok"
   ```

   Each command prints a short reply that contains `ok`. When one fails or reports a login error, run `hermes -p <profile> model` and sign in to that profile's provider. It asks questions, so run it in a terminal where you can type. Then run the check again. `hermes auth --help` lists the other credential commands, and `hermes -p <profile> auth status <provider>` shows one provider's state.

4. Install conveyor into the three profiles and enable it. `hermes plugins install` accepts a Git URL, and a `file://` URL works too, so this installs a copy of the last commit of your local checkout. Uncommitted edits are not in the copy. After a new commit, run the loop again with `--force` added to the install command. To install the published version instead, use its address: `hermes -p <profile> plugins install https://github.com/janrkrejci2009/conveyor --enable`.

   ```bash
   for profile in implementer reviewer-gpt reviewer-opus; do
     hermes -p $profile plugins install "file://$PWD" --enable
   done
   ```

5. Give each profile its role skills. The implementer loads the implement skill, and each reviewer loads the review skill. All three load the worker contract.

   ```bash
   hermes -p implementer config set skills.auto_load '["conveyor:worker-contract", "conveyor:implement"]'
   hermes -p reviewer-gpt config set skills.auto_load '["conveyor:worker-contract", "conveyor:review"]'
   hermes -p reviewer-opus config set skills.auto_load '["conveyor:worker-contract", "conveyor:review"]'
   ```

6. Name the reviewers in the implementer profile, in review order. The first reviewer gets each new commit. Each approval but the last returns the card to the implementer, whose next handoff goes to the next reviewer. The last approval completes the card. See [review-chain.md](review-chain.md).

   ```bash
   hermes -p implementer config set plugins.entries.conveyor.settings.review_chain '["reviewer-gpt", "reviewer-opus"]'
   ```

7. Tell the dispatcher about the three profiles. Run these in the default profile, because the dispatcher reads that profile's config. `kanban.dispatch_profiles` limits which profiles this home starts, so add any other profile this home runs to the list.

   ```bash
   hermes config set kanban.dispatch_profiles '["implementer", "reviewer-gpt", "reviewer-opus"]'
   hermes config set kanban.review_dispatch true
   ```

8. Start the gateway, which runs the dispatcher. Keep this terminal open, and stop the gateway with Ctrl+C. To run it as a background service instead, use `hermes gateway install` and then `hermes gateway start`, and stop it with `hermes gateway stop`.

   ```bash
   hermes gateway run
   ```

   A working gateway prints the `Hermes Gateway Starting...` box and then waits. A line `No messaging platforms enabled` is a warning you can ignore, because conveyor needs no chat platform. In a second terminal, `hermes gateway status` prints `Gateway is running`. The gateway's built-in dispatcher (`kanban.dispatch_in_gateway`, on by default) looks for ready cards every 60 seconds (`kanban.dispatch_interval_seconds`), so a new card starts within about a minute.

9. Check the setup from the implementer profile. The `conveyor` command exists only in profiles that have the plugin enabled, so the `-p` flag is required. Doctor exits 1 and names the fix for any profile with an error. A pass means the configuration is right. It does not mean the models answer: the chat check in step 3 does that.

   ```bash
   hermes -p implementer conveyor doctor implementer reviewer-gpt reviewer-opus
   ```

   Expected output:

   ```text
   OK   implementer (implement)
   OK   reviewer-gpt (review)
   OK   reviewer-opus (review)
   ```

10. Create the first card. Write the brief to a file, then create the card. Replace the example brief with your own, and replace the path with the absolute path of your repository.

    ```bash
    cat > brief.md <<'EOF'
    GOAL           apply_discount rejects a percent outside the range 0 to 100.
    SCOPE          pricing.py
    OUT OF SCOPE   Every other file, and the tests in tests/.
    ACCEPTANCE
    - apply_discount(200, 101) raises ValueError. Proof: python3 -c "from pricing import apply_discount; apply_discount(200, 101)"; expect a ValueError traceback and exit code 1.
    - apply_discount(200, 25) still returns 150. Proof: python3 -c "from pricing import apply_discount; print(apply_discount(200, 25))"; expect 150.
    FAKES          None: the function calls no outside service.
    TESTS          <sha of the first commit of the branch, which holds the failing tests>
    VERIFY         python3 -m unittest discover -s tests -v
    CONTEXT        A 150 percent coupon produced a negative price. The base branch is main.
    EOF

    hermes kanban create "Reject discounts outside 0 to 100" \
      --body-file brief.md --assignee implementer \
      --workspace "worktree:/absolute/path/to/your/repo" --branch card/discount-guard
    ```

    Hermes creates the worktree and the branch at the repository's current HEAD, not at the base the brief names, so check out the base branch first. Before the card runs, the Architect commits the failing tests in that worktree as the first commit of the branch, and puts that commit's sha in `TESTS`. To use a worktree you already created, pass `--workspace "dir:/absolute/path/to/worktree"` and leave out `--branch`. Follow the card with `hermes kanban list`, and read one card with `hermes kanban show <task_id>`. The card goes to reviewer-gpt first. After it approves, conveyor returns the card to the implementer for a short relay run, which hands it to reviewer-opus. That approving run shows the outcome `changes_requested` on the card, because it is a return; its reason starts with `conveyor: approved by`. The card is done when reviewer-opus approves.

11. Optional: merge approved pull requests. The merge runs on the Kanban dispatch tick of the gateway, so conveyor must be enabled in the profile that launched the gateway (the default profile in this example), and a reviewer's completion queues the request, so the last reviewer needs `merge_enabled` too. Nothing is scheduled. It needs `gh` logged in and `gitleaks` on the `PATH`. `merge_required_checks` names the CI checks that must pass on the approved commit before a merge, and `merge_ci_wait_minutes` (default `60`) is how long a request waits for them to finish. Before you turn the merge on, turn on the protection of `main` on GitHub so that it requires those checks, as GitHub Actions checks, from everyone, administrators included, with no merge queue on `main`. Without that protection the request ends in `ci-not-enforced`, unless the repository is a private one on a free GitHub plan, which cannot protect `main`. List such a repository in `merge_unprotected_repos` (for example `hermes config set plugins.entries.conveyor.settings.merge_unprotected_repos '["acme/shop"]'`, in the profile that launched the gateway), and its request then merges once the listed checks are green on the approved commit, without that protection. [merge.md](merge.md#required-checks-ci) explains the gate, [merge.md](merge.md#unprotected-main) the exception, and [merge.md](merge.md) gives the settings.

    ```bash
    hermes plugins install "file://$PWD" --enable
    hermes config set plugins.entries.conveyor.settings.merge_enabled true
    hermes config set plugins.entries.conveyor.settings.merge_repos '["acme/shop"]'
    hermes config set plugins.entries.conveyor.settings.merge_required_checks '{"acme/shop": ["test", "validate"]}'
    hermes -p reviewer-opus config set plugins.entries.conveyor.settings.merge_enabled true
    ```

    Restart the gateway after the change, so its dispatcher loads the plugin.
