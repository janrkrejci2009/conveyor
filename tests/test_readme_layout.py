"""Acceptance tests for "README do conveyor reescrito 2/2: escrever o README curto".

Owned by the Architect; the developer must not change this file. README.md becomes a short page:
what conveyor is, how it works (a Mermaid drawing), requirements, a quick start and a map of docs/.
Items a to j of the card body, plus the facts check: every inline code token of the long README
(main at 7b86a74) still appears, between backticks, in README.md or in docs/*.md.
"""

import re
from pathlib import Path

from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
MANIFEST = YAML(typ="safe").load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))

HEADINGS = ["Concepts", "How it works", "Requirements", "Quick start", "Status and limits", "Documentation",
            "Run the tests", "Credits and license"]
TERMS = ["Profile", "Card", "Brief", "Implementer", "Reviewer", "Review chain", "Merge queue", "Hermes home"]
NODES = {"card", "impl", "rev1", "rev2", "queue", "main"}
EDGES = sorted([("card", "impl"), ("impl", "rev1"), ("rev1", "impl"), ("impl", "rev2"), ("rev2", "impl"),
                ("rev2", "queue"), ("queue", "main")])


def read(path):
    return Path(path).read_text(encoding="utf-8")


README = read(ROOT / "README.md")
LINES = README.splitlines()


def headings(text):
    fenced, out = False, []
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        if not fenced and line.startswith("## "):
            out.append(line[3:].strip())
    return out


def section(title, text=README):
    """Body of `## title` up to the next `## ` heading outside a fence, or the end."""
    fenced, inside, body = False, False, []
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        if not fenced and line.startswith("## "):
            if inside:
                break
            inside = line[3:].strip() == title
            continue
        if inside:
            body.append(line)
    assert inside or body, f"no '## {title}' section"
    return "\n".join(body)


def section_start(title):
    return LINES.index(f"## {title}")


def term_regex(term):
    return re.compile(rf"(?<![\w-]){re.escape(term)}(s)?(?![\w-])", re.I)


def opening_end():
    """Index of the first line after the opening paragraph."""
    i = 2
    while i < len(LINES) and LINES[i].strip():
        i += 1
    return i


# a) ---------------------------------------------------------------------------------------------

def test_a_the_readme_has_at_most_180_lines():
    assert len(LINES) <= 180, f"README.md has {len(LINES)} lines"


# b) ---------------------------------------------------------------------------------------------

def test_b_the_title_is_followed_by_one_opening_paragraph_that_names_pstack():
    assert LINES[0].startswith("# ") and not LINES[0].startswith("## ")
    assert LINES[1] == "", "one blank line between the title and the opening paragraph"
    assert LINES[2].strip() and not LINES[2].lstrip().startswith(("#", "<", "[!", "![", "|", "-", ">")), \
        "the opening paragraph comes right after the title, with no badge, comment or heading"
    end = opening_end()
    paragraph = " ".join(LINES[2:end])
    assert "pstack" in paragraph
    assert "faster" not in paragraph.lower()
    rest = LINES[end:section_start(HEADINGS[0])]
    assert all(not line.strip() for line in rest), "nothing but the opening paragraph before the first '##'"


# c) ---------------------------------------------------------------------------------------------

def test_c_the_sections_are_exactly_these_in_this_order():
    assert headings(README) == HEADINGS


# d) ---------------------------------------------------------------------------------------------

def concept_rows():
    body = [line for line in section("Concepts").splitlines() if line.strip()]
    assert body and all(line.startswith("|") for line in body), "Concepts holds only the table"
    assert re.fullmatch(r"\|\s*Term\s*\|\s*Meaning\s*\|", body[0]), body[0]
    assert re.fullmatch(r"\|\s*:?-+:?\s*\|\s*:?-+:?\s*\|", body[1]), body[1]
    rows = []
    for line in body[2:]:
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        assert len(cells) == 2, line
        rows.append((cells[0].strip("*").strip(), cells[1], line))
    return rows


