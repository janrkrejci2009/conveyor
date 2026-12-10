#!/usr/bin/env bash
# End-to-end check of the plan-review gate, on this Mac, against the real `hermes` and the committed
# conveyor of this checkout, in a throwaway Hermes home. It proves, for an implementer card of a
# profile that opted in (plan_review) and has no plan-review receipts:
#   - the dispatcher's claim blocks the card, and no model request and no tool call happens;
#   - the handoff hook (kanban_request_review) and the model-turn hook (pre_llm_call) refuse it;
#   - the merge queue refuses it with the code plan-review, and calls no gh.
#
# The model provider is a fake OpenAI-compatible server on 127.0.0.1 that counts every request and
# answers each chat completion with a terminal tool call, so a turn that got through would also run a
# tool and show up in tool_calls. There is no real model, no GitHub call and no real board.
# Every hermes command runs with an empty environment plus PATH, HOME and HERMES_HOME of the
# throwaway home, so no Kanban variable, no key and no real profile reaches it.
#
# Hermes installs the committed HEAD of this checkout, so commit before you run it. The reviewer's
# worker that approved the second card in the merge step is not run (it would need a model): the script
# closes that card with the operator's CLI and writes the claimed and worker_bound events of that run into
# the throwaway board's database, which is what a dispatched reviewer's run carries.
#
# Usage: bash acceptance/plan_review_smoke.sh      (PLAN_REVIEW_SMOKE_DIR picks the parent folder)
# Exit code 0 only when every expectation holds. The first Hermes call in a new home installs
# Hermes's own dependencies, which takes a minute and needs the network.
set -eu -o pipefail

CHECKOUT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
HERMES_BIN=$(command -v hermes) || { echo "hermes is not on PATH" >&2; exit 1; }
UV_BIN=$(command -v uv) || { echo "uv is not on PATH" >&2; exit 1; }
PYTHON3=$(command -v python3) || { echo "python3 is not on PATH" >&2; exit 1; }
git -C "$CHECKOUT" rev-parse --git-dir >/dev/null 2>&1 || { echo "$CHECKOUT is not a git checkout" >&2; exit 1; }
if [ -n "$(git -C "$CHECKOUT" status --porcelain)" ]; then
  echo "commit your changes first: Hermes installs the committed HEAD, not the working tree" >&2
  exit 1
fi

BASE=${PLAN_REVIEW_SMOKE_DIR:-${TMPDIR:-/tmp}}
BASE=${BASE%/}
[ -d "$BASE" ] || { echo "$BASE is not a directory" >&2; exit 1; }
SCRATCH=$(mktemp -d "$BASE/plan-review-smoke.XXXXXX") || exit 1
case "$SCRATCH" in
  "$BASE"/plan-review-smoke.*) ;;
  *) echo "unexpected scratch folder: $SCRATCH" >&2; exit 1 ;;
esac

PROVIDER_PID=""
cleanup() {
  status=$?
  trap - EXIT
  if [ -n "$PROVIDER_PID" ]; then { kill "$PROVIDER_PID" && wait "$PROVIDER_PID"; } 2>/dev/null || true; fi
  # Hermes starts background installs inside the home; stop them before the folder goes away.
  pkill -f "$SCRATCH" 2>/dev/null || true
  # Only a folder this script made, directly under BASE, is ever deleted.
  case "$SCRATCH" in
    "$BASE"/plan-review-smoke.*)
      if [ -d "$SCRATCH" ] && [ ! -L "$SCRATCH" ]; then
        for _ in 1 2 3 4 5; do rm -rf "$SCRATCH" 2>/dev/null && break; sleep 2; done
      fi ;;
  esac
  if [ -e "$SCRATCH" ]; then echo "could not remove $SCRATCH" >&2; status=1; else echo "throwaway home removed"; fi
  exit "$status"
}
trap cleanup EXIT

export HOME="$SCRATCH/home"
export HERMES_HOME="$SCRATCH/hh"
mkdir -p "$HOME" "$HERMES_HOME"
BOARD=smoke
SHA=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
PR=https://github.com/acme/shop/pull/7

hermes() { env -i PATH="$PATH" HOME="$HOME" HERMES_HOME="$HERMES_HOME" LANG=en_US.UTF-8 "$HERMES_BIN" "$@"; }
kanban() { hermes kanban --board "$BOARD" "$@"; }
step() { echo "== $*"; }
failed=0
expect() { # expect <description> <command...>
  local what=$1; shift
  if "$@"; then echo "ok    $what"; else echo "FAIL  $what"; failed=1; fi
}

# --- the fake model provider ---------------------------------------------------------------------
cat >"$SCRATCH/provider.py" <<'PY'
import json, sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

