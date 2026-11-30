import sys
from collections.abc import Callable, Sequence

from plumbum import LocalPath, cli, local

from agent_profile.apply import apply_profile, revert_profile
from agent_profile.engine import install
from agent_profile.errors import CLIError
from agent_profile.profile import default_home
from agent_profile.scope import Scope, project_root
from agent_profile.state import ProfileState, load_state


class AgentProfile(cli.Application):
    """Switch the active set of agent skills and rules in a project.

    A bare `agent-profile` shows the active set, like `status`;
    `agent-profile <set>` activates a set; see the sub-commands below.
    """

    PROGNAME = "agent-profile"
    VERSION = "0.1.0"

    engine: Callable[[str, str, Scope], str] = staticmethod(install)
    """Class attribute so tests can swap in a fake; staticmethod keeps the
    plain function (plumbum Applications bind function attributes as methods)."""

    _project: LocalPath | None = None

    @cli.switch(["-C", "--project"], cli.ExistingDirectory)
    def set_project(self, path: LocalPath) -> None:
        """Directory inside the project (default: current directory); the
        project is its git repo's root, as for gh, else the directory itself"""
        self._project = local.path(path)

    @property
    def project(self) -> LocalPath:
        return project_root(self._project if self._project is not None else local.cwd.getpath())

    _global = cli.Flag(["-g", "--global"], help="Operate on the home dir ($HOME) instead of a project")

    @property
    def scope(self) -> Scope:
        if self._global and self._project is not None:
            raise CLIError("-g and -C are mutually exclusive")
        if self._global:
            return Scope.home(local.env.getdict())
        return Scope.project(self.project, user_home=local.path(local.env["HOME"]))

    _home: LocalPath | None = None

    @cli.switch(["--home"], cli.ExistingDirectory)
    def set_home(self, path: LocalPath) -> None:
        """Directory holding profiles/ and rules/ (default: $XDG_CONFIG_HOME/agent-profile)"""
        self._home = local.path(path)

    @property
    def home(self) -> LocalPath:
        return self._home if self._home is not None else default_home(dict(local.env))

    def main(self, *args: str) -> int | None:
        if self.nested_command:
            return None
        if len(args) > 1:
            raise CLIError(f"expected one profile name, got {len(args)}: {' '.join(args)}")
        if not args:
            # A bare invocation shows the status of the scope it runs in.
            return _show_status(self.scope)
        name, scope = args[0], self.scope
        active = load_state(scope)
        activation = apply_profile(scope, self.home, name, self.engine)
        if activation is None:
            print(f"profile {name} is already active in {scope.root}")
            return 0
        if active is not None:
            print(f"removed profile {active.profile} from {scope.root}")
        state = activation.state
        print(f"activated profile {state.profile} in {scope.root}")
        _print_state(state)
        return 0


def _print_state(state: ProfileState) -> None:
    print("installed:" + "".join(f"\n  {p}" for p in state.installed))


def _root(sub: cli.Application) -> AgentProfile:
    parent = sub.parent
    assert isinstance(parent, AgentProfile), "subcommands run under AgentProfile"
    return parent


def _show_status(scope: Scope) -> int:
    state = load_state(scope)
    if state is None:
        print("no profile active")
        return 0
    print(f"active profile: {state.profile}")
    _print_state(state)
    return 0


@AgentProfile.subcommand("status")
class Status(cli.Application):
    """Show the active profile and what it installed"""

    def main(self) -> int:
        return _show_status(_root(self).scope)


@AgentProfile.subcommand("off")
class Off(cli.Application):
    """Remove exactly what the active profile installed"""

    def main(self) -> int:
        scope = _root(self).scope
        state = load_state(scope)
        if state is None:
            print("no profile active")
            return 0
        revert_profile(scope, state)
        print(f"removed profile {state.profile} from {scope.root}")
        return 0


def run(argv: Sequence[str] | None = None) -> int:
    """Entry point: CLIError -> message on stderr, exit code 2."""
    try:
        _, retcode = AgentProfile.run(list(argv) if argv is not None else sys.argv, exit=False)
    except CLIError as e:
        print(f"agent-profile: {e}", file=sys.stderr)
        return 2
    return int(retcode or 0)
