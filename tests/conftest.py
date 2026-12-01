import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from plumbum import LocalPath, local

from agent_profile import engine as engine_module
from agent_profile.engine import install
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


@pytest.fixture
def fake_home(tmp: LocalPath) -> Iterator[LocalPath]:
    """HOME = tmp/fakehome for the CLI (profiles are read through local.path's
    expansion of `~`); the home scope's own files land in fakehome/.config."""
    fake = tmp / "fakehome"
    fake.mkdir()
    with local.env(HOME=str(fake)):
        yield fake


@pytest.fixture(autouse=True)
def real_gh(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Callable[[str, str, Scope, str | None], str]:
    """Sandbox for every non-live test: the CLI runs the real `install`, with
    FIXTURE_REPO served from FIXTURE_DIR via --from-local (offline, fast). Any
    other repo fails the test instead of reaching the network. Live tests get
    the untouched engine."""
    if request.node.get_closest_marker("live"):
        return install

    real_home = os.path.expanduser("~")

    def routed_commands(
        repo: str, skill: str, scope: Scope, ref: str | None = None
    ) -> list[list[str]]:
        assert repo == FIXTURE_REPO, f"sandboxed tests may only use {FIXTURE_REPO}, got {repo}"
        # Home scope must use a fake HOME (the engine hands gh HOME=scope.root).
        assert str(scope.root) != real_home, "sandboxed tests must not install into the real ~"
        # gh refuses --pin together with --from-local, so no pin reaches its
        # local here; installs with a ref are exercised live.
        assert ref is None, (
            f"cannot pin {ref!r} in the sandbox: gh refuses --pin with --from-local"
        )
        return [
            [*argv[:3], str(FIXTURE_DIR), skill, "--from-local", *argv[5:]]
            for argv in real_commands(repo, skill, scope, ref)
        ]

    real_commands = engine_module.commands
    monkeypatch.setattr(engine_module, "commands", routed_commands)
    return install
