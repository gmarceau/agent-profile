"""Where a set is installed: the root, how gh is told about it, and where
agent-profile keeps its own files there."""

from dataclasses import dataclass
from typing import Literal

from plumbum import LocalPath, local
from plumbum import CommandNotFound
from plumbum.commands import ProcessExecutionError

from agent_profile.engine import SKILL_ROOTS

STATE_FILE = ".agent-profile.json"

RULES_DIR = (".eca", "rules")

CLEANUP_DIRS = sorted(
    {
        "/".join(parts[:depth])
        for parts in (*SKILL_ROOTS, RULES_DIR)
        for depth in range(1, len(parts) + 1)
    },
    key=lambda d: (-d.count("/"), d),
)
"""Project dirs `off` removes when left empty, deepest first: .agents/skills, .agents, …"""


def project_root(directory: LocalPath) -> LocalPath:
    """The project gh skill's project scope means: the git toplevel containing
    `directory`, else `directory` itself (gh then installs in the cwd). Without
    git on PATH there is no repo to find, so it is the directory too."""
    directory = local.path(directory)  # str defaults become absolute LocalPaths
    try:
        top = local["git"]("-C", str(directory), "rev-parse", "--show-toplevel")
    except (ProcessExecutionError, CommandNotFound):
        return directory
    return local.path(top.strip())


@dataclass(frozen=True)
class Scope:
    root: LocalPath
    """Installed paths are recorded relative to this."""
    gh_scope: Literal["project", "user"]
    user_home: LocalPath | None = None
    """Project scope: the user's $HOME, whose installed skills a project set
    must not duplicate. None in home scope, or to skip that check."""

    @property
    def state_file(self) -> LocalPath:
        if self.gh_scope == "project":
            return self.root / STATE_FILE
        return self.root / ".config" / "agent-profile" / "state.json"

    @property
    def rules_dir(self) -> LocalPath:
        """Where ECA rule files are copied."""
        if self.gh_scope == "project":
            return self.root.join(*RULES_DIR)
        return self.root / ".config" / "eca" / "rules"

    @property
    def cleanup_dirs(self) -> tuple[str, ...]:
        """Root-relative dirs `off` removes when left empty, deepest first."""
        return tuple(CLEANUP_DIRS) if self.gh_scope == "project" else ()

    @classmethod
    def project(cls, root: LocalPath, user_home: LocalPath | None = None) -> "Scope":
        return cls(root=root, gh_scope="project", user_home=user_home)

    @classmethod
    def home(cls, root: LocalPath) -> "Scope":
        """`root` ($HOME), gh --scope user; the state file and ECA's global
        rules dir sit under the root's `.config`, as ECA itself finds them.

        `off` never prunes directories in ~: it deletes only the paths it
        recorded.
        """
        return cls(root=root, gh_scope="user")
