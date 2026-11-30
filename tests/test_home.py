"""apply_profile / revert_profile in home scope, through real `gh skill
install --scope user` (conftest.real_gh) with a fake HOME = tmp/fakehome."""

import re
from collections.abc import Callable

import pytest
from conftest import FIXTURE_REPO, project_files
from plumbum import LocalPath

from agent_profile.apply import apply_profile, revert_profile
from agent_profile.errors import CLIError, SyncError
from agent_profile.scope import Scope
from agent_profile.state import STATE_FILE, load_state

STATE = ".config/agent-profile/state.json"
GH_OWN = ".local/state/gh/"
"""gh writes its own state (device-id) under HOME; not ours to track."""
COPIES = (".agents/skills/alpha", ".claude/skills/alpha")


def home_files(fake_home: LocalPath) -> list[str]:
    return [f for f in project_files(fake_home) if not f.startswith(GH_OWN)]


@pytest.fixture
def home(tmp: LocalPath) -> LocalPath:
    """agent-profile's own home: profiles/ and rules/."""
    home = tmp / "ap-home"
    (home / "profiles").mkdir()
    (home / "profiles" / "demo.profile").write(f"{FIXTURE_REPO}@alpha\n")
    (home / "rules" / "demo").mkdir()
    (home / "rules" / "demo" / "scope.md").write("rule\n")
    (home / "rules" / "demo" / "tests.md").write("rule\n")
    return home


@pytest.fixture
def fake_home(tmp: LocalPath) -> LocalPath:
    fake = tmp / "fakehome"
    fake.mkdir()
    return fake


@pytest.fixture
def scope(fake_home: LocalPath) -> Scope:
    return Scope.home({"HOME": str(fake_home)})


def test_installs_into_home_and_records_home_relative_state(
    home: LocalPath, fake_home: LocalPath, scope: Scope, real_gh: Callable[[str, str, Scope], str]
) -> None:
    activation = apply_profile(scope, home, "demo", real_gh)
    assert activation is not None
    assert activation.state == load_state(scope)
    assert activation.state.profile == "demo"
    assert activation.state.installed[: len(COPIES)] == COPIES


RULES = (".config/eca/rules/scope.md", ".config/eca/rules/tests.md")


def test_rules_go_into_the_eca_global_rules_dir(
    home: LocalPath, fake_home: LocalPath, scope: Scope, real_gh: Callable[[str, str, Scope], str]
) -> None:
    activation = apply_profile(scope, home, "demo", real_gh)
    assert activation is not None
    assert activation.state == load_state(scope)
    assert activation.state.installed == (*COPIES, *RULES)
    assert home_files(fake_home) == sorted([*(f"{c}/SKILL.md" for c in COPIES), *RULES, STATE])
    assert (fake_home / RULES[0]).read() == "rule\n"
    assert not (fake_home / ".eca").exists()


def test_rules_honour_xdg_config_home(
    home: LocalPath, fake_home: LocalPath, real_gh: Callable[[str, str, Scope], str]
) -> None:
    scope = Scope.home({"HOME": str(fake_home), "XDG_CONFIG_HOME": str(fake_home / "xdg")})
    activation = apply_profile(scope, home, "demo", real_gh)
    assert activation is not None
    assert activation.state.installed == (*COPIES, "xdg/eca/rules/scope.md", "xdg/eca/rules/tests.md")
    assert not (fake_home / ".config").exists()
    revert_profile(scope, activation.state)
    assert home_files(fake_home) == []
    assert (fake_home / "xdg" / "eca" / "rules").is_dir()


def test_xdg_config_home_outside_home_is_refused(tmp: LocalPath, fake_home: LocalPath) -> None:
    with pytest.raises(CLIError, match=r"XDG_CONFIG_HOME .* is outside HOME"):
        Scope.home({"HOME": str(fake_home), "XDG_CONFIG_HOME": str(tmp / "elsewhere")})


