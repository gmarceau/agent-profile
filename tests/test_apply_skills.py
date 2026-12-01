"""Skill installation in apply_profile, through real `gh skill install`
(conftest.real_gh) in a sandbox git repo."""

import re
from collections.abc import Callable

import pytest
from conftest import FIXTURE_REPO, project_files
from plumbum import LocalPath

from agent_profile.apply import apply_profile
from agent_profile.errors import SyncError
from agent_profile.scope import Scope
from agent_profile.state import STATE_FILE, ProfileState, load_state

PROFILE = f"# skills\n{FIXTURE_REPO}@alpha\n\n{FIXTURE_REPO}@beta\n{FIXTURE_REPO}@gamma\n"
ROOTS = (".agents/skills", ".claude/skills")


def _copies(*skills: str) -> tuple[str, ...]:
    return tuple(f"{root}/{s}" for s in skills for root in ROOTS)


def _gh_installs(out: str) -> list[tuple[str, str]]:
    """(skill, root) for each `Installed <skill> (from ...) in <root>` line gh printed."""
    return re.findall(r"(?m)^Installed (\S+) \(from .*\) in (\S+)$", out)


@pytest.fixture
def home(tmp: LocalPath) -> LocalPath:
    home = tmp / "home"
    (home / "profiles").mkdir()
    (home / "profiles" / "demo.profile").write(PROFILE)
    (home / "rules" / "demo").mkdir()
    (home / "rules" / "demo" / "scope.md").write("rule\n")
    return home


@pytest.fixture
def engine(real_gh: Callable[[str, str, Scope, str | None], str]) -> Callable[[str, str, Scope, str | None], str]:
    return real_gh


def test_installs_each_entry_in_order_for_each_agent(
    home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str], capfd: pytest.CaptureFixture[str]
) -> None:
    apply_profile(Scope.project(project), home, "demo", engine)
    assert _gh_installs(capfd.readouterr().out) == [
        (s, root) for s in ("alpha", "beta", "gamma") for root in ROOTS
    ]


def test_state_records_installed_skills_and_dirs(
    home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str]
) -> None:
    activation = apply_profile(Scope.project(project), home, "demo", engine)
    assert activation is not None
    state = activation.state
    copies = _copies("alpha", "beta", "gamma")
    assert state == load_state(Scope.project(project)) == ProfileState(
        profile="demo", installed=(*copies, ".eca/rules/scope.md")
    )
    assert project_files(project) == sorted(
        [*(f"{c}/SKILL.md" for c in copies), ".eca/rules/scope.md", STATE_FILE]
    )


def test_bad_skill_stops_names_source_and_records_what_installed(
    home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str], capfd: pytest.CaptureFixture[str]
) -> None:
    (home / "profiles" / "demo.profile").write(PROFILE.replace("@beta", "@nope"))
    with pytest.raises(SyncError) as excinfo:
        apply_profile(Scope.project(project), home, "demo", engine)
    assert re.fullmatch(
        rf"installing '{FIXTURE_REPO}@nope' \(line 4\) failed: {FIXTURE_REPO}@nope: "
        r"gh skill install \S+ nope --from-local --agent universal failed with exit code 1\n"
        r"run `agent-profile off` to remove what was installed",
        str(excinfo.value),
    )
    captured = capfd.readouterr()
    assert re.search(r'skill "nope" not found in local directory', captured.out + captured.err)
    # gamma never attempted, rules never copied
    assert _gh_installs(captured.out) == [("alpha", root) for root in ROOTS]
    # gamma never attempted, rules never copied
    assert load_state(Scope.project(project)) == ProfileState(profile="demo", installed=_copies("alpha"))
    assert project_files(project) == sorted(
        [*(f"{c}/SKILL.md" for c in _copies("alpha")), STATE_FILE]
    )


def test_bad_first_entry_still_writes_state(
    home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str]
) -> None:
    (home / "profiles" / "demo.profile").write(PROFILE.replace("@alpha", "@nope"))
    with pytest.raises(SyncError):
        apply_profile(Scope.project(project), home, "demo", engine)
    assert load_state(Scope.project(project)) == ProfileState(profile="demo", installed=())
    assert project_files(project) == [STATE_FILE]


# --- conflicts abort before gh ever runs --------------------------------------


def test_rule_conflict_aborts_before_any_install(
    home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str], capfd: pytest.CaptureFixture[str]
) -> None:
    (project / ".eca" / "rules").mkdir()
    (project / ".eca" / "rules" / "scope.md").write("mine\n")
    with pytest.raises(SyncError):
        apply_profile(Scope.project(project), home, "demo", engine)
    assert _gh_installs(capfd.readouterr().out) == []
    assert project_files(project) == [".eca/rules/scope.md"]


@pytest.mark.parametrize(
    "roots",
    [(".agents/skills",), (".claude/skills",), (".agents/skills", ".claude/skills")],
    ids=["agents-only", "claude-only", "both"],
)
def test_skill_collision_aborts_before_any_install(
    home: LocalPath,
    project: LocalPath,
    engine: Callable[[str, str, Scope, str | None], str],
    roots: tuple[str, ...],
    capfd: pytest.CaptureFixture[str],
) -> None:
    # gh may merge into or overwrite an existing skill dir.
    for root in roots:
        (project / root / "beta").mkdir()
        (project / root / "beta" / "SKILL.md").write("mine\n")
    with pytest.raises(SyncError) as excinfo:
        apply_profile(Scope.project(project), home, "demo", engine)
    for root in roots:
        assert re.search(rf"(?m)^  {re.escape(root)}/beta$", str(excinfo.value))
        assert (project / root / "beta" / "SKILL.md").read() == "mine\n"
    assert _gh_installs(capfd.readouterr().out) == []
    assert project_files(project) == sorted(f"{root}/beta/SKILL.md" for root in roots)


def test_skill_and_rule_conflicts_are_listed_together(
    home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str], capfd: pytest.CaptureFixture[str]
) -> None:
    (project / ".claude" / "skills" / "alpha").mkdir()
    (project / ".agents" / "skills" / "gamma").mkdir()
    (project / ".eca" / "rules").mkdir()
    (project / ".eca" / "rules" / "scope.md").write("mine\n")
    with pytest.raises(SyncError) as excinfo:
        apply_profile(Scope.project(project), home, "demo", engine)
    for path in (".claude/skills/alpha", ".agents/skills/gamma", ".eca/rules/scope.md"):
        assert re.search(rf"(?m)^  {re.escape(path)}$", str(excinfo.value))
    assert _gh_installs(capfd.readouterr().out) == []
    assert load_state(Scope.project(project)) is None