def test_d_concepts_is_the_table_of_the_terms_in_order():
    assert [term for term, _, _ in concept_rows()] == TERMS


def test_d_each_meaning_cites_only_terms_defined_above():
    rows = concept_rows()
    for i, (term, meaning, _) in enumerate(rows):
        later = [other for other, _, _ in rows[i + 1:] if term_regex(other).search(meaning)]
        assert later == [], f"the meaning of {term} uses {later}, defined further down"


def test_d_after_the_opening_each_term_first_appears_on_its_own_row():
    start = opening_end()
    for term, _, row in concept_rows():
        first = next(i for i in range(start, len(LINES)) if term_regex(term).search(LINES[i]))
        assert LINES[first] == row, f"{term!r} first appears on line {first + 1}: {LINES[first]!r}"


def test_d_the_readme_never_names_the_architect():
    assert not re.search(r"\barchitect", README, re.I)


# e) ---------------------------------------------------------------------------------------------

def mermaid_block():
    body = section("How it works")
    blocks = re.findall(r"^```mermaid\n(.*?)^```[ \t]*$", body, re.M | re.S)
    assert len(blocks) == 1, "How it works holds exactly one mermaid block"
    assert README.count("```mermaid") == 1
    return blocks[0], body


def test_e_the_drawing_is_one_flowchart_with_the_six_nodes_and_the_seven_edges():
    block, _ = mermaid_block()
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    assert lines[0] in ("flowchart LR", "flowchart TD"), lines[0]
    nodes, edges = [], []
    for line in lines[1:]:
        node = re.fullmatch(r'(\w+)\["[^"\n]+"\]', line)
        edge = re.fullmatch(r'(\w+)\s*-->(?:\|"[^"\n]+"\|)?\s*(\w+)', line)
        assert node or edge, f"not a node or an edge by id: {line!r}"
        if node:
            nodes.append(node.group(1))
        else:
            edges.append((edge.group(1), edge.group(2)))
    assert sorted(nodes) == sorted(NODES), nodes
    assert sorted(edges) == EDGES, edges
    assert "first reviewer" in block.lower() and "last reviewer" in block.lower()


def test_e_at_most_five_lines_of_text_follow_the_drawing():
    _, body = mermaid_block()
    after = body.split("```mermaid", 1)[1].split("\n```", 1)[1].splitlines()[1:]
    assert len([line for line in after if line.strip()]) <= 5


# f) ---------------------------------------------------------------------------------------------

def test_f_requirements_name_the_floor_once_with_its_proof():
    lines = [line for line in LINES if line.startswith("- Hermes Agent ")]
    assert len(lines) == 1, "exactly one line '- Hermes Agent X.Y.Z or newer'"
    assert lines[0] in section("Requirements").splitlines()
    floor = re.match(r"- Hermes Agent (\d+\.\d+\.\d+) or newer", lines[0])
    assert floor, lines[0]
    entry = YAML(typ="safe").load(read(DOCS / "catalog-entry.yaml"))
    assert MANIFEST["requires_hermes"] == entry["requires_hermes"] == f">={floor.group(1)}"
    assert "(docs/hermes-floor.md)" in lines[0]


def test_f_requirements_name_the_hook_timeout_and_the_subscriptions():
    body = section("Requirements")
    for words in ("plugins.hook_callback_timeout", "30 seconds", "Claude Max", "ChatGPT"):
        assert words in body, words


# g) ---------------------------------------------------------------------------------------------

def bash_lines(text):
    return [line.strip() for block in re.findall(r"```bash\n(.*?)```", text, re.S)
            for line in block.splitlines() if line.strip()]


def test_g_quick_start_has_at_most_six_numbered_steps():
    steps = re.findall(r"^(\d+)\. ", section("Quick start"), re.M)
    assert 1 <= len(steps) <= 6, steps
    assert steps == [str(n) for n in range(1, len(steps) + 1)]


