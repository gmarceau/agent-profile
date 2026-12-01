"""update_profile: sync the active set with its profile file and rules dir.
Installs go through the real install function (conftest.real_gh); pins, which
the sandbox cannot install, go through a recording stand-in."""

from collections.abc import Callable

import pytest
from conftest import FIXTURE_REPO, project_files
from plumbum import LocalPath

import agent_profile.update
from agent_profile.apply import apply_profile
from agent_profile.errors import CLIError, EngineError, SyncError
from agent_profile.scope import Scope
from agent_profile.state import STATE_FILE, Pin, ProfileState, load_state
from agent_profile.update import update_profile

Install = Callable[[str, str, Scope, str | None], str]


def _dirs(*skills: str) -> list[str]:
    return [f"{root}/skills/{s}" for s in skills for root in (".agents", ".claude")]


def _files(*skills: str) -> list[str]:
    return [f"{d}/SKILL.md" for d in _dirs(*skills)]


@pytest.fixture
def home(tmp: LocalPath) -> LocalPath:
    home = tmp / "home"
    (home / "profiles").mkdir()
    (home / "rules" / "main").mkdir()
    return home


def _profile(home: LocalPath, *skills: str) -> None:
    (home / "profiles" / "main.profile").write("".join(f"{FIXTURE_REPO}@{s}\n" for s in skills))


def _activate(home: LocalPath, project: LocalPath, install: Install, *skills: str) -> Scope:
    _profile(home, *skills)
    scope = Scope.project(project)
    assert apply_profile(scope, home, "main", install) is not None
    return scope


def _state(scope: Scope) -> ProfileState:
    state = load_state(scope)
    assert state is not None
    return state


def test_unchanged_profile_touches_nothing_and_keeps_every_skill(
    home: LocalPath, project: LocalPath, real_gh: Install
) -> None:
    scope = _activate(home, project, real_gh, "alpha", "beta")
    before = _state(scope)
    result = update_profile(scope, home, (), dry_run=False, install=real_gh)
    assert result.keep == ("alpha", "beta")
    assert result.lines == ()
    assert _state(scope) == before


def test_a_skill_added_to_the_profile_is_installed(
    home: LocalPath, project: LocalPath, real_gh: Install
) -> None:
    scope = _activate(home, project, real_gh, "alpha")
    _profile(home, "alpha", "beta")
    result = update_profile(scope, home, (), dry_run=False, install=real_gh)
    assert result.keep == ("alpha",)
    assert result.lines == (f"installed {FIXTURE_REPO}@beta",)
    assert _state(scope).installed == (*_dirs("alpha"), *_dirs("beta"))
    assert project_files(project) == sorted([*_files("alpha", "beta"), STATE_FILE])


def test_a_skill_dropped_from_the_profile_is_removed(
    home: LocalPath, project: LocalPath, real_gh: Install
) -> None:
    scope = _activate(home, project, real_gh, "alpha", "beta")
    _profile(home, "alpha")
    result = update_profile(scope, home, (), dry_run=False, install=real_gh)
    assert result.keep == ("alpha",)
    assert result.lines == tuple(f"removed {d}" for d in _dirs("beta"))
    assert _state(scope).installed == tuple(_dirs("alpha"))
    assert project_files(project) == sorted([*_files("alpha"), STATE_FILE])


def test_a_changed_pin_reinstalls_the_skill(home: LocalPath, project: LocalPath) -> None:
    calls: list[tuple[str, str | None]] = []

    def pinning_install(repo: str, skill: str, scope: Scope, ref: str | None = None) -> str:
        calls.append((skill, ref))
        for d in _dirs(skill):
            (scope.root / d).mkdir()
            (scope.root / d / "SKILL.md").write(f"{skill} at {ref}\n")
        return skill

    (home / "profiles" / "main.profile").write(f"{FIXTURE_REPO}@alpha#v1\n{FIXTURE_REPO}@beta\n")
    scope = Scope.project(project)
    apply_profile(scope, home, "main", pinning_install)
    (home / "profiles" / "main.profile").write(f"{FIXTURE_REPO}@alpha#v2\n{FIXTURE_REPO}@beta\n")
    calls.clear()
    result = update_profile(scope, home, (), dry_run=False, install=pinning_install)
    assert calls == [("alpha", "v2")]
    assert result.keep == ("beta",)
    assert result.lines == (
        *(f"removed {d}" for d in _dirs("alpha")),
        f"installed {FIXTURE_REPO}@alpha#v2",
    )
    state = _state(scope)
    assert state.pins == (Pin(skill="alpha", ref="v2"),)
    assert sorted(state.installed) == sorted(_dirs("alpha", "beta"))
    assert (project / ".claude/skills/alpha/SKILL.md").read() == "alpha at v2\n"


