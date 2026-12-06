#!/usr/bin/env bash
# Follow the README quick start in a throwaway Hermes home and exit with the code of
# `hermes conveyor doctor`. HOME and HERMES_HOME both point into one temporary
# directory, so the README's `~/.hermes/profiles/...` paths land there and the
# real Hermes home is never touched. If a README step fails, print it and exit 1.
set -u

CHECKOUT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
HERMES=$(command -v hermes) || { echo "hermes is not on PATH" >&2; exit 1; }
SCRATCH=$(mktemp -d "${TMPDIR:-/tmp}/conveyor-fresh.XXXXXX") || exit 1

cleanup() { [ -n "${SCRATCH:-}" ] && [ -d "$SCRATCH" ] && rm -rf "$SCRATCH"; }
trap cleanup EXIT

export HOME="$SCRATCH"
export HERMES_HOME="$SCRATCH/.hermes"
mkdir -p "$HERMES_HOME"
hermes() { "$HERMES" "$@"; }

fail() {
	echo "README step $1 failed: $2" >&2
	echo "The README quick start cannot be followed as written. This is a README defect." >&2
	exit 1
}

echo "step 1: create the profiles"
hermes profile create implementer --clone >/dev/null || fail 1 "hermes profile create implementer --clone"
hermes profile create reviewer --clone >/dev/null || fail 1 "hermes profile create reviewer --clone"

echo "step 2: put the plugin in each profile and enable it"
cd "$CHECKOUT" || exit 1
for profile in implementer reviewer; do
	mkdir -p ~/.hermes/profiles/$profile/plugins || fail 2 "mkdir plugins for $profile"
	ln -s "$PWD" ~/.hermes/profiles/$profile/plugins/conveyor || fail 2 "ln -s for $profile"
	hermes -p $profile plugins enable conveyor >/dev/null || fail 2 "hermes -p $profile plugins enable conveyor"
done

echo "step 3: give each profile its role"
for pair in "implementer:implement" "reviewer:review"; do
	profile=${pair%%:*}
	role=${pair##*:}
	config=~/.hermes/profiles/$profile/config.yaml
	[ -f "$config" ] || fail 3 "$profile has no config.yaml to edit after step 2"
	if grep -q '^skills:' "$config"; then
		fail 3 "$profile config.yaml already has a skills key, so the README block cannot be added as written"
	fi
	printf 'skills:\n  auto_load:\n    - conveyor:worker-contract\n    - conveyor:%s\n' "$role" >>"$config" || fail 3 "write $config"
done

echo "step 4: name the reviewers"
hermes -p implementer config set plugins.entries.conveyor.settings.review_chain '[reviewer]' >/dev/null \
	|| fail 4 "hermes -p implementer config set plugins.entries.conveyor.settings.review_chain '[reviewer]'"

echo "step 5: dispatcher settings"
hermes config set kanban.dispatch_profiles '[implementer, reviewer]' >/dev/null || fail 5 "hermes config set kanban.dispatch_profiles"
hermes config set kanban.review_dispatch true >/dev/null || fail 5 "hermes config set kanban.review_dispatch"

echo "step 6: doctor"
hermes -p implementer conveyor doctor implementer reviewer
status=$?
echo "doctor exit code: $status"
exit "$status"
