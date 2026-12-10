#!/usr/bin/env bash
# Throwaway-Hermes smoke test for conveyor.
#
# Proves, in a Hermes home that lives in one temporary directory, that this checkout's commit
# validates, loads in the three role profiles (developer, qa-reviewer, security-reviewer), that
# `conveyor doctor` recognises the three roles, and that the dispatcher would pick the right card.
# The real Hermes home, boards and profiles are never written. The dispatch is a dry run.
#
# THIS IS NOT A SECURITY BOUNDARY. It runs only a trusted checkout of the factory (the repository
# this script lives in) and trusts `hermes`, `git` and `jq` on PATH. The clean environment it hands
# to Hermes keeps accidents out (a stray variable, a real profile, a provider key); it does not
# contain hostile code.
#
# Usage: bash acceptance/smoke.sh [--out <absolute path of a new file>]
#
# stdout is a safe summary only: the commit, the Hermes version line, `step <name>: <code>` per
# step, the roles, the throwaway card id and a last line, SMOKE OK or SMOKE FAIL at <step>. The raw
# output of every command goes to a log inside the throwaway root, which is deleted and never
# printed. stderr carries metadata only (the step and its code).
#
# Exit codes: 0 ok; 1 a step failed; 2 a pre-check refused (nothing was created or run);
#             129, 130, 143 the script was stopped by HUP, INT or TERM.
#
# Needs bash, git, jq, hermes and a TMPDIR (or /tmp) that the current user owns. The first Hermes
# call builds the throwaway home's own Python environment with `hermes pm repair`: it needs the
# network, a few hundred MB and a few minutes.

set -u
unset CDPATH
umask 077

readonly TRIO="developer qa-reviewer security-reviewer"
readonly SMOKE_BOARD="smoke"

SUMMARY=""
FAILED=""
CHILD=0
CUR_STEP="setup"
ROOT=""
OUT=""

add_line() { SUMMARY="${SUMMARY}$1"$'\n'; }
say() { printf 'smoke: %s\n' "$*" >&2; }
refuse() { say "refused: $*"; exit 2; }

canon_dir() { ( cd "$1" 2>/dev/null && pwd -P ); }
canon_file() {
  local d
  d=$(canon_dir "$(dirname -- "$1")") || return 1
  printf '%s/%s' "$d" "$(basename -- "$1")"
}

# ---- 0. arguments ------------------------------------------------------------------------
while [ $# -gt 0 ]; do
  case "$1" in
    --out)
      [ $# -ge 2 ] || refuse "--out needs a file"
      [ -z "$OUT" ] || refuse "--out given twice"
      OUT=$2
      shift 2
      ;;
    *) refuse "unknown argument" ;;
  esac
done

# ---- 1. Git pre-check, before anything is created or any hermes call ----------------------
CHECKOUT=$(canon_dir "$(dirname -- "${BASH_SOURCE[0]}")/..") || refuse "cannot find the checkout"
git_clean() { env -i "PATH=$PATH" GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 git -C "$CHECKOUT" --no-optional-locks "$@"; }

command -v git >/dev/null 2>&1 || refuse "git is not on PATH"
command -v jq >/dev/null 2>&1 || refuse "jq is not on PATH"
command -v hermes >/dev/null 2>&1 || refuse "hermes is not on PATH"

TOP=$(git_clean rev-parse --show-toplevel 2>/dev/null) || refuse "the checkout is not a git repository"
[ "$(canon_dir "$TOP")" = "$CHECKOUT" ] || refuse "the script is not at the top of its repository"
DIRT=$(git_clean status --porcelain --untracked-files=all 2>/dev/null) || refuse "git status failed"
[ -z "$DIRT" ] || refuse "dirty checkout: commit or remove the changes first"
SHA=$(git_clean rev-parse HEAD 2>/dev/null) || refuse "git rev-parse HEAD failed"
printf '%s' "$SHA" | grep -Eq '^[0-9a-f]{40}$' || refuse "HEAD is not a 40-hex commit"

