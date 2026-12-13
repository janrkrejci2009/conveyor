import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GONE = re.compile("stage_model|review_model|review_provider")


def test_nothing_of_the_per_review_model_switch_is_left():
    left = []
    for path in sorted(ROOT.rglob("*")):
        parts = path.relative_to(ROOT).parts
        if not path.is_file() or parts[0] in (".git", ".pytest_cache", "tests", ".worktrees", ".audit") or "__pycache__" in parts \
                or path.name == "CHANGELOG.md":
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if GONE.search(text) or GONE.search(path.name):
            left.append(str(path.relative_to(ROOT)))
    assert left == []


def test_no_cron_or_scheduler_is_left_for_the_merge():
    left = []
    for name in ("README.md", "docs/merge.md", "docs/install.md", "docs/concepts.md", "docs/cards.md",
                 "docs/reference.md", "docs/plan-review.md", "docs/limits.md", "docs/review-chain.md",
                 "plugin.yaml", "docs/catalog-entry.yaml"):
        text = (ROOT / name).read_text(encoding="utf-8")
        left += [name for word in (r"launchd", r"systemd", r"crontab", r"conveyor-merge", r"merge run\b") if re.search(word, text)]
    assert left == []
