import os
from pathlib import Path

import pytest
from plumbum import LocalPath, local

from agent_profile.cli import AgentProfile
from agent_profile.engine import GhSkillEngine
from agent_profile.scope import Scope

FIXTURE_REPO = "fixture/skills"
"""The one repo name sandboxed tests may use in profiles."""

FIXTURE_DIR = local.path(__file__).dirname / "fixtures"
"""Local stand-in for FIXTURE_REPO: skills/{alpha,beta,gamma}/SKILL.md."""


@pytest.fixture
def tmp(tmp_path: Path) -> LocalPath:
    return local.path(str(tmp_path))


@pytest.fixture
def project(tmp: LocalPath) -> LocalPath:
    """A fresh git repo: gh installs at the enclosing repo's root, so this
    keeps every install inside the sandbox."""
    project = tmp / "project"
    project.mkdir()
    local["git"]("init", "-q", str(project))
    return project


def project_files(project: LocalPath) -> list[str]:
    """Every file under `project` except .git, as sorted relative paths."""
    root = Path(project)
    return sorted(
        str(p.relative_to(root))
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.relative_to(root).parts
    )


@pytest.fixture(autouse=True)
def real_gh(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> GhSkillEngine:
    """Sandbox for every non-live test: the CLI runs the real GhSkillEngine and
    real `gh skill install`, with FIXTURE_REPO served from FIXTURE_DIR via
    --from-local (offline, fast). Any other repo fails the test instead of
    reaching the network. Live tests get the untouched engine."""
    if request.node.get_closest_marker("live"):
        return GhSkillEngine()

    real_home = os.path.expanduser("~")

    def commands(self: GhSkillEngine, repo: str, skill: str, scope: Scope) -> list[list[str]]:
        assert repo == FIXTURE_REPO, f"sandboxed tests may only use {FIXTURE_REPO}, got {repo}"
        # Home scope must use a fake HOME (the engine hands gh HOME=scope.root).
        assert str(scope.root) != real_home, "sandboxed tests must not install into the real ~"
        return [
            [*argv[:3], str(FIXTURE_DIR), skill, "--from-local", *argv[5:]]
            for argv in real_commands(self, repo, skill, scope)
        ]

    real_commands = GhSkillEngine.commands

    monkeypatch.setattr(GhSkillEngine, "commands", commands)
    engine = GhSkillEngine()
    monkeypatch.setattr(AgentProfile, "engine", engine)
    return engine
