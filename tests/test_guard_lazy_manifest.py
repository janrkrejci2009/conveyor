"""Acceptance tests of Guardas v31 8/11, correção 1: the merge guard imports `verificador.manifesto` only on use.

`gates` imports `merge`, which imports `guard`. If `guard` imports the manifest at module level, the manifest (which
puts its own folder in `sys.path`) is loaded by any `from conveyor import gates`. Every check runs in a fresh
interpreter, where the first import really happens. No real data.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = str(Path(__file__).resolve().parent.parent)

PRELUDE = """
import importlib.util, sys
root = sys.argv[1]
start = list(sys.path)
spec = importlib.util.spec_from_file_location("conveyor", root + "/__init__.py", submodule_search_locations=[root])
module = importlib.util.module_from_spec(spec)
sys.modules["conveyor"] = module
spec.loader.exec_module(module)
"""

IMPORT_ONLY = PRELUDE + """
from conveyor import {name}
assert "conveyor.verificador.manifesto" not in sys.modules, "imported too early"
assert sys.path == start, "sys.path changed"
print("ok")
"""

FIRST_USE = PRELUDE + """
from conveyor import guard
assert "conveyor.verificador.manifesto" not in sys.modules, "imported too early"
entry = ("100644", "0" * 40)
guard._raw_diff = lambda git_dir, old, new: {"conftest.py": ("M", entry), "tests/test_novo.py": ("A", entry)}
before = list(sys.path)
assert guard._hidden_in_merge(None, "c" * 40, ["a" * 40, "b" * 40]) is True, "surface not seen"
guard._raw_diff = lambda git_dir, old, new: {"tests/test_novo.py": ("A", entry)}
assert guard._hidden_in_merge(None, "c" * 40, ["a" * 40, "b" * 40]) is False, "a test file seen as surface"
assert "conveyor.verificador.manifesto" in sys.modules, "the manifest was never used"
assert sys.path == before == start, "sys.path changed"
print("ok")
"""


def fresh(script):
    done = subprocess.run([sys.executable, "-c", script, ROOT], capture_output=True, text=True, timeout=120,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert done.returncode == 0 and done.stdout.strip() == "ok", done.stderr[-2000:]


@pytest.mark.parametrize("name", ["gates", "merge", "guard"])
def test_the_import_of_the_module_does_not_load_the_manifest_nor_touch_sys_path(name):
    fresh(IMPORT_ONLY.format(name=name))


def test_the_first_use_of_the_surface_rule_loads_the_manifest_and_restores_sys_path():
    fresh(FIRST_USE)
