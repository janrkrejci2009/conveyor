#!/usr/bin/env bash
# Prove that conveyor loads and acts in one pinned Hermes release, in a throwaway root, with no model,
# no gateway, no credential and nothing of the real Hermes home.
#
#   acceptance/floor_probe.sh --hermes-repo <Hermes git clone> <tag>
#
# 1. Refuse (exit 2) before anything is created: a tag outside the pinned list, a clone that is
#    missing, a tag whose commit is not the pinned one, or a TMPDIR inside ~/.hermes.
# 2. Prepare, the only step that uses the network: ROOT=$(mktemp -d) under TMPDIR, a clone of the tag
#    at its pinned commit (it keeps .git and the tag, so Hermes reads its own version from git), a
#    Python 3.14 virtual environment managed by uv outside ~/.hermes, and Hermes installed in it as an
#    editable package. A copy of conveyor's HEAD commit is the plugin under test.
# 3. Prove, offline: acceptance/floor_probe.py runs in that Python under `env -i`, with HOME,
#    HERMES_HOME, the XDG homes and TMPDIR inside ROOT, a fake gh first on PATH, and no HERMES_KANBAN_*
#    variable. It prints one JSON summary, which this script prints on stdout.
#
# Exit 0 when every check is ok, 1 when one fails or the probe could not run, 2 for a refused input.
# The trap removes ROOT, and only ROOT, on exit, interrupt and termination.
set -u

V100=2e0157dd930767521e3f9ed1a7f61a7b59a0576d
V0235=a428f5344f777ccafe389c79d5b09384abef1437
CHECKS="register veto handoff session_source claim dispatch kanban_db"

refuse() { echo "floor_probe.sh: $*" >&2; exit 2; }
usage() { refuse "usage: floor_probe.sh --hermes-repo <Hermes git clone> <tag>"; }

REPO=""
TAG=""
while [ $# -gt 0 ]; do
	case "$1" in
	--hermes-repo) [ $# -ge 2 ] || usage; REPO=$2; shift 2 ;;
	--hermes-repo=*) REPO=${1#--hermes-repo=}; shift ;;
	-*) usage ;;
	*) [ -z "$TAG" ] || usage; TAG=$1; shift ;;
	esac
done
[ -n "$REPO" ] && [ -n "$TAG" ] || usage

case "$TAG" in
v1.0.0) COMMIT=$V100 ;;
v0.23.5) COMMIT=$V0235 ;;
*) refuse "the tag $TAG is not pinned; pinned tags: v1.0.0 ($V100), v0.23.5 ($V0235)" ;;
esac

