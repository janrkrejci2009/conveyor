#!/usr/bin/env bash
# Exit 0 only when the repository is ready to publish: tests pass, the plugin validates,
# gitleaks finds nothing, no tracked file holds a home path or an e-mail address, and
# the README's first paragraph mentions pstack. Every check runs, and each prints one line.
set -u

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
failures=0

report() { # report <name> <exit code> [detail]
	if [ "$2" -eq 0 ]; then
		echo "ok   $1"
	else
		echo "FAIL $1${3:+: $3}"
		failures=$((failures + 1))
	fi
}

uv run -q --no-project --python 3.12 --with pytest --with "ruamel.yaml==0.18.16" python -m pytest tests -q >/dev/null 2>&1
report "the test suite passes" $?

hermes plugins validate . >/dev/null 2>&1
report "hermes plugins validate passes" $?

gitleaks git --no-banner --redact . >/dev/null 2>&1
report "gitleaks finds nothing in the git history" $?

# The patterns are split so that this file does not match itself.
home_path='/(Us''ers|ho''me)/[^/[:space:]]+'
email='[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}'

found=$(git grep -n -I -E "$home_path" -- . 2>/dev/null)
report "no tracked file contains an absolute home path" "$([ -z "$found" ]; echo $?)" "$(printf '%s' "$found" | head -3 | tr '\n' ' ')"

found=$(git grep -n -I -E "$email" -- . 2>/dev/null)
report "no tracked file contains an e-mail address" "$([ -z "$found" ]; echo $?)" "$(printf '%s' "$found" | head -3 | tr '\n' ' ')"

first=$(awk 'NR > 1 && /^# /{next} /^[[:space:]]*$/{if (seen) exit; next} /^# /{next} {seen = 1; print}' README.md)
printf '%s' "$first" | grep -qi 'pstack'
report "the README's first paragraph mentions pstack" $?

[ "$failures" -eq 0 ]
