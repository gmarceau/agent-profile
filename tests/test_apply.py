"""apply_profile with the real install function (conftest.real_gh): skills come
from gh --from-local in a sandbox git repo."""

import re
from collections.abc import Callable

import pytest
from conftest import FIXTURE_REPO, project_files
from plumbum import LocalPath

from agent_profile.apply import apply_profile, _rel
from agent_profile.errors import CLIError, ConfigError, EngineError, SyncError
from agent_profile.scope import Scope
from agent_profile.state import STATE_FILE, Pin, ProfileState, load_state, save_state

SKILLS = (".agents/skills/alpha", ".claude/skills/alpha")
SKILL_FILES = [f"{d}/SKILL.md" for d in SKILLS]
RULES = (".eca/rules/scope.md", ".eca/rules/tests.md")


@pytest.fixture
def home(tmp: LocalPath) -> LocalPath:
    home = tmp / "home"
    (home / "profiles").mkdir()
    (home / "profiles" / "ambitious.profile").write(f"{FIXTURE_REPO}@alpha\n")
    (home / "profiles" / "norules.profile").write(f"{FIXTURE_REPO}@alpha\n")
    (home / "rules" / "ambitious").mkdir()
    (home / "rules" / "ambitious" / "scope.md").write("# Scope\nGo big.\n")
    (home / "rules" / "ambitious" / "tests.md").write("# Tests\nLots.\n")
    (home / "rules" / "ambitious" / "notes.txt").write("not a rule\n")
    return home


def test_namespaced_token_installs_and_records_by_dir_name(
    home: LocalPath, project: LocalPath, monkeypatch: pytest.MonkeyPatch
) -> None:
    # gh matches a namespaced token by name and installs it under the skill's
    # dir name; --from-local cannot resolve such a token (gh 2.102), so the
    # engine is stood in for (see the engine-level stand-in test). activation
    # contracts, state paths and pin keys must follow the dir name.
    (home / "profiles" / "ns.profile").write(f"{FIXTURE_REPO}@extra/alpha\n")

    def fake_install(repo: str, skill: str, scope: Scope, ref: str | None = None) -> str:
        dir_name = skill.rsplit("/", 1)[-1]
        for agent in (".agents", ".claude"):
            d = scope.root.join(agent, "skills", dir_name)
            d.mkdir()
            d.join("SKILL.md").write("")
        return dir_name

    activation = apply_profile(Scope.project(project), home, "ns", fake_install)
    assert activation is not None
    state = load_state(Scope.project(project))
    assert state is not None
    assert state.installed == SKILLS
    assert state.pins == ()


def test_conflicts_key_on_the_dir_a_token_installs_into(
    home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str]
) -> None:
    (project / ".agents" / "skills" / "alpha").mkdir()
    (home / "profiles" / "ns.profile").write(f"{FIXTURE_REPO}@extra/alpha\n")
    with pytest.raises(SyncError) as excinfo:
        apply_profile(Scope.project(project), home, "ns", engine)
    assert ".agents/skills/alpha" in str(excinfo.value)
    assert project_files(project) == []  # nothing reached gh


@pytest.fixture
def engine(real_gh: Callable[[str, str, Scope, str | None], str]) -> Callable[[str, str, Scope, str | None], str]:
    return real_gh


def test_pinned_entry_passes_its_ref_to_the_engine(
    tmp: LocalPath, home: LocalPath, project: LocalPath, real_gh: Callable[[str, str, Scope, str | None], str]
) -> None:
    (home / "profiles" / "pinned.profile").write(f"{FIXTURE_REPO}@alpha#v1.2\n")
    seen: list[str | None] = []

    def spy_install(repo: str, skill: str, scope: Scope, ref: str | None = None) -> str:
        seen.append(ref)
        # ref dropped: the sandbox routes gh through --from-local, which gh
        # refuses to combine with a pin.
        return real_gh(repo, skill, scope, None)

    apply_profile(Scope.project(project), home, "pinned", spy_install)
    assert seen == ["v1.2"]
    state = load_state(Scope.project(project))
    assert state is not None
    assert state.pins == (Pin(skill="alpha", ref="v1.2"),)


def test_copies_rules_into_eca_rules(home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str]) -> None:
    apply_profile(Scope.project(project), home, "ambitious", engine)
    rules = project / ".eca" / "rules"
    assert sorted(p.name for p in rules.list()) == ["scope.md", "tests.md"]
    assert (rules / "scope.md").read() == "# Scope\nGo big.\n"


def test_state_records_installed_skills_and_rules(
    home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str]
) -> None:
    activation = apply_profile(Scope.project(project), home, "ambitious", engine)
    assert activation is not None
    returned = activation.state
    assert load_state(Scope.project(project)) == returned
    assert returned.installed == (*SKILLS, *RULES)
    assert returned.pins == ()
    assert project_files(project) == sorted([*SKILL_FILES, *RULES, STATE_FILE])


def test_into_existing_rules_dir(home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str]) -> None:
    (project / ".eca" / "rules").mkdir()
    (project / ".eca" / "rules" / "mine.md").write("mine\n")
    activation = apply_profile(Scope.project(project), home, "ambitious", engine)
    assert activation is not None
    state = activation.state
    assert state.installed == (*SKILLS, *RULES)