BASE=$(cd "${TMPDIR:-/tmp}" 2>/dev/null && pwd -P) || refuse "TMPDIR ${TMPDIR:-/tmp} is not a directory"
REAL_HERMES=$(cd "$HOME/.hermes" 2>/dev/null && pwd -P) || REAL_HERMES="$HOME/.hermes"
case "$BASE/" in
"$REAL_HERMES"/*) refuse "TMPDIR $BASE is inside $REAL_HERMES; point TMPDIR outside the Hermes home" ;;
esac

command -v git >/dev/null 2>&1 || refuse "git is not on PATH"
[ -d "$REPO" ] || refuse "the Hermes clone $REPO does not exist; the tag $TAG must be the commit $COMMIT"
FOUND=$(git -C "$REPO" rev-parse --verify --quiet "refs/tags/$TAG^{commit}" 2>/dev/null) ||
	refuse "the clone $REPO has no tag $TAG; expected the commit $COMMIT"
[ "$FOUND" = "$COMMIT" ] || refuse "the tag $TAG in $REPO is the commit $FOUND, not the pinned commit $COMMIT"
command -v uv >/dev/null 2>&1 || refuse "uv is not on PATH"

CHECKOUT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
PROBE="$CHECKOUT/acceptance/floor_probe.py"
[ -f "$PROBE" ] || refuse "acceptance/floor_probe.py is missing"
CONVEYOR_COMMIT=$(git -C "$CHECKOUT" rev-parse HEAD 2>/dev/null) || refuse "the conveyor checkout has no HEAD commit"

ROOT=$(mktemp -d "$BASE/floor-probe.XXXXXX") || refuse "could not create the throwaway root under $BASE"
cleanup() {
	case "${ROOT:-}" in
	"$BASE"/floor-probe.*) [ -d "$ROOT" ] && rm -rf "$ROOT" ;;
	esac
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Print a failed summary and exit 1: a step that stops the probe before it can report.
stop() {
	local detail=$1 first=1 name
	printf '{"tag": "%s", "tag_commit": "%s", "conveyor_commit": "%s", "python": "unknown", ' "$TAG" "$COMMIT" "$CONVEYOR_COMMIT"
	printf '"runtime": {"base_version": "unknown", "commit": "unknown", "module_origin": "unknown"}, "checks": {'
	for name in $CHECKS; do
		[ $first -eq 1 ] || printf ', '
		first=0
		printf '"%s": {"status": "fail", "detail": "%s"}' "$name" "$detail"
	done
	printf '}, "result": "fail"}\n'
	exit 1
}

# --- prepare (network) ---
# uv and git leave lock and temporary files in TMPDIR: keep them inside ROOT, which the trap removes.
mkdir "$ROOT/tmp" || stop "could not create the temporary directory of the root"
export TMPDIR="$ROOT/tmp"
echo "floor_probe.sh: cloning $TAG at $COMMIT" >&2
git clone --no-hardlinks --quiet "$REPO" "$ROOT/hermes" >&2 || stop "git clone of the Hermes clone failed"
git -C "$ROOT/hermes" -c advice.detachedHead=false checkout --quiet --detach "$COMMIT" >&2 ||
	stop "git checkout of the pinned commit failed"
mkdir "$ROOT/conveyor" && git -C "$CHECKOUT" archive HEAD | tar -x -C "$ROOT/conveyor" ||
	stop "copying the conveyor HEAD commit failed"

echo "floor_probe.sh: preparing Python 3.14 and the Hermes dependencies" >&2
uv venv --quiet --python 3.14 --python-preference only-managed "$ROOT/venv" >&2 ||
	stop "uv could not create a Python 3.14 environment managed by uv"
PYTHON="$ROOT/venv/bin/python"
REAL_PYTHON=$("$PYTHON" -I -c 'import os, sys; print(os.path.realpath(sys.executable))') ||
	stop "the Python 3.14 environment does not start"
case "$REAL_PYTHON/" in
"$REAL_HERMES"/*) stop "the Python 3.14 interpreter resolves inside the Hermes home" ;;
esac
echo "floor_probe.sh: the environment's Python resolves to $REAL_PYTHON" >&2
# From inside the checkout, so uv applies the overrides of the tag's [tool.uv] (pyproject.toml).
(cd "$ROOT/hermes" && uv pip install --quiet --python "$PYTHON" -e .) >&2 ||
	stop "installing the Hermes checkout into the environment failed"

# --- prove (offline) ---
mkdir -p "$ROOT/bin" "$ROOT/user" "$ROOT/home" "$ROOT/xdg/config" "$ROOT/xdg/cache" "$ROOT/xdg/data" "$ROOT/run"
cat >"$ROOT/bin/gh" <<EOF
#!/bin/sh
echo "gh called with \$# arguments" >>"$ROOT/gh-calls"
exit 1
EOF
chmod 700 "$ROOT/bin/gh"
GIT_DIR_ON_PATH=$(dirname "$(command -v git)")

echo "floor_probe.sh: running the checks offline" >&2
code=0
(cd "$ROOT/run" && env -i \
	PATH="$ROOT/bin:$GIT_DIR_ON_PATH:/usr/bin:/bin" \
	HOME="$ROOT/user" \
	HERMES_HOME="$ROOT/home" \
	XDG_CONFIG_HOME="$ROOT/xdg/config" \
	XDG_CACHE_HOME="$ROOT/xdg/cache" \
	XDG_DATA_HOME="$ROOT/xdg/data" \
	TMPDIR="$ROOT/tmp" \
	UV_OFFLINE=1 \
	LANG=en_US.UTF-8 \
	"$PYTHON" -I "$PROBE" --root "$ROOT" --tag "$TAG" --tag-commit "$COMMIT" \
	--conveyor "$ROOT/conveyor" --conveyor-commit "$CONVEYOR_COMMIT" \
	>"$ROOT/summary.json" 2>"$ROOT/probe.log") || code=$?

if [ "$code" -le 1 ] && [ -s "$ROOT/summary.json" ]; then
	cat "$ROOT/summary.json"
	exit "$code"
fi
echo "floor_probe.sh: the probe exited with code $code and no summary; last lines of its log:" >&2
tail -n 20 "$ROOT/probe.log" >&2
stop "the in-process probe exited with code $code and no summary"
