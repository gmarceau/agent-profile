"""Where a set is installed: the root, how gh is told about it, and where
agent-profile keeps its own files there."""

from dataclasses import dataclass
from typing import Literal

from plumbum import LocalPath, local
from plumbum import CommandNotFound
from plumbum.commands import ProcessExecutionError

from agent_profile.engine import SKILL_ROOTS

STATE_FILE = ".agent-profile.json"
"""The project state file, at the scope root. The home scope keeps `state.json`
inside CONFIG_DIR instead: same role, different name (deliberate; README's
scope table)."""

RULES_DIR = LocalPath(".eca") / "rules"
"""ECA's rules dir under a project root, as a relative fragment joined onto
the scope root (root / RULES_DIR). The home scope nests it under .config with
a dotless eca instead (see HOME_RULES_DIR)."""

CONFIG_DIR = LocalPath(".config") / "agent-profile"
"""agent-profile's own config dir under $HOME: profiles/, rules/, and under it
the home-scope state file. profile_home() resolves it against the current env."""

HOME_RULES_DIR = LocalPath(".config") / "eca" / "rules"
"""ECA's rules dir under $HOME. Rules are the one payload that only ECA reads:
skills go into the SKILL_ROOTS dirs gh skill installs for every supported
harness, in both scopes. Diverges from RULES_DIR on purpose: under .config the
dir is dotless (`eca`, not `.eca`)."""

CLEANUP_DIRS = sorted(
    {
        "/".join(parts[:depth])
        for parts in (*SKILL_ROOTS, tuple(str(RULES_DIR).split("/")))
        for depth in range(1, len(parts) + 1)
    },
    key=lambda d: (-d.count("/"), d),
)
"""Project dirs `off` removes when left empty, deepest first: .agents/skills, .agents, …"""


def profile_home() -> LocalPath:
    """agent-profile's own dir under ~ (profiles/ and rules/, i.e. CONFIG_DIR);
    built per call, so the ~ expands against local.env["HOME"] at invocation."""
    return local.path("~") / CONFIG_DIR


def project_root(directory: LocalPath) -> LocalPath:
    """The project gh skill's project scope means: the git toplevel containing
    `directory`, else `directory` itself (gh then installs in the cwd). Without
    git on PATH there is no repo to find, so it is the directory too."""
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
        return self.root / CONFIG_DIR / "state.json"

    @property
    def rules_dir(self) -> LocalPath:
        """Where ECA rule files are copied."""
        if self.gh_scope == "project":
            return self.root / RULES_DIR
        return self.root / HOME_RULES_DIR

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
