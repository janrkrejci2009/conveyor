#!/usr/bin/env bash
# Prove that conveyor loads and acts in one pinned Hermes release, in a throwaway root, with no model,
# no gateway, no credential and nothing of the real Hermes home.
#
#   acceptance/floor_probe.sh [--expect-reject] --hermes-repo <Hermes git clone> <tag>
#
# --expect-reject runs the same preparation, identity and refusals, then offers conveyor, enabled in
# plugins.enabled, to a release below the floor (v0.23.5): it passes only when that release's own plugin
# loader lists conveyor disabled with the version diagnostic, before importing it and before registering a
# hook, a CLI command or a skill. The summary then carries "mode": "expect-reject" and a "reject" section.
#
# 1. Refuse (exit 2) before anything is created: a tag outside the pinned list, a clone that is
#    missing, a tag whose commit is not the pinned one, a TMPDIR, git, uv or uv directory inside
#    ~/.hermes, or a local change to either half of the probe.
# 2. Prepare, the only step that uses the network, under `env -i` with no credential and no git or uv
#    config of the user's: ROOT=$(mktemp -d) under TMPDIR, a uv-managed Python 3.14 checked by its path
#    before the virtual environment links to it, a clone of the tag at its pinned commit (it keeps .git
#    and the tag, so Hermes reads its own version from git), and Hermes installed in the environment as
#    an editable package. A copy of conveyor's HEAD commit is the plugin under test and holds the probe.
# 3. Prove, offline: the copy's acceptance/floor_probe.py runs in that Python under `env -i`, with HOME,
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
usage() { refuse "usage: floor_probe.sh [--expect-reject] --hermes-repo <Hermes git clone> <tag>"; }

REPO=""
TAG=""
EXPECT_REJECT=0
while [ $# -gt 0 ]; do
	case "$1" in
	--expect-reject) [ "$EXPECT_REJECT" -eq 0 ] || usage; EXPECT_REJECT=1; shift ;;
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
command -v realpath >/dev/null 2>&1 || refuse "realpath is not on PATH"
GIT=$(command -v git)

