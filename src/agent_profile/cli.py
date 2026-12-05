import sys
from collections.abc import Sequence

from plumbum import LocalPath, cli, local

from agent_profile.apply import apply_profile, revert_profile
from agent_profile.engine import SKILL_ROOTS, install, skill_of
from agent_profile.engine import update as gh_update
from agent_profile.errors import CLIError
from agent_profile.scope import Scope, profile_home, project_root
from agent_profile.state import ProfileState, load_state
from agent_profile.update import update_profile


class AgentProfile(cli.Application):
    """Switch the active set of agent skills and rules in a project.

    A bare `agent-profile` shows the active set, like `status`;
    `agent-profile <set>` activates a set; see the sub-commands below.
    """

    PROGNAME = "agent-profile"
    VERSION = "0.1.0"

    _project = cli.SwitchAttr(
        ["-C", "--project"],
        cli.ExistingDirectory,
        argname="path",
        excludes=["-g"],
        help="Directory inside the project; the project is its git repo's root, as for"
        " gh, else the directory itself",
    )

    @property
    def project(self) -> LocalPath:
        return project_root(self._project if self._project is not None else local.cwd.getpath())

    _global = cli.Flag(
        ["-g", "--global"],
        excludes=["-C"],
        help="Operate on the home dir ($HOME) instead of a project",
    )

    @property
    def scope(self) -> Scope:
        if self._global:
            return Scope.home(local.path("~"))
        return Scope.project(self.project, user_home=local.path("~"))

    @cli.positional(None)
    def main(self, profile: str | None = None) -> None:
        """The name of the profile set to activate."""
        if self.nested_command:
            return
        if not profile:
            _show_status(self.scope)
            return
        scope = self.scope
        active = load_state(scope)
        activation = apply_profile(scope, profile_home(), profile, install)
        if activation is None:
            print(f"profile {profile} is already active in {scope.root}")
            return
        if active is not None:
            print(f"removed profile {active.profile} from {scope.root}")
        state = activation.state
        print(f"activated profile {state.profile} in {scope.root}")
        _print_state(state)


def _installed_line(path: str, pins: dict[str, str]) -> str:
    """`installed:` listing entry: the relative path, with each skill dir whose
    skill the profile pinned annotated with its ref (rule files are never)."""
    skill = skill_of(path)
    ref = pins.get(skill) if skill is not None else None
    return f"  {path}" if ref is None else f"  {path} (pinned to {ref})"


def _print_state(state: ProfileState) -> None:
    pins = {pin.skill: pin.ref for pin in state.pins}
    print("installed:" + "".join(f"\n{_installed_line(path, pins)}" for path in state.installed))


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


@AgentProfile.subcommand("update")
class Update(cli.Application):
    """Sync the active set with its profile, then `gh skill update` its skills"""

    all = cli.Flag("--all", help="Update all skills without prompting")
    dry_run = cli.Flag("--dry-run", help="Report what would change without modifying files")
    force = cli.Flag("--force", help="Re-download even if already up to date")

    def main(self, *skills: str) -> int:
        """Without skill names, everything in the set; with names, only those skills."""
        scope = _root(self).scope
        if load_state(scope) is None:
            print("no profile active")
            return 0
        result = update_profile(scope, profile_home(), skills, self.dry_run, install)
        for line in result.lines:
            print(line)
        if not self.dry_run:
            print(f"updated profile {result.state.profile} in {scope.root}")
            _print_state(result.state)
        if not result.keep:
            return 0
        flags = [("--all", self.all), ("--dry-run", self.dry_run), ("--force", self.force)]
        # gh lists each installed copy on its own, one per skill dir; say so up
        # front so its counts read right. Flushed: gh writes to the terminal directly.
        count = len(result.keep)
        roots = " and ".join("/".join(parts) for parts in SKILL_ROOTS)
        print(
            f"checking {count} skill{'' if count == 1 else 's'} with gh skill update"
            f" (gh lists the copies in {roots} separately):",
            flush=True,
        )
        return gh_update(scope, result.keep, tuple(flag for flag, on in flags if on))


def run(argv: Sequence[str] | None = None) -> int:
    """Entry point: CLIError -> message on stderr, exit code 2."""
    try:
        _, retcode = AgentProfile.run(list(argv) if argv is not None else sys.argv, exit=False)
    except CLIError as e:
        print(f"agent-profile: {e}", file=sys.stderr)
        return 2
    return int(retcode or 0)
