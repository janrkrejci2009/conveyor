# Changelog

All notable changes to conveyor are listed here, newest first.

## 0.1.0

First version. Not published yet.

- Three skills for Kanban workers with no human in the session: `worker-contract`, `implement`, and `review`.
- `hermes conveyor doctor`, which checks that role profiles load their skills and that a review chain names real review profiles.
- A review chain: an ordered list of reviewer profiles that review the same card. The implementer's handoff pins the chain and the commit, each approval but the last returns the card to the implementer, and the last approval carries a proof of the full chain.
- Review on a different model: `review_model` and `review_provider` set the card's model for the review and put the implementer's model back when a reviewer returns the card.
- A merge queue, off by default: `hermes conveyor merge run` merges an approved pull request at the approved commit after a gitleaks scan, and `hermes conveyor merge status` lists the requests.
- Acceptance scripts in `acceptance/` that check an install and a live card, and a release check, `acceptance/publish_ready.sh`.
