"""Seam around `gh skill install`, so tests never hit gh or the network."""

import subprocess
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Protocol

from plumbum import LocalPath, local
from plumbum.commands.processes import CommandNotFound, ProcessExecutionError

from agent_profile.errors import EngineError

if TYPE_CHECKING:
    from agent_profile.scope import Scope

Runner = Callable[[Sequence[str], LocalPath, Mapping[str, str]], None]


class SkillsEngine(Protocol):
    def install(self, repo: str, skill: str, scope: "Scope") -> str:
        """Install `skill` from GitHub `repo` into `scope`; return its dir name."""
        ...


def plumbum_runner(argv: Sequence[str], cwd: LocalPath, env: Mapping[str, str]) -> None:
    """Run with stdout/stderr on the terminal so the user sees the tool's output,
    but stdin closed: `gh skill install` prompts when it can read stdin."""
    try:
        cmd = local[argv[0]][tuple(argv[1:])].with_cwd(cwd).with_env(**env)
    except CommandNotFound as e:
        raise EngineError(f"{argv[0]} not found on PATH") from e
    try:
        cmd(stdin=subprocess.DEVNULL, stdout=None, stderr=None)
    except ProcessExecutionError as e:
        raise EngineError(f"{' '.join(argv)} failed with exit code {e.retcode}") from e


AGENT_TARGETS: Mapping[str, tuple[str, str]] = {
    # `gh skill install --agent` value -> project skill dir it installs into.
    "universal": (".agents", "skills"),  # read by ECA, Codex and OpenCode
    "claude-code": (".claude", "skills"),  # Claude Code reads only this one
}

SKILL_ROOTS: tuple[tuple[str, str], ...] = tuple(AGENT_TARGETS.values())


class GhSkillEngine:
    """Installs through `gh skill install` (preview), one call per agent in
    AGENT_TARGETS. Project scope runs in the project (gh installs at the
    enclosing git repo's root); home scope passes --scope user and HOME set to
    the scope root, so gh installs exactly where the scope says."""

    def __init__(self, runner: Runner = plumbum_runner) -> None:
        self.runner = runner

    def commands(self, repo: str, skill: str, scope: "Scope") -> list[list[str]]:
        # gh's default scope is project, so it is only spelled out for user.
        extra = ["--scope", "user"] if scope.gh_scope == "user" else []
        return [
            ["gh", "skill", "install", repo, skill, "--agent", agent, *extra]
            for agent in AGENT_TARGETS
        ]

    def install(self, repo: str, skill: str, scope: "Scope") -> str:
        cwd = scope.root
        env = {"HOME": str(scope.root)} if scope.gh_scope == "user" else {}
        for argv in self.commands(repo, skill, scope):
            try:
                self.runner(argv, cwd, env)
            except EngineError as e:
                hint = (
                    "; install the GitHub CLI (a version with `gh skill`)"
                    if isinstance(e.__cause__, CommandNotFound)
                    else ""
                )
                raise EngineError(f"{repo}@{skill}: {e}{hint}") from e
        missing = [
            "/".join(parts) for parts in SKILL_ROOTS if not cwd.join(*parts, skill).exists()
        ]
        if missing:
            raise EngineError(
                f"{repo}@{skill} did not install {skill} into {', '.join(missing)} "
                "(see output above)"
            )
        return skill
