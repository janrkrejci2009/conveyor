"""`hermes conveyor doctor`: check that role profiles carry the conveyor skills.

A worker whose role skill fails to load still starts, with no contract in its
context. Hermes logs a warning and continues. Doctor reads each profile's
config.yaml and plugin directory and reports that case before a card runs.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, Optional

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
    installed_skills: frozenset[str] = frozenset()
    auto_load: tuple[str, ...] = ()
    skills_disabled: frozenset[str] = frozenset()
    default_reviewer: str = ""


def qualified(skill: str) -> str:
    return f"{PLUGIN}:{skill}"


def roles_of(facts: ProfileFacts) -> list[Role]:
    return [role for role in Role if qualified(role.value) in facts.auto_load]


def check_profile(facts: ProfileFacts) -> list[Finding]:
    if not facts.config_found:
        return [Finding(Level.ERROR, "no-config", "The profile has no config.yaml.")]

    findings: list[Finding] = []

    def error(code: str, message: str) -> None:
        findings.append(Finding(Level.ERROR, code, message))

    if PLUGIN in facts.plugins_disabled:
        error("plugin-disabled", f"`{PLUGIN}` is in plugins.disabled. Remove it from that list.")
    elif PLUGIN not in facts.plugins_enabled:
        error("plugin-not-enabled", f"`{PLUGIN}` is not in plugins.enabled. Run `hermes -p {facts.name} plugins enable {PLUGIN}`.")
    if not facts.installed_skills:
        error("plugin-not-installed", f"The profile has no plugins/{PLUGIN}/skills directory. Install or link the plugin into this profile.")

    roles = roles_of(facts)
    if not roles:
        error("no-role", f"skills.auto_load names no role skill. Add `{qualified(Role.IMPLEMENT.value)}` or `{qualified(Role.REVIEW.value)}`.")
    if len(roles) > 1:
        error("two-roles", "skills.auto_load names both role skills. A profile holds one role, because review on the same card needs a reviewer profile that differs from the implementer.")

    required = [CONTRACT_SKILL, *(role.value for role in roles)]
    for skill in required:
        name = qualified(skill)
        if name not in facts.auto_load:
            error("skill-not-loaded", f"skills.auto_load does not list `{name}`.")
        if facts.installed_skills and skill not in facts.installed_skills:
            error("skill-missing", f"The installed plugin has no `{skill}` skill. Update the plugin in this profile.")
        if name in facts.skills_disabled or skill in facts.skills_disabled:
            error("skill-disabled", f"`{name}` is in skills.disabled. Remove it from that list.")

    if roles == [Role.IMPLEMENT]:
        if facts.default_reviewer == facts.name:
            error("self-review", "default_reviewer is this profile. Name a different profile, or the implementer reviews its own card.")
        elif not facts.default_reviewer:
            findings.append(Finding(
                Level.WARNING, "no-default-reviewer",
                f"plugins.entries.{PLUGIN}.settings.default_reviewer is empty. A card with no REVIEWER field goes to review under this same profile.",
            ))
    return findings


def hermes_root(env: Optional[Mapping[str, str]] = None) -> Path:
    source: Mapping[str, str] = os.environ if env is None else env
    home = Path(source.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()
    return home.parent.parent if home.parent.name == "profiles" else home


def profile_dir(root: Path, name: str) -> Path:
    return root if name == DEFAULT_PROFILE else root / "profiles" / name


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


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
    skills_dir = directory / "plugins" / PLUGIN / "skills"
    installed = frozenset(
        child.name for child in skills_dir.iterdir() if (child / "SKILL.md").is_file()
    ) if skills_dir.is_dir() else frozenset()
    reviewer = _section(config, "plugins", "entries", PLUGIN, "settings", "default_reviewer")
    return ProfileFacts(
        name=name,
        config_found=True,
        plugins_enabled=frozenset(_strings(_section(config, "plugins", "enabled"))),
        plugins_disabled=frozenset(_strings(_section(config, "plugins", "disabled"))),
        installed_skills=installed,
        auto_load=tuple(_strings(_section(config, "skills", "auto_load"))),
        skills_disabled=frozenset(_strings(_section(config, "skills", "disabled"))),
        default_reviewer=reviewer.strip() if isinstance(reviewer, str) else "",
    )


def role_profiles(root: Path) -> list[str]:
    """Profiles whose skills.auto_load names any conveyor skill."""
    names = [DEFAULT_PROFILE]
    profiles = root / "profiles"
    if profiles.is_dir():
        names += sorted(child.name for child in profiles.iterdir() if child.is_dir())
    prefix = f"{PLUGIN}:"
    return [
        name for name in names
        if any(skill.startswith(prefix) for skill in read_profile(root, name).auto_load)
    ]


@dataclass(frozen=True)
class Report:
    profile: str
    roles: tuple[str, ...]
    findings: tuple[Finding, ...]

    @property
    def ok(self) -> bool:
        return not any(finding.level is Level.ERROR for finding in self.findings)


def run(root: Path, names: list[str]) -> list[Report]:
    reports = []
    for name in names or role_profiles(root):
        facts = read_profile(root, name)
        reports.append(Report(name, tuple(role.value for role in roles_of(facts)), tuple(check_profile(facts))))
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


def setup_parser(subparser) -> None:
    commands = subparser.add_subparsers(dest="conveyor_command")
    doctor = commands.add_parser("doctor", help="Check that role profiles carry the conveyor skills")
    doctor.add_argument("profiles", nargs="*", help="Profiles to check. Default: every profile that auto-loads a conveyor skill.")
    doctor.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    subparser.set_defaults(func=handle)


def handle(args) -> int:
    if getattr(args, "conveyor_command", None) != "doctor":
        print("Usage: hermes conveyor doctor [profile ...] [--json]")
        return 2
    reports = run(hermes_root(), list(args.profiles))
    print(render_json(reports) if args.json else render_text(reports))
    return 0 if reports and all(report.ok for report in reports) else 1