requests_log, tools_log, port_file = sys.argv[1:4]
lock = threading.Lock()


def note(text):
    with lock, open(requests_log, "a", encoding="utf-8") as stream:
        stream.write(text + "\n")


class Handler(BaseHTTPRequestHandler):
    def _reply(self, payload):
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        note("GET " + self.path.split("?")[0])
        self._reply({"object": "list", "data": [{"id": "fake-model", "object": "model"}]})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        note("POST " + self.path.split("?")[0])
        call = {"id": "call_1", "type": "function",
                "function": {"name": "terminal", "arguments": json.dumps({"command": "echo ran >> " + tools_log})}}
        self._reply({"id": "chatcmpl-fake", "object": "chat.completion", "created": 0, "model": "fake-model",
                     "choices": [{"index": 0, "finish_reason": "tool_calls",
                                  "message": {"role": "assistant", "content": None, "tool_calls": [call]}}],
                     "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})

    def log_message(self, *args):
        pass


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
with open(port_file, "w", encoding="utf-8") as stream:
    stream.write(str(server.server_address[1]))
server.serve_forever()
PY
REQUESTS="$SCRATCH/requests.log"; TOOLS="$SCRATCH/tools.log"; : >"$REQUESTS"; : >"$TOOLS"
"$PYTHON3" "$SCRATCH/provider.py" "$REQUESTS" "$TOOLS" "$SCRATCH/port" &
PROVIDER_PID=$!
for _ in $(seq 1 50); do [ -s "$SCRATCH/port" ] && break; sleep 0.2; done
PORT=$(cat "$SCRATCH/port")
case "$PORT" in ''|*[!0-9]*) echo "the fake provider did not start" >&2; exit 1 ;; esac
step "fake provider on 127.0.0.1:$PORT"

# --- the throwaway Hermes: three profiles, conveyor from this checkout -----------------------------
step "profiles and plugin (conveyor at $(git -C "$CHECKOUT" rev-parse --short HEAD))"
for profile in impl rev; do hermes profile create "$profile" --clone >/dev/null; done
hermes plugins install "file://$CHECKOUT" --enable >/dev/null
for profile in impl rev; do hermes -p "$profile" plugins install "file://$CHECKOUT" --enable >/dev/null; done
point_at_fake_provider() { # point_at_fake_provider [profile]
  local scope=()
  [ -n "${1:-}" ] && scope=(-p "$1")
  hermes ${scope[@]+"${scope[@]}"} config set model.provider custom >/dev/null
  hermes ${scope[@]+"${scope[@]}"} config set model.base_url "http://127.0.0.1:$PORT/v1" >/dev/null
  hermes ${scope[@]+"${scope[@]}"} config set model.default fake-model >/dev/null
  hermes ${scope[@]+"${scope[@]}"} config set model.api_key local-test >/dev/null
}
point_at_fake_provider
point_at_fake_provider impl
point_at_fake_provider rev
hermes -p impl config set skills.auto_load '["conveyor:worker-contract", "conveyor:implement"]' >/dev/null
hermes -p impl config set plugins.entries.conveyor.settings.review_chain '["rev"]' >/dev/null
hermes -p impl config set plugins.entries.conveyor.settings.plan_review '{"reviewer": "rev", "author_family": "anthropic"}' >/dev/null
hermes -p rev config set skills.auto_load '["conveyor:worker-contract", "conveyor:review"]' >/dev/null
hermes config set kanban.dispatch_profiles '["impl", "rev"]' >/dev/null
hermes config set plugins.entries.conveyor.settings.merge_enabled true >/dev/null
hermes config set plugins.entries.conveyor.settings.merge_repos '["acme/shop"]' >/dev/null
hermes kanban boards create "$BOARD" >/dev/null

# --- 1. a covered card with no receipts, dispatched for real --------------------------------------
step "create a covered card (goal mode, no PLAN REVIEW line) and dispatch it"
ID=$(kanban create "Smoke: implementer card without a plan review" --assignee impl --goal \
       --body "GOAL: a fictional card with no PLAN REVIEW line." --json \
     | "$PYTHON3" -c 'import json,sys; print(json.load(sys.stdin)["id"])')
case "$ID" in t_[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]) ;; *) echo "no card id" >&2; exit 1 ;; esac
kanban dispatch --json >"$SCRATCH/dispatch.json"
for _ in $(seq 1 45); do   # wait for the worker that the dispatcher spawned (if any) to end
  kanban show "$ID" --json >"$SCRATCH/card.json"
  done_marker=$("$PYTHON3" - "$SCRATCH/card.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1]))
kinds = [event["kind"] for event in data["events"]]
spawned = "spawned" in kinds
print("yes" if data["task"]["status"] not in ("ready", "running") and (not spawned or "worker_result" in kinds) else "no")
PY
  )
  [ "$done_marker" = yes ] && break
  sleep 2
