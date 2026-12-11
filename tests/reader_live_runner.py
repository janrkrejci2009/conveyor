"""Runs INSIDE a Hermes runtime (tests/hermes_runtime.py): one db_runner call, as a worker hook would make it.

Usage: python reader_live_runner.py <board in argv> <task>
The worker's board comes from HERMES_KANBAN_BOARD, as in a dispatched worker. Prints JSON with
the command result and the runner's last failure.
"""

import json
import os
import sys
import time

from conveyor import kanban, reader

runner = reader.db_runner(os.environ.get("HERMES_KANBAN_BOARD"), time.monotonic() + 20)
done = runner(kanban.show_argv(sys.argv[1], sys.argv[2]), kanban.TIMEOUT_SECONDS)
print(json.dumps({"returncode": done.returncode, "stdout": done.stdout, "stderr": done.stderr,
                  "failure": runner.failure}))
