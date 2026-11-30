"""Real network + gh smoke tests. Deselected by default; run with `task live`."""

import pytest
from plumbum import LocalPath, local

from agent_profile import main
from agent_profile.engine import GhSkillEngine
from agent_profile.scope import Scope
from agent_profile.errors import EngineError

pytestmark = pytest.mark.live


@pytest.fixture
def repo(tmp: LocalPath) -> LocalPath:
    """gh skill installs at project scope only inside a git repository."""
    local["git"]("init", "-q", str(tmp))
    return tmp


def test_real_install_of_one_small_skill(repo: LocalPath) -> None:
    scope = Scope.project(repo)
    assert GhSkillEngine().install("anthropics/skills", "skill-creator", scope) == "skill-creator"
    assert (repo / ".agents" / "skills" / "skill-creator" / "SKILL.md").is_file()
    assert (repo / ".claude" / "skills" / "skill-creator" / "SKILL.md").is_file()


def test_unknown_skill_is_an_engine_error(repo: LocalPath) -> None:
    with pytest.raises(EngineError):
        GhSkillEngine().install("anthropics/skills", "no-such-skill-xyz", Scope.project(repo))


def test_global_activate_and_off_with_a_fake_home(tmp: LocalPath) -> None:
    """-g end to end against GitHub: gh's login lives under HOME, so the fake
    HOME gets the real token through GH_TOKEN."""
    token = local["gh"]("auth", "token").strip()
    ap_home = tmp / "ap-home"
    (ap_home / "profiles").mkdir()
    (ap_home / "profiles" / "one.profile").write("anthropics/skills@skill-creator\n")
    fake = tmp / "fakehome"
    fake.mkdir()
    with local.env(HOME=str(fake), GH_TOKEN=token):
        local.env.pop("XDG_CONFIG_HOME", "")
        assert main(["agent-profile", "--home", str(ap_home), "-g", "one"]) == 0
        for root in (".agents", ".claude"):
            assert (fake / root / "skills" / "skill-creator" / "SKILL.md").is_file()
        assert (fake / ".config" / "agent-profile" / "state.json").is_file()

        assert main(["agent-profile", "-g", "off"]) == 0
    for root in (".agents", ".claude"):
        assert not (fake / root / "skills" / "skill-creator").exists()
    assert not (fake / ".config" / "agent-profile" / "state.json").exists()


def test_activate_and_off_from_a_subdir_install_at_the_repo_root(tmp: LocalPath) -> None:
    """Real gh installs at the git toplevel even from a subdir; agent-profile follows."""
    repo = tmp / "repo"
    repo.mkdir()
    local["git"]("init", "-q", str(repo))
    ap_home = tmp / "ap-home"
    (ap_home / "profiles").mkdir()
    (ap_home / "profiles" / "one.profile").write("anthropics/skills@skill-creator\n")
    sub = repo / "sub"
    sub.mkdir()
    assert main(["agent-profile", "--home", str(ap_home), "-C", str(sub), "one"]) == 0
    for root in (".agents", ".claude"):
        assert (repo / root / "skills" / "skill-creator" / "SKILL.md").is_file()
        assert not (sub / root).exists()

    assert main(["agent-profile", "-C", str(sub), "off"]) == 0
    assert sorted(p.name for p in repo.list()) == [".git", "sub"]
    assert sub.list() == []