def test_g_quick_start_covers_the_six_steps():
    body = section("Quick start")
    for words in ("git clone", "hermes profile create", "model.provider", "model.default", "plugins install",
                  "skills.auto_load", "review_chain", "kanban.dispatch_profiles", "hermes gateway",
                  "conveyor doctor", "model access", "hermes kanban create", "step 10", "docs/install.md"):
        assert words in body, words
    assert re.search(r"sign-in|sign in|login", body), "say that doctor does not check the sign-in"


def test_g_the_brief_the_login_chat_and_the_merge_stay_in_the_install_doc():
    body = section("Quick start")
    for words in ("<<", "chat -Q", "merge_enabled", "merge_repos"):
        assert words not in body, words


def test_g_each_quick_start_command_is_a_line_of_the_install_steps_in_order():
    wanted = bash_lines(section("Quick start"))
    assert wanted, "the quick start shows its commands in bash blocks"
    steps = iter(bash_lines(section("Steps", read(DOCS / "install.md"))))
    missing = [line for line in wanted if not any(line == other for other in steps)]
    assert missing == [], f"not in docs/install.md '## Steps', or out of order: {missing}"


def test_g_quick_start_ends_with_a_link_to_the_install_doc():
    last = [line for line in section("Quick start").splitlines() if line.strip()][-1]
    assert "](docs/install.md" in last, last


# h) ---------------------------------------------------------------------------------------------

def test_h_status_and_limits_names_version_floor_merge_and_machine():
    body = section("Status and limits")
    floor = MANIFEST["requires_hermes"].lstrip(">=")
    for words in (str(MANIFEST["version"]), floor, "0.23.6", "`merge_enabled`", "approved_head_sha",
                  "plugin-data/conveyor", "`gh`", "hook", "card", "](docs/reference.md", "](docs/limits.md"):
        assert words in body, words


def test_h_0_23_6_is_only_history():
    lines = [line for line in LINES if "0.23.6" in line]
    assert lines and all(line in section("Status and limits").splitlines() for line in lines)
    clauses = [clause for line in lines for clause in re.split(r"[.;:]\s|\.$", line) if "0.23.6" in clause]
    assert all("or newer" not in clause for clause in clauses), clauses


# i) ---------------------------------------------------------------------------------------------

def test_i_documentation_lists_each_doc_once():
    items = [line for line in section("Documentation").splitlines() if line.startswith("- ")]
    linked = [re.findall(r"\]\(docs/([\w.-]+\.md)[#)]", item) for item in items]
    assert all(len(found) == 1 for found in linked), items
    assert sorted(found[0] for found in linked) == sorted(path.name for path in DOCS.glob("*.md"))


# j) ---------------------------------------------------------------------------------------------

def test_j_the_license_is_mit():
    assert "MIT" in section("Credits and license")


def slug(heading):
    text = re.sub(r"[^\w\- ]", "", heading.strip().lower())
    return text.replace(" ", "-")


def anchors(path):
    fenced, out = False, set()
    for line in read(path).splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        match = None if fenced else re.match(r"^#{1,6} (.+)$", line)
        if match:
            out.add(slug(match.group(1)))
    return out


def test_j_every_relative_link_of_the_readme_and_the_docs_resolves():
    broken = []
    for doc in [ROOT / "README.md", *sorted(DOCS.glob("*.md"))]:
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


def test_the_docs_no_longer_cite_readme_sections():
    for name in ("upstream.md", "review-chain.md"):
        assert "README" not in read(DOCS / name), name


def test_fresh_install_follows_the_install_doc():
    script = read(ROOT / "acceptance" / "fresh_install.sh")
    assert "README" not in script and "docs/install.md" in script


# facts ------------------------------------------------------------------------------------------

