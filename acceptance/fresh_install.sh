#!/usr/bin/env bash
# Follow the README quick start in a throwaway Hermes home, then run the model hook against the Kanban layer on a
# throwaway board. Exit with the code of `hermes conveyor doctor`, or with the code of the model hook check
# when doctor passes. HOME, HERMES_HOME and HERMES_KANBAN_HOME all point into one temporary
# directory, so the real Hermes home and the real board are never touched. The commands below are the README's, line for
# line (tests/test_plugin.py compares them). Steps 1, 8, 10 and 11 and the three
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
trap 'status=$?; { echo "README step $STEP failed with exit code $status: $BASH_COMMAND"; cat "$LOG"; echo "The README quick start cannot be followed as written. This is a README defect."; } >&4; exit 1' ERR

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

step 9 "doctor"
trap - ERR
status=0
hermes -p implementer conveyor doctor implementer reviewer-gpt reviewer-opus >&3 2>&4 || status=$?
echo "doctor exit code: $status" >&3

# The model hook writes the card's model into the board's database from the worker's own process. A worker's terminal
# tool carries HERMES_DELEGATED_CHILD_CONTEXT, and Hermes refuses every Kanban write from it. check_model_hook.py
# registers this checkout's plugin with a terminal whose commands carry the marker, calls the hooks as Hermes does, and
# reads the card's model back from a throwaway board whose root is HERMES_KANBAN_HOME, which Hermes reads before
# HERMES_HOME. It gives the marker to the terminal's children only, as Hermes does: the process of a worker has none,
# and one in the hook's own process would fence the hook, as it fences a delegate_task child. run_in_hermes.py starts
# the script in the Python of the Hermes install, where `import hermes_cli` works.
echo "step model hook: the hooks switch the card's model while the terminal is fenced" >&3
export HERMES_KANBAN_HOME="$SCRATCH/kanban"
unset HERMES_KANBAN_DB HERMES_DELEGATED_CHILD_CONTEXT
hook=0
python3 acceptance/run_in_hermes.py acceptance/check_model_hook.py >&3 2>&4 || hook=$?
echo "model hook check exit code: $hook" >&3
[ "$status" -ne 0 ] && exit "$status"
exit "$hook"
