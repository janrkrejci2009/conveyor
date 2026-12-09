#!/usr/bin/env python3
"""Run a Python script with the interpreter and the import path of the installed Hermes.

    python3 acceptance/run_in_hermes.py <script.py> [argument ...]

The `hermes` launcher starts its own Python, with its dependencies, and `hermes --print-runtime-command --module M`
prints, as a JSON list, the command that runs the module `M` in that Python. This script asks for a module that does not
exist, replaces the last statement of the command (the one that runs the module) with one that runs `<script.py>`, and
starts the result. `<script.py>` then runs where `import hermes_cli` works.

It exits with the exit code of the script, and with 2 and a line that starts with `not run:` when the launcher cannot be
asked or answers in a shape this script does not know.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

MODULE = "conveyor_acceptance_entry"
ENTRY = f"runpy.run_module('{MODULE}', run_name='__main__', alter_sys=True)"


def not_run(why: str) -> int:
    print(f"not run: {why}", file=sys.stderr)
    return 2


def runtime_command(argv: list) -> list:
    """The command `hermes --print-runtime-command` prints for a module that is not there, with the script in its place."""
    script = Path(argv[1]).resolve()
    if not script.is_file():
        raise ValueError("the script does not exist")
    done = subprocess.run(["hermes", "--print-runtime-command", "--module", MODULE], capture_output=True, text=True,
                          timeout=120, check=False, stdin=subprocess.DEVNULL)
    if done.returncode != 0:
        raise ValueError(f"`hermes --print-runtime-command` exited with {done.returncode}")
    command = json.loads(done.stdout)
    if (not isinstance(command, list) or len(command) < 4 or not all(isinstance(part, str) for part in command)
            or command[1:3] != ["-I", "-c"] or not command[3].endswith(ENTRY)):
        raise ValueError("the launcher answered in a shape this script does not know")
    code = command[3][:-len(ENTRY)] + f"runpy.run_path({str(script)!r}, run_name='__main__')"
    return [command[0], "-I", "-c", code, *command[4:], *argv[2:]]


def main(argv: list) -> int:
    if len(argv) < 2:
        return not_run("name the script to run.")
    try:
        command = runtime_command(argv)
    except FileNotFoundError:
        return not_run("`hermes` is not on PATH.")
    except Exception as error:
        return not_run(f"the Python of the Hermes install could not be found ({type(error).__name__}: {error}).")
    sys.stdout.flush()
    os.execv(command[0], command)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