OLD_README_TOKENS = """\
acceptance/fresh_install.sh
hermes --version
hermes model
-p <profile>
"${HERMES_HOME:-$HOME/.hermes}"
HERMES_HOME
~/.hermes
profiles/<name>
hermes
<hermes root>
hermes pm repair
cd
--clone
.env
SOUL.md
hermes conveyor doctor
ok
hermes -p <profile> model
hermes auth --help
hermes -p <profile> auth status <provider>
hermes plugins install
file://
--force
hermes -p <profile> plugins install https://github.com/janrkrejci2009/conveyor --enable
kanban.dispatch_profiles
hermes gateway install
hermes gateway start
hermes gateway stop
Hermes Gateway Starting...
No messaging platforms enabled
hermes gateway status
Gateway is running
kanban.dispatch_in_gateway
kanban.dispatch_interval_seconds
conveyor
-p
TESTS
--workspace "dir:/absolute/path/to/worktree"
--branch
hermes kanban list
hermes kanban show <task_id>
changes_requested
conveyor: approved by
merge_enabled
gh
gitleaks
PATH
merge_required_checks
merge_ci_wait_minutes
60
main
ci-not-enforced
merge_unprotected_repos
hermes config set plugins.entries.conveyor.settings.merge_unprotected_repos '["acme/shop"]'
skills.auto_load
kanban_request_review
kanban_complete
kanban_request_changes
skills
implement
GOAL
SCOPE
OUT OF SCOPE
ACCEPTANCE
FAKES
None
VERIFY
AGENTS.md
CONTEXT
REVIEWER
review_chain
FORBIDDEN
hermes kanban
/path/to/repo
HEAD
default_workdir
not_verified
hermes kanban set-model <card> <model> --provider <provider>
pstack:tdd
mattpocock/skills
tdd
--skill
kanban_skills_unavailable
metadata
branch
base
head_sha
verify
acceptance
criterion
command
exit_code
output
review_outcome
approved_head_sha
hermes conveyor doctor [profile ...] [--json]
true
no-config
config.yaml
plugin-not-enabled
plugins.enabled
plugin-disabled
plugins.disabled
plugin-not-installed
plugins/conveyor
plugin.yaml
__init__.py
no-role
two-roles
skill-not-loaded
skill-missing
skill-disabled
skills.disabled
not-a-list
self-review
reviewer-not-found
reviewer-without-role
review
reviewer-broken
duplicate-reviewer
same-model-review
no-review-chain
plugins.entries.conveyor.settings.review_chain
metadata.pr
task_id
HERMES_KANBAN_TASK
review_outcome: "approved"
merge_repos
conveyor_chain
chain-incomplete
acme/shop
test
validate
ci-not-configured
ci-failed
ci-timeout
ci-query-failed
wrong-base
pr-closed
ci_policy
done/
PLAN SERIES
PLAN ROUND
AUTHOR RESPONSE
BRIEFS:
<hermes root>/plugin-data/conveyor/plan-reviews/
-p implementer
reviewer
author_family
anthropic
openai
google
PLAN REVIEW
plan-review
BRIEFS
conveyor: could not read the card (<reason>)
conveyor: could not read the card (deadline)
git
<hermes root>/plugin-data/conveyor/
chains/
escalations/
merge-queue/
plan-reviews/
plugin_data_dir
kanban_task_claimed
kanban_task_blocked
on_kanban_task_updated
on_kanban_worker_spawned
plugins
hermes kanban show
hermes kanban comment
gh pr view
gh api
repos/<owner>/<repo>/branches/main
rules/branches/main
commits/<sha>/check-runs
commits/<sha>/status
gh pr diff
gh pr merge
gh api -X DELETE
fetch
git fetch
pre_tool_call
body
hermes conveyor merge dry-run [--json]
hermes conveyor merge status [--json]
hermes conveyor
plugins.hook_callback_timeout
approvals.deny
git push
master
request-review
complete
kanban.db
plugin-data
""".splitlines()


def test_facts_every_code_token_of_the_old_readme_is_still_documented():
    assert len(OLD_README_TOKENS) == 195
    text = "\n".join(read(path) for path in [ROOT / "README.md", *sorted(DOCS.glob("*.md"))])
    missing = [token for token in OLD_README_TOKENS if f"`{token}`" not in text]
    assert missing == [], f"tokens gone from README.md and docs/*.md: {missing}"