def test_missing_rules_dir_is_skipped_silently(
    home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str]
) -> None:
    activation = apply_profile(Scope.project(project), home, "norules", engine)
    assert activation is not None
    state = activation.state
    assert state.installed == SKILLS
    assert project_files(project) == sorted([*SKILL_FILES, STATE_FILE])


def test_conflicting_rule_aborts_with_no_partial_copy(
    home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str]
) -> None:
    rules = project / ".eca" / "rules"
    rules.mkdir()
    (rules / "tests.md").write("mine\n")  # sorts after scope.md
    with pytest.raises(SyncError) as excinfo:
        apply_profile(Scope.project(project), home, "ambitious", engine)
    assert ".eca/rules/tests.md" in str(excinfo.value)
    assert not (rules / "scope.md").exists()
    assert (rules / "tests.md").read() == "mine\n"
    assert load_state(Scope.project(project)) is None
    assert project_files(project) == [".eca/rules/tests.md"]


def test_broken_symlink_at_a_rule_target_is_a_conflict(
    home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str]
) -> None:
    rules = project / ".eca" / "rules"
    rules.mkdir()
    escapee = rules / "tests.md"
    (project / "nowhere.md").symlink(escapee)  # dangling: target does not exist
    with pytest.raises(SyncError) as excinfo:
        apply_profile(Scope.project(project), home, "ambitious", engine)
    assert ".eca/rules/tests.md" in str(excinfo.value)
    assert escapee.is_symlink()  # kept: deleting or copying through it is the bug
    assert not escapee.exists()  # and nothing was copied through the link
    assert not (project / "nowhere.md").exists()  # its target was never written
    assert load_state(Scope.project(project)) is None
    assert project_files(project) == []  # is_file() follows the dangling link, so rglob hides it


def test_switches_off_the_active_set_first(home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str]) -> None:
    apply_profile(Scope.project(project), home, "norules", engine)
    activation = apply_profile(Scope.project(project), home, "ambitious", engine)
    assert activation is not None
    state = activation.state
    assert state.profile == "ambitious"
    assert state.installed == (*SKILLS, *RULES)


def test_same_set_returns_none_and_touches_nothing(
    home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str], capfd: pytest.CaptureFixture[str]
) -> None:
    save_state(Scope.project(project), ProfileState(profile="ambitious"))
    assert apply_profile(Scope.project(project), home, "ambitious", engine) is None
    assert capfd.readouterr().out == ""
    assert project_files(project) == [STATE_FILE]


def test_invalid_profile_aborts_before_touching_project(
    home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str]
) -> None:
    (home / "profiles" / "ambitious.profile").write("not a source\n")
    with pytest.raises(ConfigError):
        apply_profile(Scope.project(project), home, "ambitious", engine)
    assert project_files(project) == []


def test_failure_mid_copy_still_records_what_was_copied(
    home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent_profile.apply as apply_mod

    real_copy = apply_mod._copy_file
    calls = []

    def flaky_copy(src: LocalPath, dst: LocalPath) -> None:
        calls.append(dst.name)
        if len(calls) == 2:
            raise OSError("disk full")
        real_copy(src, dst)

    monkeypatch.setattr(apply_mod, "_copy_file", flaky_copy)
    with pytest.raises(CLIError) as excinfo:
        apply_profile(Scope.project(project), home, "ambitious", engine)
    assert "disk full" in str(excinfo.value)
    assert "agent-profile off" in str(excinfo.value)
    state = load_state(Scope.project(project))
    assert state is not None
    assert state.installed == (*SKILLS, ".eca/rules/scope.md")


def test_failing_save_alone_raises_cli_error(
    home: LocalPath, project: LocalPath, engine: Callable[[str, str, Scope, str | None], str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent_profile.apply as apply_mod

    def failing_save(scope: Scope, state: ProfileState) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(apply_mod, "save_state", failing_save)
    with pytest.raises(CLIError) as excinfo:
        apply_profile(Scope.project(project), home, "ambitious", engine)
    assert "disk full" in str(excinfo.value)
    assert STATE_FILE in str(excinfo.value)
    assert "remove" in str(excinfo.value)


def test_failing_save_keeps_the_in_flight_error(
    home: LocalPath, project: LocalPath, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    import agent_profile.apply as apply_mod

    def failing_save(scope: Scope, state: ProfileState) -> None:
        raise OSError("disk full")

    def engine(repo: str, skill: str, scope: Scope, ref: str | None = None) -> str:
        raise EngineError("boom")

    monkeypatch.setattr(apply_mod, "save_state", failing_save)
    with pytest.raises(SyncError) as excinfo:
        apply_profile(Scope.project(project), home, "ambitious", engine)
    assert "boom" in str(excinfo.value)
    assert "agent-profile off" in str(excinfo.value)
    err = capfd.readouterr().err
    assert "could not save state" in err
    assert "disk full" in err
    assert "off may not clean everything" in err


def test_rel_refuses_paths_outside_the_root(project: LocalPath) -> None:
    escapee = project / ".." / "outside.md"
    with pytest.raises(CLIError) as excinfo:
        _rel(Scope.project(project), escapee)
    assert str(escapee) in str(excinfo.value)
    assert str(project) in str(excinfo.value)


def test_sync_error_is_a_cli_error() -> None:
    assert issubclass(SyncError, CLIError)
