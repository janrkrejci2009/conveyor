"""A throwaway Hermes runtime for live tests. Owned by the Architect; the developer does not change it.

`Runtime(repo, commit, base)` extracts the Hermes source at `commit` from the public clone `repo`
(CONVEYOR_HERMES_REPO, a clone of github.com/NousResearch/hermes-agent) with
`git archive` into `base/src`, and runs Python 3.14 from uv with the few packages the Kanban CLI
needs. HOME and HERMES_HOME point inside `base`; nothing reads or writes ~/.hermes, and no symlink
is made. The conveyor package is copied (not linked) to `base/pkg/conveyor` so the runtime can
import it.
"""

import io
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
V100 = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
BUILD_744 = "6242671083e953d57b6fa5eb2a7d919773503ae8"
RUNTIMES = {"v1.0.0": V100, "1.0.0+744": BUILD_744}
PACKAGES = ("ruamel.yaml==0.18.16", "pyyaml", "python-dotenv", "rich")
REAL_HERMES = Path.home() / ".hermes"


class Runtime:
    def __init__(self, repo: str, commit: str, base: Path):
        self.repo, self.commit, self.base = repo, commit, base
        self.src, self.home, self.pkg = base / "src", base / "home", base / "pkg"
        uv = shutil.which("uv")
        if not uv:
            raise RuntimeError("uv is not on PATH")
        self.uv = uv
        found = subprocess.run(["git", "-C", repo, "rev-parse", "--verify", f"{commit}^{{commit}}"],
                               capture_output=True, text=True, check=True).stdout.strip()
        if found != commit:
            raise RuntimeError(f"the clone does not have commit {commit}")
        archive = subprocess.run(["git", "-C", repo, "archive", "--format=tar", commit],
                                 capture_output=True, check=True).stdout
        self.src.mkdir(parents=True)
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(self.src, filter="data")
        (self.home / ".hermes").mkdir(parents=True)
        (self.pkg / "conveyor").mkdir(parents=True)
        for path in ROOT.glob("*.py"):
            shutil.copy2(path, self.pkg / "conveyor" / path.name)

    def env(self, **extra: str) -> dict:
        env = {"PATH": f"{Path(self.uv).parent}:/usr/bin:/bin", "HOME": str(self.home),
               "HERMES_HOME": str(self.home / ".hermes"), "PYTHONPATH": f"{self.src}:{self.pkg}",
               "TMPDIR": str(self.base), "LANG": "C.UTF-8"}
        if "UV_CACHE_DIR" in os.environ:
            env["UV_CACHE_DIR"] = os.environ["UV_CACHE_DIR"]
        env.update(extra)
        return env

    def python(self, *args: str, timeout: int = 600, **extra: str) -> subprocess.CompletedProcess:
        argv = [self.uv, "run", "-q", "--no-project", "--python", "3.14"]
        for package in PACKAGES:
            argv += ["--with", package]
        return subprocess.run(argv + ["python", *args], capture_output=True, text=True, env=self.env(**extra),
                              cwd=self.base, timeout=timeout)

    def hermes(self, *args: str, **extra: str) -> subprocess.CompletedProcess:
        return self.python("-m", "hermes_cli.main", *args, **extra)

    def facts(self) -> dict:
        code = ("import json, os, sys, hermes_cli; print(json.dumps({'executable': os.path.realpath(sys.executable),"
                " 'prefix': os.path.realpath(sys.prefix), 'version': sys.version.split()[0],"
                " 'hermes_cli': os.path.realpath(hermes_cli.__file__)}))")
        done = self.python("-c", code)
        if done.returncode != 0:
            raise RuntimeError(done.stderr[-2000:])
        import json
        return json.loads(done.stdout)