def test_rules_are_recopied_added_and_removed(
    home: LocalPath, project: LocalPath, real_gh: Install
) -> None:
    (home / "rules" / "main" / "keep.md").write("old\n")
    (home / "rules" / "main" / "drop.md").write("drop\n")
    scope = _activate(home, project, real_gh, "alpha")
    (home / "rules" / "main" / "keep.md").write("new\n")
    (home / "rules" / "main" / "drop.md").delete()
    (home / "rules" / "main" / "add.md").write("add\n")
    result = update_profile(scope, home, (), dry_run=False, install=real_gh)
    assert result.lines == (
        "removed .eca/rules/drop.md",
        "copied .eca/rules/add.md",
        "copied .eca/rules/keep.md",
    )
    assert (project / ".eca/rules/keep.md").read() == "new\n"
    assert sorted(_state(scope).installed) == sorted(
        [*_dirs("alpha"), ".eca/rules/add.md", ".eca/rules/keep.md"]
    )
    assert not (project / ".eca/rules/drop.md").exists()


def test_skill_names_restrict_the_sync_and_leave_rules_alone(
    home: LocalPath, project: LocalPath, real_gh: Install
) -> None:
    (home / "rules" / "main" / "r.md").write("old\n")
    scope = _activate(home, project, real_gh, "alpha", "beta")
    (home / "rules" / "main" / "r.md").write("new\n")
    _profile(home, "alpha", "gamma")  # beta dropped, gamma added
    result = update_profile(scope, home, ("gamma", "alpha"), dry_run=False, install=real_gh)
    assert result.keep == ("alpha",)
    assert result.lines == (f"installed {FIXTURE_REPO}@gamma",)
    assert (project / ".claude/skills/beta").exists()  # not named, so not removed
    assert (project / ".eca/rules/r.md").read() == "old\n"


def test_a_name_in_neither_the_profile_nor_the_state_is_an_error(
    home: LocalPath, project: LocalPath, real_gh: Install
) -> None:
    scope = _activate(home, project, real_gh, "alpha")
    with pytest.raises(CLIError) as excinfo:
        update_profile(scope, home, ("nope",), dry_run=False, install=real_gh)
    assert "nope" in str(excinfo.value) and "main" in str(excinfo.value)


def test_dry_run_reports_the_plan_and_touches_nothing(
    home: LocalPath, project: LocalPath, real_gh: Install
) -> None:
    (home / "rules" / "main" / "r.md").write("old\n")
    scope = _activate(home, project, real_gh, "alpha", "beta")
    before = (_state(scope), project_files(project))
    _profile(home, "alpha", "gamma")
    (home / "rules" / "main" / "r.md").write("new\n")
    result = update_profile(scope, home, (), dry_run=True, install=real_gh)
    assert result.keep == ("alpha",)
    assert result.lines == (
        *(f"would remove {d}" for d in _dirs("beta")),
        f"would install {FIXTURE_REPO}@gamma",
        "would copy .eca/rules/r.md",
    )
    assert (_state(scope), project_files(project)) == before
    assert (project / ".eca/rules/r.md").read() == "old\n"


def test_an_added_skill_that_would_clobber_is_refused_before_anything_changes(
    home: LocalPath, project: LocalPath, real_gh: Install
) -> None:
    scope = _activate(home, project, real_gh, "alpha", "beta")
    (project / ".claude/skills/gamma").mkdir()
    _profile(home, "alpha", "gamma")
    with pytest.raises(SyncError) as excinfo:
        update_profile(scope, home, (), dry_run=False, install=real_gh)
    assert ".claude/skills/gamma" in str(excinfo.value)
    assert (project / ".claude/skills/beta").exists()  # the removal did not run
    assert _state(scope).installed == tuple(_dirs("alpha", "beta"))


def test_a_failed_install_still_records_what_changed(
    home: LocalPath, project: LocalPath, real_gh: Install
) -> None:
    scope = _activate(home, project, real_gh, "alpha", "beta")
    _profile(home, "alpha", "nonexistent")  # beta dropped; the add fails in gh
    with pytest.raises(SyncError):
        update_profile(scope, home, (), dry_run=False, install=real_gh)
    assert _state(scope).installed == tuple(_dirs("alpha"))  # beta's removal is recorded


def test_a_failing_save_alone_raises_cli_error(
    home: LocalPath, project: LocalPath, real_gh: Install, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent_profile.update as update_mod

    def failing_save(scope: Scope, state: ProfileState) -> None:
        raise OSError("disk full")

    scope = _activate(home, project, real_gh, "alpha")
    monkeypatch.setattr(update_mod, "save_state", failing_save)
    with pytest.raises(CLIError) as excinfo:
        update_profile(scope, home, (), dry_run=False, install=real_gh)
    assert "disk full" in str(excinfo.value)
    assert STATE_FILE in str(excinfo.value)
    assert "remove" in str(excinfo.value)


def test_a_failing_save_keeps_the_in_flight_error(
    home: LocalPath, project: LocalPath, real_gh: Install, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    def boom(repo: str, skill: str, scope: Scope, ref: str | None = None) -> str:
        raise EngineError("boom")

    def failing_save(scope: Scope, state: ProfileState) -> None:
        raise OSError("disk full")

    scope = _activate(home, project, real_gh, "alpha", "beta")
    _profile(home, "alpha", "gamma")  # beta dropped; the add fails
    monkeypatch.setattr(agent_profile.update, "save_state", failing_save)
    with pytest.raises(SyncError) as excinfo:
        update_profile(scope, home, (), dry_run=False, install=boom)
    assert "boom" in str(excinfo.value)  # the in-flight error, not the save's
    err = capfd.readouterr().err
    assert "could not save state" in err
    assert "off may not clean everything" in err
