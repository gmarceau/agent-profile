"""Real network + gh smoke tests. Deselected by default; run with `task live`."""

import re

import pytest
from plumbum import LocalPath, local

from agent_profile import main
from agent_profile.engine import SKILL_ROOTS, install
from agent_profile.scope import Scope
from agent_profile.errors import EngineError

pytestmark = pytest.mark.live


@pytest.fixture
def repo(tmp: LocalPath) -> LocalPath:
    """gh skill installs at project scope only inside a git repository."""
    local["git"]("init", "-q", str(tmp))
    return tmp


def test_real_install_of_one_small_skill(
    repo: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    assert install("anthropics/skills", "skill-creator", Scope.project(repo)) == "skill-creator"
    captured = capfd.readouterr()
    # One verdict per call on the filtered, merged out; gh's boilerplate is
    # dropped outright, so nothing repeats and stderr stays silent.
    verdicts = [line for line in captured.out.splitlines() if "Installed skill-creator" in line]
    assert len(verdicts) == len(SKILL_ROOTS)
    assert ".agents/skills" in verdicts[0] and ".claude/skills" in verdicts[1]
    assert not re.search(r"Using ref|not verified|Note: found|gh skill preview", captured.out)
    assert not captured.err
    assert (repo / ".agents" / "skills" / "skill-creator" / "SKILL.md").is_file()
    assert (repo / ".claude" / "skills" / "skill-creator" / "SKILL.md").is_file()


def test_unknown_skill_is_an_engine_error(repo: LocalPath) -> None:
    with pytest.raises(EngineError):
        install("anthropics/skills", "no-such-skill-xyz", Scope.project(repo))


def test_global_activate_and_off_with_a_fake_home(
    tmp: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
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
        # gh's verdicts flow through as they are printed; the filtered stdout
        # carries them plus the summary, and its stderr stays silent.
        captured = capfd.readouterr()
        assert captured.out.endswith(
            f"activated profile one in {fake}\n"
            "installed:\n  .agents/skills/skill-creator\n  .claude/skills/skill-creator\n"
        )
        assert len(captured.out.splitlines()) <= 8  # 2 gh verdicts + 4 summary lines
        assert not re.search(r"Using ref|not verified|gh skill preview", captured.out)
        assert not captured.err
        for root in (".agents", ".claude"):
            assert (fake / root / "skills" / "skill-creator" / "SKILL.md").is_file()
        assert (fake / ".config" / "agent-profile" / "state.json").is_file()

        assert main(["agent-profile", "-g", "off"]) == 0
        assert capfd.readouterr().out == f"removed profile one from {fake}\n"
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