# ---- 2. --out pre-check ---------------------------------------------------------------------
if [ -n "$OUT" ]; then
  case "$OUT" in
    /*) ;;
    *) refuse "--out must be an absolute path" ;;
  esac
  case "$OUT" in
    *$'\n'*) refuse "--out holds a line break" ;;
  esac
  [ -d "$(dirname -- "$OUT")" ] || refuse "--out: the parent directory does not exist"
  if [ -e "$OUT" ] || [ -L "$OUT" ]; then refuse "--out: the destination already exists"; fi
fi

# ---- 3. the throwaway root, deleted at one point only (the EXIT trap) ----------------------
TMPC=$(canon_dir "${TMPDIR:-/tmp}") || refuse "TMPDIR does not exist"
RAW=$(mktemp -d "${TMPDIR:-/tmp}/conveyor-smoke.XXXXXX") || refuse "cannot create the throwaway root"
ROOT_C=$(canon_dir "$RAW") || { rmdir "$RAW" 2>/dev/null; refuse "cannot resolve the throwaway root"; }
case "$ROOT_C" in
  "$TMPC"/conveyor-smoke.*) ;;
  *) rmdir "$RAW" 2>/dev/null; refuse "the throwaway root is outside TMPDIR" ;;
esac
if [ ! -O "$ROOT_C" ] || [ -L "$RAW" ]; then rmdir "$RAW" 2>/dev/null; refuse "the throwaway root is not ours"; fi
ROOT=$ROOT_C
readonly ROOT TMPC

cleanup_root() {
  local top
  [ -n "$ROOT" ] || return 0
  top=$(canon_dir "$ROOT") || return 0
  # Delete only the root this run created: same canonical path, a conveyor-smoke.* directory
  # directly under the canonical TMPDIR, owned by us and not a link. Never HOME or --out.
  if [ "$top" = "$ROOT" ] && [ -d "$ROOT" ] && [ ! -L "$ROOT" ] && [ -O "$ROOT" ]; then
    case "$ROOT" in
      "$TMPC"/conveyor-smoke.*) rm -rf -- "$ROOT" ;;
    esac
  fi
}

# ---- 7. cancellation: supervised steps, one cleanup point ---------------------------------
kill_tree() {
  local pid=$1 sig=$2 kid
  for kid in $(pgrep -P "$pid" 2>/dev/null); do kill_tree "$kid" "$sig"; done
  kill -s "$sig" "$pid" 2>/dev/null
}
terminate_child() {
  local pid=$1 i
  kill_tree "$pid" TERM
  for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32 33 34 35 36 37 38 39 40 41 42 43 44 45 46 47 48 49 50; do
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.1
  done
  if kill -0 "$pid" 2>/dev/null; then kill_tree "$pid" KILL; fi
  wait "$pid" 2>/dev/null
}
on_signal() {
  trap '' TERM INT HUP
  say "stopped by signal during step $CUR_STEP"
  if [ "$CHILD" -gt 0 ]; then terminate_child "$CHILD"; fi
  exit "$1"
}
trap cleanup_root EXIT
trap 'on_signal 143' TERM
trap 'on_signal 130' INT
trap 'on_signal 129' HUP

# ---- 4. the clean environment for every hermes and git call after the root ------------------
HOME_T="$ROOT/home"
HH="$HOME_T/.hermes"
TMP_T="$ROOT/tmp"
LOG="$ROOT/log.txt"
OUTF="$ROOT/last.out"
mkdir -p "$HH" "$TMP_T" || { say "cannot prepare the throwaway root"; exit 1; }
: >"$LOG"

if [ -n "$OUT" ]; then
  out_dir=$(canon_dir "$(dirname -- "$OUT")") || refuse "--out: the parent directory does not exist"
  case "$out_dir/" in
    "$ROOT"/*) refuse "--out lies inside the throwaway root" ;;
  esac
fi

CLEAN=(env -i "PATH=$PATH" "LANG=${LANG:-en_US.UTF-8}" "HOME=$HOME_T" "HERMES_HOME=$HH"
       "TMPDIR=$TMP_T" GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1)

# Run one command under the clean environment, in the background so that a signal reaches the
# script at once. stdout goes to $OUTF, stderr to the log; neither is ever printed.
run() {
  "${CLEAN[@]}" "$@" >"$OUTF" 2>>"$LOG" </dev/null &
  CHILD=$!
  wait "$CHILD"
  local rc=$?
  CHILD=0
  return "$rc"
}
hrun() { run hermes "$@"; }
grun() { run git "$@"; }

# ---- 5. a known Hermes ----------------------------------------------------------------------
# A Hermes home that is new has no Python environment of its own, so Hermes refuses to start in
# it. `hermes pm repair` builds that environment inside the throwaway root (network, a few
# hundred MB, minutes). Nothing is linked or copied from the real Hermes home.
CUR_STEP="hermes-repair"
hrun pm repair || { say "refused: hermes pm repair failed with code $? in the throwaway home"; exit 2; }
CUR_STEP="hermes-version"
hrun --version || { say "refused: hermes --version failed in the throwaway home"; exit 2; }
VERSION_FIRST=$(head -n 1 "$OUTF" | LC_ALL=C tr -d '\000-\037\177' | cut -c1-200)
INSTALL_DIR=$(sed -n 's/^Install directory: //p' "$OUTF" | head -n 1)
[ -n "$INSTALL_DIR" ] || { say "refused: hermes --version has no Install directory line"; exit 2; }
if [ -e "$INSTALL_DIR/.env" ] || [ -L "$INSTALL_DIR/.env" ]; then
  say "refused: the Hermes install tree holds a .env (Hermes would load it)"
  exit 2
fi

add_line "sha: $SHA"
add_line "hermes: $VERSION_FIRST"

# ---- 6. the steps -------------------------------------------------------------------------
PLUGIN_REL="plugins/conveyor"
role_of() {
  case "$1" in
    developer) printf 'implement' ;;
    *) printf 'review' ;;
  esac
}
plugin_dir() { printf '%s/profiles/%s/%s' "$HH" "$1" "$PLUGIN_REL"; }

step_validate() {
  grun clone -q --no-local "$CHECKOUT" "$ROOT/src" || return $?
  grun -C "$ROOT/src" checkout -q --detach "$SHA" || return $?
  hrun plugins validate "$ROOT/src" || return $?
}

step_profiles() {
  local p
  for p in $TRIO; do
    hrun profile create "$p" --no-alias --no-credentials || return $?
    [ -d "$HH/profiles/$p" ] || return 1
  done
  hrun -p developer config set skills.auto_load '["conveyor:worker-contract", "conveyor:implement"]' || return $?
  hrun -p qa-reviewer config set skills.auto_load '["conveyor:worker-contract", "conveyor:review"]' || return $?
  hrun -p security-reviewer config set skills.auto_load '["conveyor:worker-contract", "conveyor:review"]' || return $?
  hrun -p developer config set plugins.entries.conveyor.settings.review_chain '["qa-reviewer", "security-reviewer"]' || return $?
  hrun config set kanban.dispatch_profiles '["developer", "qa-reviewer", "security-reviewer"]' || return $?
  hrun config set kanban.review_dispatch true || return $?
}

step_install() {
  local p dest
  for p in $TRIO; do
    dest=$(plugin_dir "$p")
    mkdir -p "$(dirname -- "$dest")" || return 1
    grun clone -q --no-local "$ROOT/src" "$dest" || return $?
    grun -C "$dest" checkout -q --detach "$SHA" || return $?
    hrun -p "$p" plugins enable conveyor || return $?
  done
}

step_revision() {
  local p head
  for p in $TRIO; do
    head=$(env -i "PATH=$PATH" GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 git -C "$(plugin_dir "$p")" rev-parse HEAD 2>/dev/null) || return 1
    [ "$head" = "$SHA" ] || return 1
  done
}

step_doctor() {
  local p want
  hrun -p developer conveyor doctor developer qa-reviewer security-reviewer --json || return $?
  for p in $TRIO; do
    want=$(role_of "$p")
    jq -e --arg p "$p" --arg r "$want" \
      '[.[] | select(.profile == $p)] | length == 1 and .[0].roles == [$r] and .[0].ok == true and (.[0].findings | length) == 0' \
      "$OUTF" >/dev/null 2>&1 || return 1
  done
  jq -e 'type == "array" and length == 3' "$OUTF" >/dev/null 2>&1 || return 1
  ROLES_LINE="roles:"
  for p in $TRIO; do ROLES_LINE="$ROLES_LINE $p=$(role_of "$p")"; done
}

# True when a recorded database path lies inside the canonical root.
db_inside_root() {
  local path=$1 c
  case "$path" in
    /*) ;;
    *) return 1 ;;
  esac
  c=$(canon_file "$path") || return 1
  case "$c" in
    "$ROOT"/*) return 0 ;;
  esac
  return 1
}

step_board() {
  local slug path found
  hrun kanban boards create "$SMOKE_BOARD" || return $?
  hrun kanban boards list --json || return $?
  found=0
  for slug in "$SMOKE_BOARD" default; do
    path=$(jq -r --arg s "$slug" '[.[] | select(.slug == $s)] | if length == 1 then .[0].db_path else empty end' "$OUTF" 2>/dev/null)
    if [ -z "$path" ]; then
      [ "$slug" = "$SMOKE_BOARD" ] && return 1
      continue
    fi
    db_inside_root "$path" || return 1
    found=$((found + 1))
  done
  [ "$found" -ge 1 ] || return 1
}

CARD_ID=""
step_card() {
  hrun kanban --board "$SMOKE_BOARD" create "smoke card" --assignee developer --workspace scratch --json || return $?
  CARD_ID=$(jq -r '.id // empty' "$OUTF" 2>/dev/null)
  printf '%s' "$CARD_ID" | grep -Eq '^t_[0-9a-z]+$' || { CARD_ID=""; return 1; }
}

step_dispatch() {
  hrun kanban --board "$SMOKE_BOARD" dispatch --dry-run --json || return $?
  jq -e --arg id "$CARD_ID" \
    '(.spawned | length) == 1 and .spawned[0].task_id == $id and .spawned[0].assignee == "developer"' \
    "$OUTF" >/dev/null 2>&1 || return 1
  hrun kanban --board "$SMOKE_BOARD" show "$CARD_ID" --json || return $?
  jq -e '.task.status == "ready" and (.runs | length) == 0 and ([.events[].kind] | any(. == "claimed" or . == "spawned") | not)' \
    "$OUTF" >/dev/null 2>&1 || return 1
}

ROLES_LINE=""
for CUR_STEP in validate profiles install revision doctor board card dispatch; do
  "step_$CUR_STEP"
  rc=$?
  add_line "step $CUR_STEP: $rc"
  if [ "$rc" -ne 0 ]; then
    say "step $CUR_STEP failed with code $rc"
    FAILED=$CUR_STEP
    break
  fi
done

# ---- 8. the summary -------------------------------------------------------------------------
if [ -z "$FAILED" ]; then
  add_line "$ROLES_LINE"
  add_line "card: $CARD_ID"
  add_line "SMOKE OK"
  CODE=0
else
  [ -z "$ROLES_LINE" ] || add_line "$ROLES_LINE"
  [ -z "$CARD_ID" ] || add_line "card: $CARD_ID"
  add_line "SMOKE FAIL at $FAILED"
  CODE=1
fi

if [ -n "$OUT" ]; then
  if ! ( set -C; umask 077; printf '%s' "$SUMMARY" >"$OUT" ) 2>/dev/null; then
    say "could not write the --out file"
    SUMMARY="${SUMMARY%SMOKE OK$'\n'}"
    SUMMARY="${SUMMARY%SMOKE FAIL at *$'\n'}"
    SUMMARY="${SUMMARY}SMOKE FAIL at out"$'\n'
    CODE=1
  fi
fi

printf '%s' "$SUMMARY"
exit "$CODE"
