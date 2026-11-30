import os
import re
import threading
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

import pytest
from conftest import FIXTURE_DIR, FIXTURE_REPO, project_files
from plumbum import LocalPath, local

from agent_profile.engine import (
    AGENT_TARGETS,
    SKILL_ROOTS,
    GhSkillEngine,
    SkillsEngine,
    plumbum_runner,
)
from agent_profile.scope import Scope
from agent_profile.errors import EngineError


def test_targets_agents_through_their_own_dirs() -> None:
    # universal -> .agents/skills (ECA, Codex, OpenCode); claude-code -> .claude/skills.
    assert dict(AGENT_TARGETS) == {
        "universal": (".agents", "skills"),
        "claude-code": (".claude", "skills"),
    }
    assert SKILL_ROOTS == ((".agents", "skills"), (".claude", "skills"))


def test_commands_are_one_gh_install_per_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()  # drop conftest's --from-local routing
    assert GhSkillEngine().commands(
        "anthropics/skills", "skill-creator", Scope.project(local.cwd.getpath())
    ) == [
        ["gh", "skill", "install", "anthropics/skills", "skill-creator", "--agent", "universal"],
        ["gh", "skill", "install", "anthropics/skills", "skill-creator", "--agent", "claude-code"],
    ]


class FakeRunner:
    """Records each call and creates the skill dir gh would have created."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], LocalPath, dict[str, str]]] = []

    def __call__(self, argv: Sequence[str], cwd: LocalPath, env: Mapping[str, str]) -> None:
        self.calls.append((list(argv), cwd, dict(env)))
        agent = argv[argv.index("--agent") + 1]
        cwd.join(*AGENT_TARGETS[agent], argv[4]).mkdir()


def test_home_scope_adds_scope_user_and_runs_gh_with_home(
    tmp: LocalPath, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.undo()  # drop conftest's --from-local routing
    runner = FakeRunner()
    assert GhSkillEngine(runner).install("o/r", "alpha", Scope.home({"HOME": str(tmp)})) == "alpha"
    assert runner.calls == [
        (["gh", "skill", "install", "o/r", "alpha", "--agent", agent, "--scope", "user"],
         tmp, {"HOME": str(tmp)})
        for agent in ("universal", "claude-code")
    ]


def test_project_scope_argv_and_env_are_unchanged(
    tmp: LocalPath, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.undo()  # drop conftest's --from-local routing
    runner = FakeRunner()
    GhSkillEngine(runner).install("o/r", "alpha", Scope.project(tmp))
    assert runner.calls == [
        (["gh", "skill", "install", "o/r", "alpha", "--agent", agent], tmp, {})
        for agent in ("universal", "claude-code")
    ]


def test_engine_satisfies_protocol() -> None:
    engine: SkillsEngine = GhSkillEngine()
    assert engine is not None


# --- install through real gh (conftest.real_gh: fixture dir, --from-local) ---


def test_install_puts_the_skill_in_both_roots(
    real_gh: GhSkillEngine, project: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    assert real_gh.install(FIXTURE_REPO, "alpha", Scope.project(project)) == "alpha"
    out = capfd.readouterr().out
    assert re.findall(r"(?m)^Installed alpha \(from (.*)\) in (\S+)$", out) == [
        (str(FIXTURE_DIR), ".agents/skills"),
        (str(FIXTURE_DIR), ".claude/skills"),
    ]
    assert project_files(project) == [
        ".agents/skills/alpha/SKILL.md", ".claude/skills/alpha/SKILL.md",
    ]
    for root in SKILL_ROOTS:
        text = Path(project.join(*root, "alpha", "SKILL.md")).read_text()
        assert re.search(r"(?m)^name: alpha$", text)
        assert re.search(r"(?m)^description: Test fixture skill alpha for agent-profile\.$", text)


def test_unknown_skill_fails_on_the_first_agent_and_names_the_source(
    real_gh: GhSkillEngine, project: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(EngineError) as excinfo:
        real_gh.install(FIXTURE_REPO, "typo", Scope.project(project))
    assert re.fullmatch(
        rf"{FIXTURE_REPO}@typo: gh skill install {re.escape(str(FIXTURE_DIR))} typo "
        r"--from-local --agent universal failed with exit code 1",
        str(excinfo.value),
    )
    captured = capfd.readouterr()
    assert re.search(r'skill "typo" not found in local directory', captured.out + captured.err)
    assert not re.search(r"claude-code|\.claude/skills", captured.out + captured.err)
    assert project_files(project) == []


def test_runner_maps_a_non_zero_exit_to_engine_error(tmp: LocalPath) -> None:
    with pytest.raises(EngineError) as excinfo:
        plumbum_runner(["false"], tmp, {})
    assert str(excinfo.value) == "false failed with exit code 1"


def test_runner_maps_a_missing_command_to_engine_error(tmp: LocalPath) -> None:
    with pytest.raises(EngineError) as excinfo:
        plumbum_runner(["no-such-command-agent-profile"], tmp, {})
    assert str(excinfo.value) == "no-such-command-agent-profile not found on PATH"


def test_missing_gh_is_an_engine_error_with_install_hint(tmp: LocalPath) -> None:
    # Real runner, PATH without gh: must be EngineError (exit 2), not a traceback.
    with local.env(PATH=str(tmp)):
        with pytest.raises(EngineError) as excinfo:
            GhSkillEngine().install(FIXTURE_REPO, "skill", Scope.project(tmp))
    assert str(excinfo.value) == (
        f"{FIXTURE_REPO}@skill: gh not found on PATH; "
        "install the GitHub CLI (a version with `gh skill`)"
    )


# --- plumbum_runner ----------------------------------------------------------


@pytest.fixture
def open_stdin() -> Iterator[None]:
    """Point fd 0 at a pipe whose write end stays open, so anything reading the
    inherited stdin blocks (as it would on an interactive terminal)."""
    r, w = os.pipe()
    saved = os.dup(0)
    os.dup2(r, 0)
    try:
        yield
    finally:
        os.close(w)  # unblock a reader that is still waiting
        os.dup2(saved, 0)
        os.close(saved)
        os.close(r)


@pytest.mark.usefixtures("open_stdin")
def test_runner_closes_stdin(tmp: LocalPath) -> None:
    # `gh skill install` prompts when stdin is open; the runner must not let it.
    done = threading.Event()

    def run() -> None:
        plumbum_runner(["cat"], tmp, {})
        done.set()

    threading.Thread(target=run, daemon=True).start()
    assert done.wait(timeout=5), "cat read the inherited stdin and hung"
