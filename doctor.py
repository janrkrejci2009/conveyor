"""`hermes conveyor doctor`: check that role profiles carry the conveyor skills.

A worker whose role skill fails to load still starts, with no contract in its
context. Hermes logs a warning and continues.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from . import modes

PLUGIN = "conveyor"
CONTRACT_SKILL = "worker-contract"
DEFAULT_PROFILE = "default"


class Role(Enum):
    IMPLEMENT = "implement"
    REVIEW = "review"


class Level(Enum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True)
class Finding:
    level: Level
    code: str
    message: str


@dataclass(frozen=True)
class ProfileFacts:
    name: str
    config_found: bool
    plugins_enabled: frozenset[str] = frozenset()
    plugins_disabled: frozenset[str] = frozenset()
    plugin_loadable: bool = False
    installed_skills: frozenset[str] = frozenset()
    auto_load: tuple[str, ...] = ()
    skills_disabled: frozenset[str] = frozenset()
    review_chain: tuple[str, ...] = ()
    not_lists: tuple[str, ...] = ()
    model: str = ""
    provider: str = ""
    merge_enabled: bool = False
    plan_review_set: bool = False
    plan_review: Any = None
    v31: Any = None
    families: Any = None
    judge_families: Any = None
    lineage: Any = None
    fallback_providers: Any = None
    auxiliary: Any = None


def qualified(skill: str) -> str:
    return f"{PLUGIN}:{skill}"


def same_profile(left: str, right: str) -> bool:
    return left.strip().lower() == right.strip().lower()


def roles_of(facts: ProfileFacts) -> list[Role]:
    return [role for role in Role if qualified(role.value) in facts.auto_load]


def check_profile(facts: ProfileFacts, reviewers: Sequence[Optional[ProfileFacts]] = ()) -> list[Finding]:
    """Findings for one profile. `reviewers` holds the facts of each review_chain entry, in order.

    An entry that is None is a profile whose config.yaml could not be read; it gets no review_chain finding."""
    if not facts.config_found:
        return [Finding(Level.ERROR, "no-config", "The profile has no config.yaml.")]

    findings: list[Finding] = []

    def error(code: str, message: str) -> None:
        findings.append(Finding(Level.ERROR, code, message))

    for key in facts.not_lists:
        error("not-a-list", f"{key} is not a YAML list, so Hermes ignores it. Write one entry per line, each starting with `- `.")

    if PLUGIN in facts.plugins_disabled:
        error("plugin-disabled", f"`{PLUGIN}` is in plugins.disabled. Remove it from that list.")
    elif PLUGIN not in facts.plugins_enabled:
        error("plugin-not-enabled", f"`{PLUGIN}` is not in plugins.enabled. Run `hermes -p {facts.name} plugins enable {PLUGIN}`.")
    if not facts.plugin_loadable:
        error("plugin-not-installed", f"The profile has no plugins/{PLUGIN} directory with a plugin.yaml and an __init__.py. Install or link the plugin into this profile.")

    for code, message in modes.validar(facts.v31):
        error(code, message)

    roles = roles_of(facts)
    if not roles and facts.merge_enabled:
        return findings
    if not roles:
        error("no-role", f"skills.auto_load names no role skill. Add `{qualified(Role.IMPLEMENT.value)}` or `{qualified(Role.REVIEW.value)}`.")
    if len(roles) > 1:
        error("two-roles", "skills.auto_load names both role skills. A profile holds one role, because review on the same card needs a reviewer profile that differs from the implementer.")

    for skill in [CONTRACT_SKILL, *(role.value for role in roles)]:
        name = qualified(skill)
        if name not in facts.auto_load:
            error("skill-not-loaded", f"skills.auto_load does not list `{name}`.")
        if facts.plugin_loadable and skill not in facts.installed_skills:
            error("skill-missing", f"The installed plugin has no `{skill}` skill. Update the plugin in this profile.")
        if name in facts.skills_disabled or skill in facts.skills_disabled:
            error("skill-disabled", f"`{name}` is in skills.disabled. Remove it from that list.")

    if roles == [Role.IMPLEMENT]:
        findings += _check_review_chain(facts, reviewers)
        findings += _check_same_model(facts, reviewers)
    return findings


def _check_same_model(facts: ProfileFacts, reviewers: Sequence[Optional[ProfileFacts]]) -> list[Finding]:
    if not facts.model:
        return []
    findings = []
    for entry, reviewer in zip(facts.review_chain, reviewers):
        if reviewer is not None and reviewer.config_found and not same_profile(entry, facts.name) \
                and (reviewer.model, reviewer.provider) == (facts.model, facts.provider):
            findings.append(Finding(Level.WARNING, "same-model-review",
                                    f"review_chain lists `{entry}`, which runs on the same model as this profile "
                                    f"(`{facts.model}`). Give `{entry}` a different `model.default`."))
    return findings


def _check_review_chain(facts: ProfileFacts, reviewers: Sequence[Optional[ProfileFacts]]) -> list[Finding]:
    setting = f"plugins.entries.{PLUGIN}.settings.review_chain"
    if not facts.review_chain:
        return [Finding(Level.WARNING, "no-review-chain",
                        f"{setting} is empty. A card with no REVIEWER field goes to review under this same profile.")]
    findings: list[Finding] = []
    for index, entry in enumerate(facts.review_chain):
        if any(same_profile(entry, earlier) for earlier in facts.review_chain[:index]):
            findings.append(Finding(Level.ERROR, "duplicate-reviewer",
                                    f"review_chain lists `{entry}` more than once. List each reviewer once."))
            continue
        if same_profile(entry, facts.name):
            findings.append(Finding(Level.ERROR, "self-review",
                                    f"review_chain lists this profile, `{entry}`. Name a different profile, or the implementer reviews its own card."))
            continue
        if index < len(reviewers) and reviewers[index] is None:
            continue
        reviewer = reviewers[index] if index < len(reviewers) else None
        if reviewer is None or not reviewer.config_found:
            findings.append(Finding(Level.ERROR, "reviewer-not-found",
                                    f"review_chain lists `{entry}`, and no profile with that name has a config.yaml."))
        elif roles_of(reviewer) != [Role.REVIEW]:
            findings.append(Finding(Level.ERROR, "reviewer-without-role",
                                    f"review_chain lists `{entry}`, and that profile does not load `{qualified(Role.REVIEW.value)}` as its one role."))
        else:
            broken = [finding.code for finding in check_profile(reviewer) if finding.level is Level.ERROR]
            if broken:
                findings.append(Finding(Level.ERROR, "reviewer-broken",
                                        f"review_chain lists `{entry}`, and that profile has errors: {', '.join(broken)}. "
                                        f"Run `hermes {PLUGIN} doctor {entry}`."))
    return findings


def hermes_root(env: Optional[Mapping[str, str]] = None) -> Path:
    source: Mapping[str, str] = os.environ if env is None else env
    home = Path(source.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()
    return home.parent.parent if home.parent.name == "profiles" else home


def profile_dir(root: Path, name: str) -> Path:
    return root if same_profile(name, DEFAULT_PROFILE) else root / "profiles" / name


def _section(config: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(config, dict):
            return None
        config = config.get(key)
    return config


def read_profile(root: Path, name: str) -> ProfileFacts:
    from ruamel.yaml import YAML

    directory = profile_dir(root, name)
    config_path = directory / "config.yaml"
    if not config_path.is_file():
        return ProfileFacts(name=name, config_found=False)
    config = YAML(typ="safe").load(config_path.read_text(encoding="utf-8")) or {}

    not_lists: list[str] = []

    def strings(*keys: str) -> list[str]:
        value = _section(config, *keys)
        if value is None:
            return []
        if not isinstance(value, list):
            not_lists.append(".".join(keys))
            return []
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]

    plugin_dir = directory / "plugins" / PLUGIN
    skills_dir = plugin_dir / "skills"
    installed = frozenset(
        child.name for child in skills_dir.iterdir() if (child / "SKILL.md").is_file()
    ) if skills_dir.is_dir() else frozenset()
    chain = strings("plugins", "entries", PLUGIN, "settings", "review_chain")
    model = _section(config, "model")
    if isinstance(model, str):
        model = {"default": model}

    def text(value: Any) -> str:
        return value.strip() if isinstance(value, str) else ""

    settings = _section(config, "plugins", "entries", PLUGIN, "settings")
    plan_review_set = isinstance(settings, dict) and "plan_review" in settings

    return ProfileFacts(
        name=name,
        config_found=True,
        plugins_enabled=frozenset(strings("plugins", "enabled")),
        plugins_disabled=frozenset(strings("plugins", "disabled")),
        plugin_loadable=(plugin_dir / "plugin.yaml").is_file() and (plugin_dir / "__init__.py").is_file(),
        installed_skills=installed,
        auto_load=tuple(strings("skills", "auto_load")),
        skills_disabled=frozenset(strings("skills", "disabled")),
        review_chain=tuple(chain),
        not_lists=tuple(not_lists),
        model=text(_section(model, "default")),
        provider=text(_section(model, "provider")),
        merge_enabled=_section(config, "plugins", "entries", PLUGIN, "settings", "merge_enabled") is True,
        plan_review_set=plan_review_set,
        plan_review=settings["plan_review"] if plan_review_set else None,
        v31=settings["v31"] if isinstance(settings, dict) and "v31" in settings else None,
        families=settings["families"] if isinstance(settings, dict) and "families" in settings else None,
        judge_families=settings["judge_families"] if isinstance(settings, dict) and "judge_families" in settings else None,
        lineage=settings["lineage"] if isinstance(settings, dict) and "lineage" in settings else None,
        fallback_providers=_section(config, "fallback_providers"),
        auxiliary=_section(config, "auxiliary"),
    )


def role_profiles(root: Path) -> list[str]:
    """Profiles that load a conveyor skill or merge, plus each profile in the review_chain of one of them.

    A reviewer that lost its skills.auto_load loads no conveyor skill, so the implementer that
    names it is the only way to find it.
    """
    names = [DEFAULT_PROFILE]
    profiles = root / "profiles"
    if profiles.is_dir():
        names += sorted(child.name for child in profiles.iterdir() if child.is_dir())
    prefix = f"{PLUGIN}:"
    found: list[str] = []
    for name in names:
        facts = read_profile(root, name)
        if facts.merge_enabled or any(skill.startswith(prefix) for skill in facts.auto_load):
            found.append(name)
            found.extend(facts.review_chain)
    unique: list[str] = []
    for name in found:
        if not any(same_profile(name, seen) for seen in unique):
            unique.append(name)
    return unique


@dataclass(frozen=True)
class Report:
    profile: str
    roles: tuple[str, ...]
    findings: tuple[Finding, ...]

    @property
    def ok(self) -> bool:
        return not any(finding.level is Level.ERROR for finding in self.findings)


# --- The family rule for the implementer's lineage ---------------------------------------------------

SAFE_PROFILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
UNSET_PROVIDERS = frozenset({"", "auto", "main"})


def _lineage_parts(facts: ProfileFacts) -> tuple[list[str], str]:
    """(profiles, plan reviewer name) of the `lineage` setting. Anything not well formed counts as absent."""
    lineage = facts.lineage if isinstance(facts.lineage, dict) else {}
    listed = lineage.get("profiles")
    profiles = [item.strip() for item in listed if isinstance(item, str) and item.strip()] if isinstance(listed, list) else []
    reviewer = lineage.get("plan_reviewer")
    if not (isinstance(reviewer, str) and reviewer.strip()) and isinstance(facts.plan_review, dict):
        reviewer = facts.plan_review.get("reviewer")
    return profiles, reviewer.strip() if isinstance(reviewer, str) else ""


def lineage_names(facts: ProfileFacts) -> list[str]:
    """Every profile the lineage check reads for this implementer: the listed ones and the plan reviewer."""
    if facts.lineage is None:
        return []
    profiles, reviewer = _lineage_parts(facts)
    return profiles + ([reviewer] if reviewer else [])


def _label(name: str) -> str:
    return name if SAFE_PROFILE.fullmatch(name) else "(invalid profile name)"


def _attempts(facts: ProfileFacts) -> tuple[list[tuple[Any, Any]], list[tuple[Any, Any]], bool]:
    """((provider, model) of model.default, those of fallback and auxiliary, a malformed entry was found)."""
    main = [(facts.provider, facts.model)]
    extra: list[tuple[Any, Any]] = []
    malformed = False
    fallbacks = facts.fallback_providers
    if fallbacks is not None and not isinstance(fallbacks, list):
        malformed = True
    for entry in fallbacks if isinstance(fallbacks, list) else []:
        if isinstance(entry, dict):
            extra.append((entry.get("provider"), entry.get("model")))
        else:
            malformed = True
    tasks = facts.auxiliary
    if tasks is not None and not isinstance(tasks, dict):
        malformed = True
    for entry in tasks.values() if isinstance(tasks, dict) else []:
        if entry is None:
            continue
        if not isinstance(entry, dict):
            malformed = True
            continue
        provider, model = entry.get("provider"), entry.get("model")
        unset_provider = provider is None or (isinstance(provider, str) and provider.strip().lower() in UNSET_PROVIDERS)
        unset_model = model is None or (isinstance(model, str) and not model.strip())
        if not (unset_provider and unset_model):
            extra.append((provider, model))
    return main, extra, malformed


def settings_finding(facts: ProfileFacts) -> Optional[Finding]:
    """The finding for an invalid `families` or `judge_families`, or None. It needs no other profile, so `run` asks it first."""
    from .plan_review import DEFAULT_FAMILIES, Refused, family

    if facts.lineage is None:
        return None
    try:
        family("", "", facts.families)
    except Refused:
        return Finding(Level.ERROR, "families-invalida",
                       "The families setting is not a mapping of family names to providers and model_prefixes lists, "
                       "so no family can be told. Fix `plugins.entries.conveyor.settings.families`.")
    names = set(facts.families if isinstance(facts.families, dict) else DEFAULT_FAMILIES)
    judges = facts.judge_families
    if judges is not None and not (isinstance(judges, list) and all(isinstance(item, str) and item in names for item in judges)):
        return Finding(Level.ERROR, "judge-families-invalida",
                       "The judge_families setting is not a list of names that are keys of the families setting. "
                       "Fix `plugins.entries.conveyor.settings.judge_families`.")
    return None


def check_lineage(facts: ProfileFacts, members: Mapping[str, ProfileFacts]) -> list[Finding]:
    """Findings for the family rule of an implementer profile. `members` maps each name of `lineage_names`.

    Without `lineage` there is nothing to check. An invalid families or judge_families setting is the only finding.
    A profile whose family is unknown gets only `familia-desconhecida`; the other profiles are still checked.
    Messages hold profile names and codes, never a setting value.
    """
    from .plan_review import family

    if facts.lineage is None:
        return []
    invalid = settings_finding(facts)
    if invalid is not None:
        return [invalid]
    found: list[Finding] = []
    seen: set[tuple[str, str]] = set()
    unknown: set[str] = set()

    def error(code: str, who: str, message: str) -> None:
        if (code, who.lower()) not in seen:
            seen.add((code, who.lower()))
            found.append(Finding(Level.ERROR, code, message))

    def read(name: str) -> Optional[ProfileFacts]:
        member = members.get(name)
        if member is None or not member.config_found:
            error("linhagem-sem-config", name,
                  f"The lineage names profile `{_label(name)}`, and no profile with that name has a config.yaml.")
            return None
        return member

    own = family(facts.provider, facts.model, facts.families)
    if not own:
        error("familia-desconhecida", facts.name,
              f"The model of this profile, `{_label(facts.name)}`, belongs to no family of the families setting, "
              "so the lineage family is unknown.")
        unknown.add(facts.name.lower())

    profiles, reviewer = _lineage_parts(facts)
    for name in profiles:
        member = read(name)
        if member is None:
            continue
        main, extra, malformed = _attempts(member)
        kinds = [family(provider, model, facts.families) for provider, model in main + extra]
        if malformed or not all(kinds):
            error("familia-desconhecida", name,
                  f"The model, fallback_providers or auxiliary of profile `{_label(name)}` has an entry that belongs to no family of the families setting.")
            unknown.add(name.lower())
            continue
        if own and kinds[0] != own:
            error("linhagem-familias-diferentes", name,
                  f"The model of lineage profile `{_label(name)}` is in another family than the implementer's. The lineage runs in one family.")
        if any(kind != kinds[0] for kind in kinds[1:]):
            error("fallback-fora-da-familia", name,
                  f"fallback_providers or auxiliary of lineage profile `{_label(name)}` has an entry outside the family of that profile's own model. Remove it, or leave the list empty.")

    if not reviewer:
        found.append(Finding(Level.WARNING, "plan-reviewer-nao-definido",
                             "No plan reviewer is set. Set `lineage.plan_reviewer`, or the reviewer of `plan_review`."))
        return found
    member = read(reviewer)
    if member is None or reviewer.lower() in unknown:
        return found
    kind = family(member.provider, member.model, facts.families)
    if not kind:
        error("familia-desconhecida", reviewer,
              f"The model of plan reviewer `{_label(reviewer)}` belongs to no family of the families setting.")
        return found
    if kind not in (facts.judge_families or []):
        error("plan-reviewer-fora-de-judge", reviewer,
              f"Plan reviewer `{_label(reviewer)}` is in a family that judge_families does not list.")
    if own and kind == own:
        error("plan-reviewer-na-linhagem", reviewer,
              f"Plan reviewer `{_label(reviewer)}` is in the lineage family. It would judge its own family.")
    return found


def _read_reviewers(root: Path, facts: ProfileFacts, tolerate: bool) -> list[Optional[ProfileFacts]]:
    """Facts of each review_chain entry. With `tolerate`, an unreadable config gives None instead of raising."""
    found: list[Optional[ProfileFacts]] = []
    for entry in facts.review_chain:
        try:
            found.append(read_profile(root, entry))
        except Exception:
            if not tolerate:
                raise
            found.append(None)
    return found


def run(root: Path, names: list[str]) -> list[Report]:
    reports = []
    for name in names or role_profiles(root):
        facts = read_profile(root, name)
        implementer = facts.config_found and roles_of(facts) == [Role.IMPLEMENT]
        # An invalid families or judge_families setting needs no other profile, so it is found before any is read:
        # a reviewer or lineage profile that cannot be read must not hide it.
        invalid = settings_finding(facts) if implementer else None
        reviewers = _read_reviewers(root, facts, tolerate=invalid is not None)
        findings = check_profile(facts, reviewers)
        if implementer:
            if invalid is not None:
                findings.append(invalid)
            else:
                members = {entry: read_profile(root, entry) if SAFE_PROFILE.fullmatch(entry) else ProfileFacts(name=entry, config_found=False)
                           for entry in lineage_names(facts)}
                findings += check_lineage(facts, members)
        reports.append(Report(name, tuple(role.value for role in roles_of(facts)), tuple(findings)))
    return reports


def render_text(reports: list[Report]) -> str:
    if not reports:
        return (f"No profile lists a {PLUGIN} skill in skills.auto_load.\n"
                "Add the role skills to a profile, or name the profiles to check.")
    lines = []
    for report in reports:
        role = ", ".join(report.roles) or "no role"
        lines.append(f"{'OK  ' if report.ok else 'FAIL'} {report.profile} ({role})")
        lines += [f"     {finding.level.value}: {finding.message} [{finding.code}]" for finding in report.findings]
    return "\n".join(lines)


def render_json(reports: list[Report]) -> str:
    return json.dumps([
        {
            "profile": report.profile,
            "roles": list(report.roles),
            "ok": report.ok,
            "findings": [
                {"level": finding.level.value, "code": finding.code, "message": finding.message}
                for finding in report.findings
            ],
        }
        for report in reports
    ], indent=2)


def setup_parser(subparsers) -> None:
    doctor = subparsers.add_parser("doctor", help="Check that role profiles carry the conveyor skills")
    doctor.add_argument("profiles", nargs="*", help="Profiles to check. With none named, checks each profile that auto-loads a conveyor skill and each review_chain entry they name.")
    doctor.add_argument("--json", action="store_true", help="Print machine-readable JSON")


def handle(args) -> int:
    if getattr(args, "conveyor_command", None) != "doctor":
        print("Usage: hermes conveyor doctor [profile ...] [--json]")
        return 2
    reports = run(hermes_root(), list(args.profiles))
    print(render_json(reports) if args.json else render_text(reports))
    return 0 if reports and all(report.ok for report in reports) else 1
