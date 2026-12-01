"""`agent-profile off` deletes exactly what the state file recorded.

The decoy tests are the core: anything present in .agents/skills/,
.claude/skills/ or .eca/rules/ that the profile did not install must survive
untouched.

Activation runs real `gh skill install` in a sandbox git repo (conftest.real_gh).
"""

import re
import shutil

import pytest
from conftest import FIXTURE_REPO, project_files
from plumbum import LocalPath, local

from agent_profile import main
from agent_profile.scope import CLEANUP_DIRS
from agent_profile.scope import Scope
from agent_profile.state import STATE_FILE, load_state


def run(tmp: LocalPath, *args: str) -> int:
    return main(["agent-profile", "--project", str(tmp), *args])


def _ambitious_home(fake_home: LocalPath) -> LocalPath:
    home = fake_home / ".config" / "agent-profile"
    (home / "profiles").mkdir()
    (home / "profiles" / "ambitious.profile").write(f"{FIXTURE_REPO}@alpha\n")
    (home / "rules" / "ambitious").mkdir()
    (home / "rules" / "ambitious" / "scope.md").write("Go big.\n")
    return home


def _project(tmp: LocalPath) -> LocalPath:
    project = tmp / "project"
    project.mkdir()
    local["git"]("init", "-q", str(project))
    return project


def _is_empty(project: LocalPath) -> bool:
    """Nothing left but the sandbox's own .git."""
    return [p.name for p in project.list()] == [".git"]


def _activate(project: LocalPath) -> None:
    assert run(project, "ambitious") == 0
    assert load_state(Scope.project(project)) is not None


def _decoys(tmp: LocalPath) -> None:
    """Files agent-profile did not install, planted after activation."""
    (tmp / ".agents" / "skills" / "decoy-skill").mkdir()
    (tmp / ".agents" / "skills" / "decoy-skill" / "SKILL.md").write("pre-existing\n")
    (tmp / ".agents" / "skills" / "strayskill.txt").write("pre-existing\n")
    (tmp / ".claude" / "skills" / "decoy-skill").mkdir()
    (tmp / ".eca" / "rules" / "decoy-rule.md").write("pre-existing\n")


def test_cleanup_dirs_derive_from_the_roots_deepest_first() -> None:
    assert CLEANUP_DIRS == [
        ".agents/skills", ".claude/skills", ".eca/rules", ".agents", ".claude", ".eca",
    ]


def test_off_removes_exactly_the_recorded_paths(
    tmp: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp)
    _ambitious_home(fake_home)
    _activate(project)
    _decoys(project)
    assert run(project, "off") == 0
    assert "removed profile ambitious" in capfd.readouterr().out

    # recorded paths are gone
    assert not (project / ".agents" / "skills" / "alpha").exists()
    assert not (project / ".claude" / "skills" / "alpha").exists()
    assert not (project / ".eca" / "rules" / "scope.md").exists()
    assert not (project / STATE_FILE).exists()

    # decoys survive untouched, and so do the dirs that hold them
    assert (project / ".agents" / "skills" / "decoy-skill" / "SKILL.md").read() == "pre-existing\n"
    assert (project / ".agents" / "skills" / "strayskill.txt").exists()
    assert (project / ".claude" / "skills" / "decoy-skill").exists()
    assert (project / ".eca" / "rules" / "decoy-rule.md").exists()
    assert project_files(project) == [
        ".agents/skills/decoy-skill/SKILL.md",
        ".agents/skills/strayskill.txt",
        ".eca/rules/decoy-rule.md",
    ]


def test_off_removes_empty_dirs_and_keeps_non_empty_ones(
    tmp: LocalPath, fake_home: LocalPath
) -> None:
    project = _project(tmp)
    _ambitious_home(fake_home)
    _activate(project)
    (project / ".claude" / "settings.json").write("{}\n")  # decoy one level up
    assert run(project, "off") == 0
    assert sorted(p.name for p in project.list()) == [".claude", ".git"]
    assert [p.name for p in (project / ".claude").list()] == ["settings.json"]


def test_off_leaves_the_project_empty(tmp: LocalPath, fake_home: LocalPath) -> None:
    project = _project(tmp)
    _ambitious_home(fake_home)
    _activate(project)
    assert run(project, "off") == 0
    assert _is_empty(project)


def test_off_without_state_file_is_a_noop(tmp: LocalPath, capfd: pytest.CaptureFixture[str]) -> None:
    assert run(tmp, "off") == 0
    assert "no profile active" in capfd.readouterr().out
    assert not (tmp / STATE_FILE).exists()


def test_off_is_idempotent(
    tmp: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp)
    _ambitious_home(fake_home)
    _activate(project)
    assert run(project, "off") == 0
    assert run(project, "off") == 0
    assert "no profile active" in capfd.readouterr().out


def test_off_with_corrupt_state_exits_2(tmp: LocalPath, capfd: pytest.CaptureFixture[str]) -> None:
    (tmp / STATE_FILE).write("{oops")
    assert run(tmp, "off") == 2
    assert STATE_FILE in capfd.readouterr().err