def test_existing_home_rule_is_a_conflict(
    home: LocalPath, fake_home: LocalPath, scope: Scope, real_gh: Callable[[str, str, Scope], str]
) -> None:
    (fake_home / ".config" / "eca" / "rules").mkdir()
    (fake_home / RULES[1]).write("mine\n")
    with pytest.raises(SyncError, match=r"(?m)^  \.config/eca/rules/tests\.md$"):
        apply_profile(scope, home, "demo", real_gh)
    assert home_files(fake_home) == [RULES[1]]
    assert (fake_home / RULES[1]).read() == "mine\n"
    assert load_state(scope) is None


def test_off_deletes_rules_but_keeps_the_rules_dir_and_other_rules(
    home: LocalPath, fake_home: LocalPath, scope: Scope, real_gh: Callable[[str, str, Scope], str]
) -> None:
    activation = apply_profile(scope, home, "demo", real_gh)
    assert activation is not None
    (fake_home / ".config" / "eca" / "rules" / "mine.md").write("mine\n")
    revert_profile(scope, activation.state)
    assert home_files(fake_home) == [".config/eca/rules/mine.md"]
    (fake_home / ".config" / "eca" / "rules" / "mine.md").delete()
    assert (fake_home / ".config" / "eca" / "rules").is_dir()


def test_existing_home_skill_is_a_conflict(
    home: LocalPath, fake_home: LocalPath, scope: Scope, real_gh: Callable[[str, str, Scope], str]
) -> None:
    (fake_home / ".agents" / "skills" / "alpha").mkdir()
    (fake_home / ".agents" / "skills" / "alpha" / "SKILL.md").write("mine\n")
    with pytest.raises(SyncError, match=r"(?m)^  \.agents/skills/alpha$"):
        apply_profile(scope, home, "demo", real_gh)
    assert home_files(fake_home) == [".agents/skills/alpha/SKILL.md"]
    assert load_state(scope) is None


def test_off_deletes_recorded_paths_and_keeps_skill_dirs_even_when_empty(
    home: LocalPath, fake_home: LocalPath, scope: Scope, real_gh: Callable[[str, str, Scope], str]
) -> None:
    activation = apply_profile(scope, home, "demo", real_gh)
    assert activation is not None
    revert_profile(scope, activation.state)
    assert home_files(fake_home) == []
    assert (fake_home / ".config" / "eca" / "rules").is_dir()
    assert (fake_home / ".agents" / "skills").is_dir()
    assert (fake_home / ".claude" / "skills").is_dir()
    assert not scope.state_file.exists()
    assert load_state(scope) is None


def test_off_leaves_unrecorded_home_skills_alone(
    home: LocalPath, fake_home: LocalPath, scope: Scope, real_gh: Callable[[str, str, Scope], str]
) -> None:
    activation = apply_profile(scope, home, "demo", real_gh)
    assert activation is not None
    (fake_home / ".claude" / "skills" / "mine").mkdir()
    (fake_home / ".claude" / "skills" / "mine" / "SKILL.md").write("mine\n")
    revert_profile(scope, activation.state)
    assert home_files(fake_home) == [".claude/skills/mine/SKILL.md"]


def test_project_and_home_states_are_independent(
    home: LocalPath, fake_home: LocalPath, project: LocalPath, scope: Scope, real_gh: Callable[[str, str, Scope], str]
) -> None:
    (home / "profiles" / "other.profile").write(f"{FIXTURE_REPO}@beta\n")
    pscope = Scope.project(project)
    home_activation = apply_profile(scope, home, "demo", real_gh)
    project_activation = apply_profile(pscope, home, "other", real_gh)
    assert home_activation is not None and project_activation is not None
    assert load_state(scope) == home_activation.state
    assert load_state(pscope) == project_activation.state
    assert project_activation.state.installed == (".agents/skills/beta", ".claude/skills/beta")
    assert not (fake_home / ".agents" / "skills" / "beta").exists()
    assert not (project / ".agents" / "skills" / "alpha").exists()

    revert_profile(pscope, project_activation.state)
    assert load_state(scope) == home_activation.state
    assert home_files(fake_home) == sorted([*(f"{c}/SKILL.md" for c in COPIES), *RULES, STATE])
    assert not (project / STATE_FILE).exists()


