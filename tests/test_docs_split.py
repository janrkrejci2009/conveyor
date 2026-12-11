"""Acceptance tests for "README do conveyor reescrito 1/2: separar a documentação em docs por tema".

Owned by the Architect; the developer must not change this file. The long README sections move,
copied faithfully, to docs/ by theme. A section body in its destination equals the README body after
the substitutions below, applied in this order (specific first). README.md itself does not change in
this card; card 2/2 rewrites it and replaces the equality checks of this file.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"


def read(path):
    return Path(path).read_text(encoding="utf-8")


def sections(text):
    """`## ` heading -> body (stripped), outside fenced code blocks."""
    found, current, body, fenced = {}, None, [], False
    for line in text.splitlines():
        if line.startswith("```"):
            fenced = not fenced
        if not fenced and line.startswith("## "):
            if current is not None:
                found[current] = "\n".join(body).strip()
            current, body = line[3:].strip(), []
        elif current is not None:
            body.append(line)
    if current is not None:
        found[current] = "\n".join(body).strip()
    return found


def headings(text):
    fenced, out = False, []
    for line in text.splitlines():
        if line.startswith("```"):
            fenced = not fenced
        if not fenced and line.startswith("## "):
            out.append(line[3:].strip())
    return out


def general(text):
    text = re.sub(r"\[docs/([\w.-]+\.md)", r"[\1", text)
    return re.sub(r"\]\(docs/([\w.-]+\.md)", r"](\1", text)


SPECIFIC = {
    "Merge queue": [("See [docs/merge.md](docs/merge.md)", "See [Turn it on](#turn-it-on)"),
                    ("](docs/merge.md#required-checks-ci)", "](#required-checks-ci)")],
    "The review chain": [("See [docs/review-chain.md](docs/review-chain.md)", "See [Set it up](#set-it-up)")],
    "Plan review": [("as step 5 of the quick start does", "as step 5 of [the install steps](install.md#steps) does")],
}

TABLE = [
    ("How the parts fit", "concepts.md"), ("From card to merge", "concepts.md"),
    ("Write a card", "cards.md"), ("Choosing a method", "cards.md"), ("What a handoff carries", "cards.md"),
    ("Doctor findings", "reference.md"), ("What conveyor does on your machine", "reference.md"),
    ("Command reference", "reference.md"), ("What the skills tell a worker to do", "reference.md"),
    ("The review chain", "review-chain.md"), ("Merge queue", "merge.md"),
    ("Plan review", "plan-review.md"), ("Limits of version 0.1", "limits.md"),
]

NEW_DOCS = {
    "install.md": ["What the install script proves", "Requirements", "The Hermes home", "Steps"],
    "concepts.md": ["How the parts fit", "From card to merge"],
    "cards.md": ["Write a card", "Choosing a method", "What a handoff carries"],
    "reference.md": ["Doctor findings", "What conveyor does on your machine", "Command reference",
                     "What the skills tell a worker to do"],
    "plan-review.md": ["Plan review"],
    "limits.md": ["Limits of version 0.1"],
}

README = read(ROOT / "README.md")
README_SECTIONS = sections(README)


def expected(title, body):
    for old, new in SPECIFIC.get(title, []):
        body = body.replace(old, new)
    return general(body)


def quick_start_parts():
    paragraphs = README_SECTIONS["Quick start"].split("\n\n")

    def index(prefix):
        return next(i for i, p in enumerate(paragraphs) if p.startswith(prefix))

    status, need, home, first, example = (index(p) for p in (
        "Status:", "You need", "Hermes keeps its files", "The first `hermes` command", "The example uses"))
    assert status < need < home < first < example
    home_text = "\n\n".join(paragraphs[home:example]).replace(
        "This README calls that directory the Hermes home", "These docs call that directory the Hermes home")
    return {
        "What the install script proves": "\n\n".join(paragraphs[status:need]),
        "Requirements": "\n\n".join(paragraphs[need:home]),
        "The Hermes home": home_text,
        "Steps": "\n\n".join(paragraphs[example:]),
    }


def test_each_moved_section_is_equal_in_its_destination():
    for title, doc in TABLE:
        found = sections(read(DOCS / doc))
        assert title in found, f"{doc} has no '## {title}'"
        assert found[title] == expected(title, README_SECTIONS[title]), f"{doc} '## {title}' differs from the README"


def test_the_install_doc_is_equal_to_the_quick_start():
    found = sections(read(DOCS / "install.md"))
    for title, body in quick_start_parts().items():
        assert title in found, f"install.md has no '## {title}'"
        assert found[title] == general(body), f"install.md '## {title}' differs from the README quick start"


def test_the_new_docs_have_a_title_a_line_and_the_sections_in_order():
    for doc, wanted in NEW_DOCS.items():
        text = read(DOCS / doc)
        lines = [line for line in text.splitlines() if line.strip()]
        assert lines[0].startswith("# ") and not lines[1].startswith("#"), f"{doc} must open with '# title' and one line"
        assert headings(text) == wanted, f"{doc} sections: {headings(text)}"


def test_the_moved_sections_come_before_set_up_and_turn_on():
    for doc, title, before in (("review-chain.md", "The review chain", "Set it up"),
                               ("merge.md", "Merge queue", "Turn it on")):
        found = headings(read(DOCS / doc))
        assert title in found and found.index(title) < found.index(before), (doc, found)


def slug(heading):
    text = re.sub(r"[^\w\- ]", "", heading.strip().lower())
    return text.replace(" ", "-")


def anchors(path):
    return {slug(h) for h in re.findall(r"^#{1,6} (.+)$", read(path), re.M)}


def test_every_relative_link_in_the_docs_resolves():
    broken = []
    for doc in sorted(DOCS.glob("*.md")):
        for target in re.findall(r"\]\(([^)\s]+)\)", read(doc)):
            if re.match(r"[a-z]+:", target):
                continue
            path, _, anchor = target.partition("#")
            file = (doc.parent / path).resolve() if path else doc
            if not file.exists():
                broken.append(f"{doc.name}: {target}")
            elif anchor and file.suffix == ".md" and anchor not in anchors(file):
                broken.append(f"{doc.name}: {target}")
    assert broken == []


def test_fresh_install_follows_the_install_doc():
    assert "README" not in read(ROOT / "acceptance" / "fresh_install.sh")
    assert "docs/install.md" in read(ROOT / "acceptance" / "fresh_install.sh")
