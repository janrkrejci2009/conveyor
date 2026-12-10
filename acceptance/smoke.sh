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
# Success is published only after the throwaway root is confirmed gone: a cleanup that fails turns
# the run into SMOKE FAIL at cleanup.
#
# Exit codes: 0 ok; 1 a step failed or the cleanup failed; 2 a pre-check refused (nothing was
#             created or run); 129, 130, 143 the script was stopped by HUP, INT or TERM.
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
OUT_SET=0
CLEAN_TRIED=0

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
      [ "$OUT_SET" -eq 0 ] || refuse "--out given twice"
      OUT_SET=1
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
# An empty value is a value that was given and is not an absolute path, so it is refused here.
if [ "$OUT_SET" -eq 1 ]; then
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

# Returns 0 only when the root is gone. Deletes only the root this run created: same canonical
# path, a conveyor-smoke.* directory directly under the canonical TMPDIR, owned by us and not a
# link. Never HOME, HERMES_HOME or --out.
cleanup_root() {
  local top
  [ -n "$ROOT" ] || return 0
  { [ -e "$ROOT" ] || [ -L "$ROOT" ]; } || return 0
  top=$(canon_dir "$ROOT") || return 1
  if [ "$top" = "$ROOT" ] && [ -d "$ROOT" ] && [ ! -L "$ROOT" ] && [ -O "$ROOT" ]; then
    case "$ROOT" in
      "$TMPC"/conveyor-smoke.*)
        rm -rf -- "$ROOT" 2>/dev/null
        if [ -e "$ROOT" ]; then
          # A read-only file or directory inside the root can block the delete: open it up once.
          chmod -R u+rwX -- "$ROOT" 2>/dev/null
          rm -rf -- "$ROOT" 2>/dev/null
        fi
        ;;
      *) return 1 ;;
    esac
  else
    return 1
  fi
  { [ -e "$ROOT" ] || [ -L "$ROOT" ]; } && return 1
  return 0
}
cleanup_at_exit() {
  [ "$CLEAN_TRIED" -eq 0 ] || return 0
  CLEAN_TRIED=1
  cleanup_root || say "cleanup failed: the throwaway root was left in place"
}

# ---- 7. cancellation: supervised steps, one cleanup point ---------------------------------
# Job control gives every background step its own process group (the group id is the step's pid),
# so a signal reaches the step and everything it started, even a grandchild whose parent is gone.
set -m
group_alive() { kill -0 -- "-$1" 2>/dev/null; }
wait_group_gone() {
  local pgid=$1 tenths=$2 i=0
  while group_alive "$pgid"; do
    [ "$i" -lt "$tenths" ] || return 1
    sleep 0.1
    i=$((i + 1))
  done
  return 0
}
# Forward $2 to the group, then escalate in bounded steps: TERM, then KILL.
stop_group() {
  local pgid=$1 sig=$2
  group_alive "$pgid" || return 0
  kill -s "$sig" -- "-$pgid" 2>/dev/null
  wait_group_gone "$pgid" 20 && return 0
  kill -s TERM -- "-$pgid" 2>/dev/null
  wait_group_gone "$pgid" 20 && return 0
  kill -s KILL -- "-$pgid" 2>/dev/null
  wait_group_gone "$pgid" 30
}
on_signal() {
  local code=$1 sig=$2
  trap '' TERM INT HUP
  say "stopped by signal during step $CUR_STEP"
  if [ "$CHILD" -gt 0 ]; then
    stop_group "$CHILD" "$sig" || say "a process of step $CUR_STEP did not stop"
    { wait "$CHILD"; } 2>/dev/null
  fi
  exit "$code"
}
trap cleanup_at_exit EXIT
trap 'on_signal 143 TERM' TERM
trap 'on_signal 130 INT' INT
trap 'on_signal 129 HUP' HUP

# ---- 4. the clean environment for every hermes and git call after the root ------------------
HOME_T="$ROOT/home"
HH="$ROOT/hermes"
TMP_T="$ROOT/tmp"
LOG="$ROOT/log.txt"
OUTF="$ROOT/last.out"
mkdir -p "$HOME_T" "$HH" "$TMP_T" || { say "cannot prepare the throwaway root"; exit 1; }
: >"$LOG"

if [ "$OUT_SET" -eq 1 ]; then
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
  local rc
  "${CLEAN[@]}" "$@" >"$OUTF" 2>>"$LOG" </dev/null &
  CHILD=$!
  { wait "$CHILD"; } 2>/dev/null
  rc=$?
  # Anything the step left running in its group is stopped before the next step starts.
  stop_group "$CHILD" TERM || say "a process of step $CUR_STEP did not stop"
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
  local p got
  for p in $TRIO; do
    grun -C "$(plugin_dir "$p")" rev-parse HEAD || return $?
    got=$(head -n 1 "$OUTF")
    [ "$got" = "$SHA" ] || return 1
  done
}

step_doctor() {
  local p want
  hrun -p developer conveyor doctor developer qa-reviewer security-reviewer --json || return $?
  jq -e 'type == "array" and length == 3 and all(.[]; type == "object")' "$OUTF" >/dev/null 2>&1 || return 1
  # Each profile once, its single role, ok true and an explicit empty findings list: a missing or
  # malformed field is a failure, never a pass.
  for p in $TRIO; do
    want=$(role_of "$p")
    jq -e --arg p "$p" --arg r "$want" \
      '[.[] | select(.profile == $p)] | length == 1 and (.[0].roles == [$r]) and (.[0].ok == true) and (.[0].findings == [])' \
      "$OUTF" >/dev/null 2>&1 || return 1
  done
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
  local slug path
  hrun kanban boards create "$SMOKE_BOARD" || return $?
  hrun kanban boards list --json || return $?
  jq -e 'type == "array"' "$OUTF" >/dev/null 2>&1 || return 1
  # Both boards must be listed exactly once, each with a database path inside the root.
  for slug in "$SMOKE_BOARD" default; do
    path=$(jq -r --arg s "$slug" '[.[] | select(type == "object" and .slug == $s)] | if length == 1 and (.[0].db_path | type) == "string" then .[0].db_path else empty end' "$OUTF" 2>/dev/null)
    [ -n "$path" ] || return 1
    db_inside_root "$path" || return 1
  done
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
    '(.spawned | type) == "array" and (.spawned | length) == 1 and .spawned[0].task_id == $id and .spawned[0].assignee == "developer"' \
    "$OUTF" >/dev/null 2>&1 || return 1
  hrun kanban --board "$SMOKE_BOARD" show "$CARD_ID" --json || return $?
  jq -e '.task.status == "ready" and (.runs == []) and ((.events | type) == "array") and ([.events[].kind] | any(. == "claimed" or . == "spawned") | not)' \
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
# The verdict is published only after the root is confirmed gone, so a cleanup that fails can
# never leave a SMOKE OK behind.
add_roles_and_card() {
  [ -z "$ROLES_LINE" ] || add_line "$ROLES_LINE"
  [ -z "$CARD_ID" ] || add_line "card: $CARD_ID"
}
CODE=0
[ -z "$FAILED" ] || CODE=1
add_roles_and_card

CLEAN_TRIED=1
if ! cleanup_root; then
  say "cleanup failed: the throwaway root was left in place"
  add_line "step cleanup: 1"
  [ -n "$FAILED" ] || FAILED="cleanup"
  CODE=1
fi

if [ -z "$FAILED" ]; then
  add_line "SMOKE OK"
else
  add_line "SMOKE FAIL at $FAILED"
fi

if [ "$OUT_SET" -eq 1 ]; then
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
