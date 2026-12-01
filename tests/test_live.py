"""Real network + gh smoke tests. Deselected by default; run with `task live`."""

import json
import re

import pytest
from plumbum import LocalPath, local

from agent_profile import main
from agent_profile.engine import SKILL_ROOTS, install, update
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


PIN_SHA = "e4bb5d960d87126ff3b3a8af1a104b7db67560ba"
"""anthropics/skills default branch's HEAD when this was written; a commit once
pushed to a public repo keeps resolving."""


def test_pinned_install_records_the_sha(repo: LocalPath, capfd: pytest.CaptureFixture[str]) -> None:
    assert (
        install("anthropics/skills", "skill-creator", Scope.project(repo), PIN_SHA)
        == "skill-creator"
    )
    text = (repo / ".agents" / "skills" / "skill-creator" / "SKILL.md").read_text()
    assert re.search(rf"(?m)^\s*github-pinned: {PIN_SHA}$", text)
    assert re.search(rf"(?m)^\s*github-ref: {PIN_SHA}$", text)
    # Pinning does not change what reaches the terminal: one verdict per root,
    # gh's ref-resolution line still dropped as noise.
    out = capfd.readouterr().out
    assert len([line for line in out.splitlines() if "Installed skill-creator" in line]) == 2
    assert not re.search(r"Using ref", out)


def test_exact_path_tokens_install_their_dir(repo: LocalPath) -> None:
    """gh's exact-path argument forms, the way a profile would name them:
    a dir-style path, and a `.../SKILL.md` path (its enclosing dir)."""
    assert (
        install("anthropics/skills", "skills/skill-creator", Scope.project(repo))
        == "skill-creator"
    )
    assert (repo / ".agents" / "skills" / "skill-creator" / "SKILL.md").is_file()


def test_a_skill_md_path_token_installs_its_dir(repo: LocalPath) -> None:
    assert (
        install("anthropics/skills", "skills/skill-creator/SKILL.md", Scope.project(repo))
        == "skill-creator"
    )
    assert (repo / ".agents" / "skills" / "skill-creator" / "SKILL.md").is_file()


def test_real_update_passes_through_and_keeps_a_pinned_skill(repo: LocalPath) -> None:
    """`update` hands the terminal to gh, so its own output is not captured
    (that is the point). gh's documented skip-list keeps the pinned skill
    exactly in place; the unpinned one refreshes (or reports as up to date)."""
    assert install("anthropics/skills", "skill-creator", Scope.project(repo)) == "skill-creator"
    assert update(Scope.project(repo), ("skill-creator",), ("--all",)) == 0
    assert (repo / ".agents" / "skills" / "skill-creator" / "SKILL.md").is_file()

    assert (
        install("anthropics/skills", "slack-gif-creator", Scope.project(repo), PIN_SHA)
        == "slack-gif-creator"
    )
    assert update(Scope.project(repo), ("slack-gif-creator",), ("--all",)) == 0
    for root in SKILL_ROOTS:
        text = (repo.join(*root, "slack-gif-creator", "SKILL.md")).read_text()
        assert re.search(rf"(?m)^\s*github-pinned: {PIN_SHA}$", text), "gh skipped the pin"


def test_bogus_pin_is_an_engine_error_naming_the_pinned_source(repo: LocalPath) -> None:
    with pytest.raises(EngineError) as excinfo:
        install("anthropics/skills", "skill-creator", Scope.project(repo), "0123456789abc")
    message = str(excinfo.value)
    assert "anthropics/skills@skill-creator#0123456789abc" in message
    assert "failed with exit code 1" in message


def test_global_activate_and_off_with_a_fake_home(
    tmp: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    """-g end to end against GitHub, with the profile pinned to a ref: gh's
    login lives under HOME, so the fake HOME gets the real token through
    GH_TOKEN. Pins reach both gh (--pin) and the state file, and status
    annotates them."""
    token = local["gh"]("auth", "token").strip()
    fake = tmp / "fakehome"
    fake.mkdir()
    profiles = fake / ".config" / "agent-profile" / "profiles"
    profiles.mkdir()
    (profiles / "one.profile").write(f"anthropics/skills@skill-creator#{PIN_SHA}\n")
    with local.env(HOME=str(fake), GH_TOKEN=token):
        assert main(["agent-profile", "-g", "one"]) == 0
        # gh's verdicts flow through as they are printed; the filtered stdout
        # carries them plus the summary, and its stderr stays silent.
        captured = capfd.readouterr()
        assert captured.out.endswith(
            f"activated profile one in {fake}\n"
            "installed:\n"
            f"  .agents/skills/skill-creator (pinned to {PIN_SHA})\n"
            f"  .claude/skills/skill-creator (pinned to {PIN_SHA})\n"
        )
        assert len(captured.out.splitlines()) <= 8  # 2 gh verdicts + 4 summary lines
        assert not re.search(r"Using ref|not verified|gh skill preview", captured.out)
        assert not captured.err
        for root in (".agents", ".claude"):
            assert (fake / root / "skills" / "skill-creator" / "SKILL.md").is_file()
        state_path = fake / ".config" / "agent-profile" / "state.json"
        assert state_path.is_file()
        assert json.loads(state_path.read())["pins"] == [
            {"skill": "skill-creator", "ref": PIN_SHA}
        ]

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
    with local.env(HOME=str(tmp)):
        profiles = tmp / ".config" / "agent-profile" / "profiles"
        profiles.mkdir()
        (profiles / "one.profile").write("anthropics/skills@skill-creator\n")
        sub = repo / "sub"
        sub.mkdir()
        assert main(["agent-profile", "-C", str(sub), "one"]) == 0
        for root in (".agents", ".claude"):
            assert (repo / root / "skills" / "skill-creator" / "SKILL.md").is_file()
            assert not (sub / root).exists()

        assert main(["agent-profile", "-C", str(sub), "off"]) == 0
    assert sorted(p.name for p in repo.list()) == [".git", "sub"]
    assert sub.list() == []