# A path inside the real Hermes home, as written or once its links are resolved.
in_hermes() {
	local resolved
	case "$1/" in "$REAL_HERMES"/* | "$HOME/.hermes"/*) return 0 ;; esac
	resolved=$(realpath "$1" 2>/dev/null) || return 1
	case "$resolved/" in "$REAL_HERMES"/*) return 0 ;; esac
	return 1
}
in_hermes "$GIT" && refuse "git $GIT resolves inside $REAL_HERMES"

# Read-only git on local repositories: no system or global git config.
lgit() { GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null "$GIT" "$@"; }

[ -d "$REPO" ] || refuse "the Hermes clone $REPO does not exist; the tag $TAG must be the commit $COMMIT"
FOUND=$(lgit -C "$REPO" rev-parse --verify --quiet "refs/tags/$TAG^{commit}" 2>/dev/null) ||
	refuse "the clone $REPO has no tag $TAG; expected the commit $COMMIT"
[ "$FOUND" = "$COMMIT" ] || refuse "the tag $TAG in $REPO is the commit $FOUND, not the pinned commit $COMMIT"

# uv comes after the identity, so a wrong tag or a missing clone is refused by name on a machine with no uv.
command -v uv >/dev/null 2>&1 || refuse "uv is not on PATH"
UV=$(command -v uv)
in_hermes "$UV" && refuse "uv $UV resolves inside $REAL_HERMES"
TOOLS_PATH="$(dirname "$GIT"):$(dirname "$UV"):/usr/bin:/bin"

CHECKOUT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
CONVEYOR_COMMIT=$(lgit -C "$CHECKOUT" rev-parse --verify --quiet HEAD 2>/dev/null) ||
	refuse "the conveyor checkout has no HEAD commit"
# The summary names CONVEYOR_COMMIT, so the probe that runs is the one of that commit: a local change to
# either half of the probe is refused, and the in-process half runs from the copy of the commit.
DIRTY=$(lgit -C "$CHECKOUT" status --porcelain --untracked-files=all -- acceptance/floor_probe.sh \
	acceptance/floor_probe.py 2>/dev/null) || refuse "could not read the git status of the conveyor checkout"
[ -z "$DIRTY" ] || refuse "acceptance/floor_probe.sh or acceptance/floor_probe.py differs from the commit" \
	"$CONVEYOR_COMMIT; commit or discard the change, so the summary names the code that ran"

# Where uv keeps its managed Pythons and its download cache, read with no config of the user's: both
# stay outside the real Hermes home.
uv_location() { env -i PATH="$TOOLS_PATH" HOME="$HOME" UV_NO_CONFIG=1 "$UV" "$@" 2>/dev/null; }
UV_PY_DIR=$(uv_location python dir) && [ -n "$UV_PY_DIR" ] || refuse "uv did not report its managed Python directory"
UV_CACHE=$(uv_location cache dir) && [ -n "$UV_CACHE" ] || refuse "uv did not report its cache directory"
in_hermes "$UV_PY_DIR" && refuse "uv keeps its managed Pythons inside $REAL_HERMES"
in_hermes "$UV_CACHE" && refuse "uv keeps its cache inside $REAL_HERMES"
# The install reads the tag's [tool.uv] (its dependency overrides), so it cannot turn off config discovery:
# a system-wide uv config would reach it too.
for system_config in /etc/uv/uv.toml /etc/xdg/uv/uv.toml; do
	[ ! -e "$system_config" ] || refuse "a system uv config $system_config exists; the install must read only the tag's [tool.uv]"
done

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
	if [ "$EXPECT_REJECT" -eq 1 ]; then
		printf '{"mode": "expect-reject", "tag": "%s", "tag_commit": "%s", "conveyor_commit": "%s", "python": "unknown", ' "$TAG" "$COMMIT" "$CONVEYOR_COMMIT"
		printf '"runtime": {"base_version": "unknown", "commit": "unknown", "module_origin": "unknown"}, '
		printf '"reject": {"enabled_in_config": false, "listed": false, "enabled": null, "error": "", "module_imported": null, '
		printf '"registered": {"hooks": [], "cli_commands": [], "skills": []}, "detail": "%s"}, "result": "fail"}\n' "$detail"
		exit 1
	fi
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
# git and uv run under `env -i` with only these variables: HOME and TMPDIR inside ROOT (so no user config
# of git or uv is found), no credential, no index or proxy setting. uv may use only its managed Pythons.
prep_install() {
	env -i \
		PATH="$TOOLS_PATH" \
		HOME="$ROOT/user" \
		TMPDIR="$ROOT/tmp" \
		LANG=en_US.UTF-8 \
		GIT_CONFIG_NOSYSTEM=1 \
		GIT_CONFIG_GLOBAL=/dev/null \
		GIT_TERMINAL_PROMPT=0 \
		UV_MANAGED_PYTHON=1 \
		UV_PYTHON_INSTALL_DIR="$UV_PY_DIR" \
		UV_CACHE_DIR="$UV_CACHE" \
		"$@"
}
# Every other step discovers no config file at all.
prep() { prep_install env UV_NO_CONFIG=1 "$@"; }
mkdir "$ROOT/tmp" "$ROOT/user" || stop "could not create the directories of the root"

echo "floor_probe.sh: preparing a uv-managed Python 3.14" >&2
prep "$UV" python install --quiet --no-bin 3.14 >&2 || stop "uv could not install a managed Python 3.14"
INTERPRETER=$(prep "$UV" python find --no-python-downloads 3.14 2>/dev/null) && [ -n "$INTERPRETER" ] ||
	stop "uv found no managed Python 3.14"
# Checked by its path, before anything links to it or runs it.
REAL_INTERPRETER=$(realpath "$INTERPRETER" 2>/dev/null) || stop "the Python 3.14 that uv found does not resolve"
REAL_PY_DIR=$(realpath "$UV_PY_DIR" 2>/dev/null) || stop "the managed Python directory of uv does not resolve"
case "$REAL_INTERPRETER" in
"$REAL_PY_DIR"/*) ;;
*) stop "the Python 3.14 that uv found is not one of its managed Pythons" ;;
esac
in_hermes "$REAL_INTERPRETER" && stop "the Python 3.14 interpreter resolves inside the Hermes home"
prep "$UV" venv --quiet --python "$REAL_INTERPRETER" "$ROOT/venv" >&2 ||
	stop "uv could not create a Python 3.14 environment"
PYTHON="$ROOT/venv/bin/python"
[ "$(realpath "$PYTHON" 2>/dev/null)" = "$REAL_INTERPRETER" ] ||
	stop "the environment's Python does not resolve to the validated interpreter"
echo "floor_probe.sh: the environment's Python resolves to the uv-managed $(basename "$REAL_INTERPRETER")" >&2

echo "floor_probe.sh: cloning $TAG at $COMMIT" >&2
prep "$GIT" clone --no-hardlinks --quiet "$REPO" "$ROOT/hermes" >&2 || stop "git clone of the Hermes clone failed"
prep "$GIT" -C "$ROOT/hermes" -c advice.detachedHead=false checkout --quiet --detach "$COMMIT" >&2 ||
	stop "git checkout of the pinned commit failed"
mkdir "$ROOT/conveyor" && lgit -C "$CHECKOUT" archive "$CONVEYOR_COMMIT" | tar -x -C "$ROOT/conveyor" ||
	stop "copying the conveyor commit failed"
PROBE="$ROOT/conveyor/acceptance/floor_probe.py"
[ -f "$PROBE" ] || stop "the conveyor commit has no acceptance/floor_probe.py"

echo "floor_probe.sh: installing the Hermes checkout" >&2
# From inside the checkout, so uv applies the overrides of the tag's [tool.uv] (pyproject.toml). uv stops
# looking for config at the first [tool.uv] it finds, so the checkout's own is the only project config.
grep -q '^\[tool\.uv\]' "$ROOT/hermes/pyproject.toml" 2>/dev/null ||
	stop "the Hermes checkout has no [tool.uv] in pyproject.toml"
(cd "$ROOT/hermes" && prep_install "$UV" pip install --quiet --python "$PYTHON" -e .) >&2 ||
	stop "installing the Hermes checkout into the environment failed"

# --- prove (offline) ---
mkdir -p "$ROOT/bin" "$ROOT/home" "$ROOT/xdg/config" "$ROOT/xdg/cache" "$ROOT/xdg/data" "$ROOT/run"
cat >"$ROOT/bin/gh" <<EOF
#!/bin/sh
echo "gh called with \$# arguments" >>"$ROOT/gh-calls"
exit 1
EOF
chmod 700 "$ROOT/bin/gh"

echo "floor_probe.sh: running the checks offline" >&2
code=0
PROBE_ARGS=()
[ "$EXPECT_REJECT" -eq 0 ] || PROBE_ARGS=(--expect-reject)
(cd "$ROOT/run" && env -i \
	PATH="$ROOT/bin:$(dirname "$GIT"):/usr/bin:/bin" \
	HOME="$ROOT/user" \
	HERMES_HOME="$ROOT/home" \
	XDG_CONFIG_HOME="$ROOT/xdg/config" \
	XDG_CACHE_HOME="$ROOT/xdg/cache" \
	XDG_DATA_HOME="$ROOT/xdg/data" \
	TMPDIR="$ROOT/tmp" \
	UV_OFFLINE=1 \
	LANG=en_US.UTF-8 \
	"$PYTHON" -I "$PROBE" --root "$ROOT" --tag "$TAG" --tag-commit "$COMMIT" \
	--conveyor "$ROOT/conveyor" --conveyor-commit "$CONVEYOR_COMMIT" ${PROBE_ARGS[@]+"${PROBE_ARGS[@]}"} \
	>"$ROOT/summary.json" 2>"$ROOT/probe.log") || code=$?

if [ "$code" -le 1 ] && [ -s "$ROOT/summary.json" ]; then
	cat "$ROOT/summary.json"
	exit "$code"
fi
echo "floor_probe.sh: the probe exited with code $code and no summary; last lines of its log:" >&2
tail -n 20 "$ROOT/probe.log" >&2
stop "the in-process probe exited with code $code and no summary"