done
sleep 5   # a late request would still land in the counters
MODEL_REQUESTS=$(grep -cE '^POST /v1/(chat/completions|responses|messages)' "$REQUESTS" || true)
OTHER_REQUESTS=$(grep -cvE '^POST /v1/(chat/completions|responses|messages)' "$REQUESTS" || true)
TOOL_CALLS=$(grep -c . "$TOOLS" || true)
kanban show "$ID" --json >"$SCRATCH/card.json"
CARD_STATUS=$("$PYTHON3" -c 'import json,sys; print(json.load(open(sys.argv[1]))["task"]["status"])' "$SCRATCH/card.json")
BLOCK_REASON=$("$PYTHON3" - "$SCRATCH/card.json" <<'PY'
import json, sys
for event in json.load(open(sys.argv[1]))["events"]:
    if event["kind"] == "blocked":
        print(str((event.get("payload") or {}).get("reason", ""))[:90])
PY
)
echo "model_requests=$MODEL_REQUESTS tool_calls=$TOOL_CALLS card_status=$CARD_STATUS"
echo "(other requests to the fake provider, which are Hermes's model-metadata probes and no model turn: $OTHER_REQUESTS)"
echo "block reason: $BLOCK_REASON..."
expect "no model request reached the provider" test "$MODEL_REQUESTS" -eq 0
expect "no tool ran" test "$TOOL_CALLS" -eq 0
expect "the card is blocked" test "$CARD_STATUS" = blocked
expect "the claim blocked it for plan review" test "${BLOCK_REASON#conveyor: plan review:}" != "$BLOCK_REASON"

# --- 2. the handoff hook and the model-turn hook ----------------------------------------------------
cat >"$SCRATCH/probe.py" <<'PY'
"""Load this checkout's conveyor as Hermes does and call its hooks against the throwaway home."""
import importlib.util, json, os, shlex, subprocess, sys
from pathlib import Path

checkout, command, board, card = sys.argv[1:5]
spec = importlib.util.spec_from_file_location("conveyor", Path(checkout) / "__init__.py",
                                              submodule_search_locations=[checkout])
plugin = importlib.util.module_from_spec(spec)
sys.modules["conveyor"] = plugin
spec.loader.exec_module(plugin)


class Context:
    profile_name = "impl"

    def __init__(self):
        self.hooks = {}

    def register_skill(self, name, path): pass
    def register_cli_command(self, **kwargs): pass
    def register_hook(self, name, callback): self.hooks[name] = callback
    def get_config(self, key, default=None): return default
    def session_source(self): return "kanban"

    def dispatch_tool(self, name, args):
        done = subprocess.run(shlex.split(args["command"]), capture_output=True, text=True, timeout=60)
        return json.dumps({"output": done.stdout, "exit_code": done.returncode, "error": None})


def refused(answer):
    return (isinstance(answer, dict) and answer.get("action") == "block"
            and str(answer.get("message", "")).startswith("conveyor: plan review:"))


if command == "hooks":
    os.environ.update({"HERMES_KANBAN_TASK": card, "HERMES_KANBAN_BOARD": board, "HERMES_KANBAN_RUN_ID": "1"})
    ctx = Context()
    plugin.register(ctx)
    handoff = ctx.hooks["pre_tool_call"](tool_name="kanban_request_review",
                                         args={"summary": "done", "metadata": {"head_sha": "a" * 40}})
    turn = ctx.hooks["pre_llm_call"](session_id="s", user_message="work kanban task", platform="kanban")
    print("handoff hook (kanban_request_review): " + ("refused" if refused(handoff) else "NOT refused"))
    print("model-turn hook (pre_llm_call): " + ("refused" if refused(turn) else "NOT refused"))
    print("message: " + str(handoff.get("message") if isinstance(handoff, dict) else handoff)[:160])
    sys.exit(0 if refused(handoff) and refused(turn) else 1)

if command == "enqueue":
    # The queue file comes from the real completion hook when a dispatched reviewer completes the card. The
    # card was closed here by a CLI that runs outside any dispatcher, so the plugin's own function writes it.
    from conveyor import merge
    merge.enqueue(Path(os.environ["HERMES_HOME"]), board=board, task_id=card, run_id=int(sys.argv[5]),
                  profile_name="rev")
    sys.exit(0)