# --- a project set must not duplicate a skill already in ~ -----------------------


def _home_skill(fake_home: LocalPath, root: str, skill: str) -> None:
    (fake_home / root / skill).mkdir()
    (fake_home / root / skill / "SKILL.md").write("mine\n")


def _duplicate(skill: str, *paths: str) -> str:
    return (
        rf"(?m)^skill {skill} is already installed in your home \({re.escape(', '.join(paths))}\); "
        r"remove it from one of the sets$"
    )


@pytest.mark.parametrize("root", [".agents/skills", ".claude/skills"])
def test_project_set_refuses_a_skill_already_in_home(
    home: LocalPath, fake_home: LocalPath, project: LocalPath, root: str, real_gh: Callable[[str, str, Scope], str]
) -> None:
    _home_skill(fake_home, root, "alpha")
    pscope = Scope.project(project, user_home=fake_home)
    with pytest.raises(SyncError, match=_duplicate("alpha", f"~/{root}/alpha")):
        apply_profile(pscope, home, "demo", real_gh)
    assert project_files(project) == []
    assert load_state(pscope) is None
    assert home_files(fake_home) == [f"{root}/alpha/SKILL.md"]


def test_duplicates_are_listed_together_with_project_conflicts(
    home: LocalPath, fake_home: LocalPath, project: LocalPath, real_gh: Callable[[str, str, Scope], str]
) -> None:
    (home / "profiles" / "demo.profile").write(
        "".join(f"{FIXTURE_REPO}@{s}\n" for s in ("alpha", "beta", "gamma"))
    )
    _home_skill(fake_home, ".agents/skills", "alpha")
    _home_skill(fake_home, ".agents/skills", "beta")
    _home_skill(fake_home, ".claude/skills", "beta")
    (project / ".agents" / "skills" / "gamma").mkdir()
    pscope = Scope.project(project, user_home=fake_home)
    with pytest.raises(SyncError) as excinfo:
        apply_profile(pscope, home, "demo", real_gh)
    msg = str(excinfo.value)
    assert re.search(r"(?m)^  \.agents/skills/gamma$", msg)
    assert re.search(_duplicate("alpha", "~/.agents/skills/alpha"), msg)
    assert re.search(_duplicate("beta", "~/.agents/skills/beta", "~/.claude/skills/beta"), msg)
    assert "gamma is already installed" not in msg
    assert project_files(project) == []
    assert load_state(pscope) is None


def test_a_project_rooted_at_home_does_not_see_its_own_files_as_duplicates(
    home: LocalPath, fake_home: LocalPath, real_gh: Callable[[str, str, Scope], str]
) -> None:
    pscope = Scope.project(fake_home, user_home=fake_home)
    _home_skill(fake_home, ".agents/skills", "alpha")
    with pytest.raises(SyncError) as excinfo:
        apply_profile(pscope, home, "demo", real_gh)
    assert re.search(r"(?m)^  \.agents/skills/alpha$", str(excinfo.value))
    assert "already installed in your home" not in str(excinfo.value)

    (fake_home / ".agents").delete()
    activation = apply_profile(pscope, home, "demo", real_gh)
    assert activation is not None
    assert activation.state.installed[: len(COPIES)] == COPIES


def test_home_activation_does_not_look_at_projects(
    home: LocalPath, fake_home: LocalPath, project: LocalPath, scope: Scope, real_gh: Callable[[str, str, Scope], str]
) -> None:
    assert apply_profile(Scope.project(project, user_home=fake_home), home, "demo", real_gh)
    assert apply_profile(scope, home, "demo", real_gh) is not None
