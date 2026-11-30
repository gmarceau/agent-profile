import pytest
from plumbum import LocalPath

from agent_profile.scope import CLEANUP_DIRS, Scope, project_root
from agent_profile.state import STATE_FILE


def test_project_scope_reproduces_the_project_layout(tmp: LocalPath) -> None:
    scope = Scope.project(tmp)
    assert scope.root == tmp
    assert scope.gh_scope == "project"
    assert scope.state_file == tmp / STATE_FILE
    assert scope.rules_dir == tmp / ".eca" / "rules"
    assert scope.cleanup_dirs == tuple(CLEANUP_DIRS)


def test_home_scope_uses_home_gh_user_and_xdg_state(tmp: LocalPath) -> None:
    scope = Scope.home({"HOME": str(tmp)})
    assert scope.root == tmp
    assert scope.gh_scope == "user"
    assert scope.state_file == tmp / ".config" / "agent-profile" / "state.json"
    assert scope.rules_dir == tmp / ".config" / "eca" / "rules"
    assert scope.cleanup_dirs == ()


def test_home_scope_honours_xdg_config_home(tmp: LocalPath) -> None:
    scope = Scope.home({"HOME": str(tmp), "XDG_CONFIG_HOME": str(tmp / "xdg")})
    assert scope.state_file == tmp / "xdg" / "agent-profile" / "state.json"
    assert scope.rules_dir == tmp / "xdg" / "eca" / "rules"


@pytest.mark.parametrize("xdg", ["", "relative/dir"])
def test_home_scope_ignores_empty_or_relative_xdg_config_home(tmp: LocalPath, xdg: str) -> None:
    scope = Scope.home({"HOME": str(tmp), "XDG_CONFIG_HOME": xdg})
    assert scope.state_file == tmp / ".config" / "agent-profile" / "state.json"


def test_project_root_of_a_repo_subdir_is_the_toplevel(project: LocalPath) -> None:
    """gh skill's project scope installs at the git toplevel, so we resolve the same way."""
    sub = project / "a" / "b"
    sub.mkdir()
    assert project_root(sub) == project
    assert project_root(project) == project


def test_project_root_outside_a_repo_is_the_dir_itself(tmp: LocalPath) -> None:
    plain = tmp / "plain"
    plain.mkdir()
    assert project_root(plain) == plain
