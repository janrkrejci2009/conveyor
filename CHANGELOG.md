# Changelog

All notable changes to conveyor are listed here, newest first.

## 0.1.0

First version. Not published yet.

- Three skills for Kanban workers with no human in the session: `worker-contract`, `implement`, and `review`.
- `hermes conveyor doctor`, which checks that role profiles load their skills and that a review chain names real review profiles.
- A review chain: an ordered list of reviewer profiles that review the same card. The implementer's handoff pins the chain and the commit, each approval but the last returns the card to the implementer, and the last approval carries a proof of the full chain.
- A card that came back three times is blocked for the Architect, who may raise its model with `hermes kanban set-model`. conveyor keeps that model, sets it when the dispatcher claims the card for an implementer, and clears it when the card leaves the implementer, so reviewers run on their own models.
- A definition of ready in the brief (`GOAL`, `SCOPE`, `OUT OF SCOPE`, `ACCEPTANCE` with a proof for each criterion, `FAKES`, `TESTS`), and a definition of done in the handoff: a proof object per criterion, none in `not_verified`, and the Architect's tests commit left unchanged. conveyor refuses a review request that breaks either.
- A merge queue, off by default: the Kanban dispatch tick merges an approved pull request at the approved commit after a gitleaks scan, retries a GitHub failure on the next tick, and fast-forwards the local checkout. `hermes conveyor merge dry-run` and `hermes conveyor merge status` only read.
- Plan review, part 1: when a reviewer's worker completes its own round card (`PLAN SERIES:` and `PLAN ROUND:` in the body), conveyor checks the round (header, `metadata.plan_verdict`, no edit after the claim, round 1 receipt and parents for round 2, `AUTHOR RESPONSE:` and `BRIEFS:`), reserves the series slot, and after the completion writes a write-once receipt under `plugin-data/conveyor/plan-reviews/` that pins the round, the hash of each reviewed brief and every model attempt of the worker (`pre_api_request` and `pre_auxiliary_call`).
- Acceptance scripts in `acceptance/` that check an install and a live card, and a release check, `acceptance/publish_ready.sh`.
- The merge queue merges only when the required GitHub Actions checks passed on the approved commit and the protection of `main` on GitHub requires them from everyone, and fails closed otherwise. It waits for the checks without spending attempts, reconciles a pull request that is already merged before it reads any CI, and refuses a pull request whose base is not `main`. New settings: `merge_required_checks` and `merge_ci_wait_minutes`.
