#!/usr/bin/env bash
# Follow the steps of docs/install.md in a throwaway Hermes home and exit with the code of
# `hermes conveyor doctor`. HOME and HERMES_HOME both point into one temporary
# directory, so the real Hermes home is never touched. The commands below are those of docs/install.md, line for
# line (tests/test_acceptance.py compares them). Steps 1, 8 and 10, the plugin install of step 11 and the three
# sign-in checks of step 3 are not run: they need a network, a sign-in, or a live
# card. When a command fails, print its step, the command and its output, and exit 1.
set -eEu

CHECKOUT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
HERMES=$(command -v hermes) || { echo "hermes is not on PATH" >&2; exit 1; }
SCRATCH=$(mktemp -d "${TMPDIR:-/tmp}/conveyor-fresh.XXXXXX") || exit 1
LOG="$SCRATCH/step.log"

cleanup() { [ -n "${SCRATCH:-}" ] && [ -d "$SCRATCH" ] && rm -rf "$SCRATCH"; }
trap cleanup EXIT

export HOME="$SCRATCH"
export HERMES_HOME="$SCRATCH/.hermes"
mkdir -p "$HERMES_HOME"
hermes() { "$HERMES" "$@"; }

exec 3>&1 4>&2 >"$LOG" 2>&1
STEP=0
trap 'status=$?; { echo "docs/install.md step $STEP failed with exit code $status: $BASH_COMMAND"; cat "$LOG"; echo "The steps of docs/install.md cannot be followed as written. This is a defect of docs/install.md."; } >&4; exit 1' ERR

step() { STEP=$1; echo "step $1: $2" >&3; : >"$LOG"; }

cd "$CHECKOUT"

step 2 "create the profiles"
hermes profile create implementer --clone
hermes profile create reviewer-gpt --clone
hermes profile create reviewer-opus --clone

step 3 "set each profile's provider and model"
hermes -p implementer config set model.provider anthropic
hermes -p implementer config set model.default claude-sonnet-5-5
hermes -p reviewer-gpt config set model.provider openai-codex
hermes -p reviewer-gpt config set model.default gpt-6.2-sol
hermes -p reviewer-opus config set model.provider anthropic
hermes -p reviewer-opus config set model.default claude-opus-5-5

step 4 "install the plugin into each profile and enable it"
for profile in implementer reviewer-gpt reviewer-opus; do
  hermes -p $profile plugins install "file://$PWD" --enable
done

step 5 "give each profile its role skills"
hermes -p implementer config set skills.auto_load '["conveyor:worker-contract", "conveyor:implement"]'
hermes -p reviewer-gpt config set skills.auto_load '["conveyor:worker-contract", "conveyor:review"]'
hermes -p reviewer-opus config set skills.auto_load '["conveyor:worker-contract", "conveyor:review"]'

step 6 "name the reviewers"
hermes -p implementer config set plugins.entries.conveyor.settings.review_chain '["reviewer-gpt", "reviewer-opus"]'

step 7 "tell the dispatcher about the profiles"
hermes config set kanban.dispatch_profiles '["implementer", "reviewer-gpt", "reviewer-opus"]'
hermes config set kanban.review_dispatch true

step 11 "turn the merge queue on in the gateway profile and the last reviewer"
hermes config set plugins.entries.conveyor.settings.merge_enabled true
hermes config set plugins.entries.conveyor.settings.merge_repos '["acme/shop"]'
hermes config set plugins.entries.conveyor.settings.merge_required_checks '{"acme/shop": ["test", "validate"]}'
hermes -p reviewer-opus config set plugins.entries.conveyor.settings.merge_enabled true

step 9 "doctor"
trap - ERR
status=0
hermes -p implementer conveyor doctor implementer reviewer-gpt reviewer-opus >&3 2>&4 || status=$?
echo "doctor exit code: $status" >&3
exit "$status"