def test_off_with_unknown_state_version_exits_2_and_touches_nothing(
    tmp: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    (tmp / ".agents" / "skills" / "alpha").mkdir()
    (tmp / STATE_FILE).write('{"version": 3, "profile": "x", "skills": ["alpha"]}')
    assert run(tmp, "off") == 2
    assert "by hand" in capfd.readouterr().err
    assert (tmp / ".agents" / "skills" / "alpha").exists()
    assert (tmp / STATE_FILE).exists()


def test_off_never_runs_gh(
    tmp: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp)
    _ambitious_home(fake_home)
    _activate(project)
    capfd.readouterr()
    with local.env(PATH="/nonexistent"):  # gh (and git) unreachable
        assert run(project, "off") == 0
    assert re.fullmatch(r"removed profile ambitious from .*\n", capfd.readouterr().out)
    assert _is_empty(project)


# --- one-command switching ------------------------------------------------


def _two_set_home(fake_home: LocalPath) -> LocalPath:
    home = _ambitious_home(fake_home)
    (home / "profiles" / "main.profile").write(f"{FIXTURE_REPO}@beta\n")
    (home / "rules" / "main").mkdir()
    (home / "rules" / "main" / "everyday.md").write("Small steps.\n")
    return home


def test_activating_another_set_switches_in_one_command(
    tmp: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp)
    _two_set_home(fake_home)
    assert run(project, "main") == 0
    capfd.readouterr()
    assert run(project, "ambitious") == 0
    out = capfd.readouterr().out
    assert re.search(r"(?m)^Installed alpha \(from .*\) in \.claude/skills$", out)
    assert re.search(r"(?m)^removed profile main from .*\nactivated profile ambitious in ", out)
    state = load_state(Scope.project(project))
    assert state is not None and state.profile == "ambitious"
    assert not (project / ".agents" / "skills" / "beta").exists()
    assert not (project / ".eca" / "rules" / "everyday.md").exists()
    assert (project / ".claude" / "skills" / "alpha").exists()
    assert project_files(project) == sorted([
        ".agents/skills/alpha/SKILL.md", ".claude/skills/alpha/SKILL.md",
        ".eca/rules/scope.md", STATE_FILE,
    ])
    assert run(project, "off") == 0
    assert _is_empty(project)


def test_activating_the_active_set_is_a_noop(
    tmp: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp)
    _ambitious_home(fake_home)
    _activate(project)
    before = (project / STATE_FILE).read()
    (project / ".eca" / "rules" / "scope.md").write("changed\n")
    capfd.readouterr()
    assert run(project, "ambitious") == 0
    assert re.fullmatch(r"profile ambitious is already active in .*\n", capfd.readouterr().out)
    assert (project / STATE_FILE).read() == before
    assert (project / ".eca" / "rules" / "scope.md").read() == "changed\n"


def test_switching_to_an_unknown_set_keeps_the_active_one(
    tmp: LocalPath, fake_home: LocalPath
) -> None:
    project = _project(tmp)
    _ambitious_home(fake_home)
    _activate(project)
    assert run(project, "nope") == 2
    state = load_state(Scope.project(project))
    assert state is not None and state.profile == "ambitious"
    assert (project / ".agents" / "skills" / "alpha").exists()


# --- failures ---------------------------------------------------------------


def test_failed_activation_leaves_a_state_file_that_off_fully_cleans(
    tmp: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp)
    home = _ambitious_home(fake_home)
    profile = home / "profiles" / "ambitious.profile"
    profile.write(f"{FIXTURE_REPO}@alpha\n{FIXTURE_REPO}@nope\n{FIXTURE_REPO}@gamma\n")
    assert run(project, "ambitious") == 2
    captured = capfd.readouterr()
    assert re.search(rf"agent-profile: installing '{FIXTURE_REPO}@nope' \(line 2\) failed", captured.err)
    # stopped at the failing line: gamma never attempted, rules never copied
    assert re.findall(r"(?m)^Installed (\S+) ", captured.out) == ["alpha", "alpha"]
    assert project_files(project) == sorted(
        [".agents/skills/alpha/SKILL.md", ".claude/skills/alpha/SKILL.md", STATE_FILE]
    )
    state = load_state(Scope.project(project))
    assert state is not None
    assert state.installed == (".agents/skills/alpha", ".claude/skills/alpha")
    assert run(project, "off") == 0
    assert _is_empty(project)
    # and the set can be activated again once the profile is fixed
    profile.write(f"{FIXTURE_REPO}@alpha\n{FIXTURE_REPO}@gamma\n")
    assert run(project, "ambitious") == 0
    assert project_files(project) == sorted([
        ".agents/skills/alpha/SKILL.md", ".claude/skills/alpha/SKILL.md",
        ".agents/skills/gamma/SKILL.md", ".claude/skills/gamma/SKILL.md",
        ".eca/rules/scope.md", STATE_FILE,
    ])


def test_off_delete_failure_exits_2_keeps_state_and_rerun_completes(
    tmp: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp)
    _ambitious_home(fake_home)
    _activate(project)

    def denied(path: object, *args: object, **kwargs: object) -> None:
        raise PermissionError(13, "Permission denied", str(path))

    with monkeypatch.context() as m:
        m.setattr(shutil, "rmtree", denied)
        capfd.readouterr()
        assert run(project, "off") == 2
    err = capfd.readouterr().err
    assert ".agents/skills/alpha" in err
    assert "Permission denied" in err
    assert "re-run `agent-profile off`" in err
    assert "Traceback" not in err
    assert (project / STATE_FILE).exists()
    assert (project / ".agents" / "skills" / "alpha").exists()

    assert run(project, "off") == 0
    assert _is_empty(project)


def test_off_resumes_after_partial_removal(
    tmp: LocalPath, fake_home: LocalPath
) -> None:
    """Some recorded paths already gone (interrupted off): the rest still go."""
    project = _project(tmp)
    _ambitious_home(fake_home)
    _activate(project)
    shutil.rmtree(project / ".agents" / "skills" / "alpha")
    assert run(project, "off") == 0
    assert _is_empty(project)