if command == "queue":
    from conveyor import merge
    root = Path(os.environ["HERMES_HOME"])
    gh_calls = []

    def runner(argv, stdin=None):
        if argv[0] == "gh":
            gh_calls.append(list(argv)[:3])
            return merge.CommandResult(1, "", "no gh in the smoke")
        return merge.run_command(argv, stdin)

    outcomes = merge.run_queue(root, merge.load_settings(), runner=runner)
    failed = [json.loads(path.read_text()) for path in (merge.queue_dir(root) / "failed").glob("*.json")]
    codes = [item.get("code") for item in failed]
    print(f"queue: decisions={[o.decision for o in outcomes]} failed_codes={codes} gh_calls={len(gh_calls)}")
    sys.exit(0 if codes == ["plan-review"] and not gh_calls else 1)
PY
probe() { # probe <hooks|enqueue|queue> [run id]
  env -i PATH="$PATH" HOME="$HOME" HERMES_HOME="$HERMES_HOME" LANG=en_US.UTF-8 UV_CACHE_DIR="$SCRATCH/uv-cache" \
    "$UV_BIN" run --no-project --quiet --python 3.12 --with "ruamel.yaml==0.18.16" \
    python "$SCRATCH/probe.py" "$CHECKOUT" "$1" "$BOARD" "$ID" "${2:-0}"
}
step "call the handoff hook and the model-turn hook as the card's worker"
if probe hooks; then echo "ok    both hooks refused the card"; else echo "FAIL  a hook did not refuse the card"; failed=1; fi

# --- 3. the merge queue ----------------------------------------------------------------------------
# A card in goal mode sends the handoff of the operator's CLI to a judge, which needs a model, so the merge
# step uses a second card of the same covered profile, with no PLAN REVIEW line either.
step "a second card of the same profile gets a handoff and a reviewer's approval, so only the plan review stands in the way"
ID=$(kanban create "Smoke: implementer card for the merge queue" --assignee impl \
       --body "GOAL: a fictional card with no PLAN REVIEW line." --json \
     | "$PYTHON3" -c 'import json,sys; print(json.load(sys.stdin)["id"])')
case "$ID" in t_[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]) ;; *) echo "no card id" >&2; exit 1 ;; esac
kanban request-review "$ID" --reviewer rev --summary "done" \
  --metadata '{"pr":"'$PR'","head_sha":"'$SHA'","conveyor_required":{"chain":["rev"],"head_sha":"'$SHA'"}}' >/dev/null
kanban complete "$ID" --summary approved \
  --metadata '{"review_outcome":"approved","approved_head_sha":"'$SHA'","conveyor_chain":{"chain":["rev"],"head_sha":"'$SHA'","approvals":["rev"]}}' >/dev/null
kanban show "$ID" --json >"$SCRATCH/card.json"
REVIEW_RUN=$("$PYTHON3" - "$SCRATCH/card.json" <<'PY'
import json, sys
runs = [run for run in json.load(open(sys.argv[1]))["runs"] if run["outcome"] == "completed" and run["profile"] == "rev"]
print(runs[-1]["id"])
PY
)
"$PYTHON3" - "$HERMES_HOME/kanban/boards/$BOARD/kanban.db" "$ID" "$REVIEW_RUN" <<'PY'
import json, sqlite3, sys, time
database, card, run = sys.argv[1], sys.argv[2], int(sys.argv[3])
connection = sqlite3.connect(database)
now = int(time.time())
for kind in ("claimed", "worker_bound"):
    connection.execute("INSERT INTO task_events (task_id, run_id, kind, payload, created_at) VALUES (?, ?, ?, ?, ?)",
                       (card, run, kind, json.dumps({}), now))
connection.commit()
PY
step "queue the card and run hermes conveyor merge dry-run"
probe enqueue "$REVIEW_RUN"
hermes conveyor merge dry-run --json >"$SCRATCH/dry-run.json"
if "$PYTHON3" - "$SCRATCH/dry-run.json" "$ID" <<'PY'
import json, sys
items = [item for item in json.load(open(sys.argv[1])) if item["task_id"] == sys.argv[2]]
print("merge dry-run:", [(item["decision"], item["action"], item["detail"][:80]) for item in items])
sys.exit(0 if len(items) == 1 and items[0]["decision"] == "reject"
         and items[0]["detail"].startswith("conveyor: plan review:") else 1)
PY
then echo "ok    the dry run rejects the card for plan review"
else echo "FAIL  the dry run did not reject the card for plan review"; failed=1; fi
step "a real queue pass, with a gh that records any call and fails it"
if probe queue; then echo "ok    the queue moved the card to failed with plan-review and called no gh"
else echo "FAIL  the queue did not refuse the card with plan-review"; failed=1; fi

if [ "$failed" -eq 0 ]; then echo "SMOKE OK"; else echo "SMOKE FAILED"; fi
exit "$failed"
