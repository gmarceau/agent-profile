"""`agent-profile <set>` and `agent-profile off`.

Everything that can fail cheaply (profile parsing, skill and rule conflicts) is
checked before the project is touched. Once work starts, activation stops at
the first failure, and the state file is written in a `finally`, so it always
lists everything installed, even after a failure; `off` relies on that.
"""

import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass

from plumbum import LocalPath

from agent_profile.engine import SKILL_ROOTS
from agent_profile.errors import CLIError, EngineError, SyncError
from agent_profile.profile import Profile, load_profile
from agent_profile.scope import Scope
from agent_profile.state import Pin, ProfileState, load_state, save_state


def _copy_file(src: LocalPath, dst: LocalPath) -> None:
    shutil.copyfile(src, dst)


def _lexists(path: LocalPath) -> bool:
    """Whether the path is there at all — a real file or a dangling symlink.
    exists() follows links and plumbum has no lexists; the pre-install checks
    must refuse a broken symlink instead of copying through it to whatever
    it points at (possibly outside the scope)."""
    return path.exists() or path.is_symlink()


def _rel(scope: Scope, path: LocalPath) -> str:
    """Path recorded or shown relative to the scope root. plumbum's
    relative_to never raises, so a path outside the root yields `../x`
    instead of an error; refuse it here, where the only backstop would
    otherwise be the save-time ProjectPath check, after the install."""
    if not path.is_relative_to(scope.root):
        raise CLIError(f"{path} is not under the scope root {scope.root}")
    return str(path.relative_to(scope.root))


def _home_duplicates(scope: Scope, skills: list[str]) -> list[str]:
    """One line per skill of a project set already installed in the user's home,
    from a home set or by hand: agents would see it twice. A project rooted at
    $HOME is skipped; its own skill dirs are the ordinary conflict check's."""
    home = scope.user_home
    if home is None or os.path.realpath(home) == os.path.realpath(scope.root):
        return []
    lines = []
    for skill in skills:
        found = [
            "~/" + "/".join((*parts, skill))
            for parts in SKILL_ROOTS
            if _lexists(home.join(*parts, skill))
        ]
        if found:
            lines.append(
                f"skill {skill} is already installed in your home ({', '.join(found)}); "
                "remove it from one of the sets"
            )
    return lines


@dataclass(frozen=True)
class Activation:
    state: ProfileState


def _rule_targets(
    scope: Scope, home: LocalPath, name: str
) -> list[tuple[LocalPath, LocalPath]]:
    """(source, target) pairs for set `name`'s rules, sources sorted by name.

    Sources live under home/rules/NAME; targets go to the scope's rules dir.
    Empty if the set defines no rules.
    """
    rules_src = home / "rules" / name
    if not rules_src.is_dir():
        return []
    return [(src, scope.rules_dir / src.name) for src in sorted(rules_src.glob("*.md"))]


def _check_no_conflicts(
    scope: Scope, skills: list[str], targets: list[tuple[LocalPath, LocalPath]]
) -> None:
    """Refuse, in one error and before anything is installed: every skill dir
    or rule file that already exists in the scope, plus skills that exist in
    the user's home. gh skill refuses an existing skill too, but only one at
    a time and after earlier skills were already installed."""
    skill_dsts = [scope.root.join(*parts, skill) for skill in skills for parts in SKILL_ROOTS]
    conflicts = [_rel(scope, dst) for dst in skill_dsts if _lexists(dst)]
    conflicts += [_rel(scope, dst) for _, dst in targets if _lexists(dst)]
    problems = (
        ["refusing to overwrite files agent-profile does not own:"]
        + [f"  {c}" for c in conflicts]
        if conflicts
        else []
    )
    problems += _home_duplicates(scope, skills)
    if problems:
        raise SyncError("\n".join(problems))


def _install_skills(
    scope: Scope,
    profile: Profile,
    install: Callable[[str, str, Scope, str | None], str],
    installed: list[str],
) -> None:
    """Install the set's entries with `gh skill install`, appending the relative
    path of every directory that exists after each install to `installed` —
    also after a failure, so the state file the caller saves lists them for
    `off`."""
    for entry in profile.entries:
        copies = [scope.root.join(*parts, entry.dir_name) for parts in SKILL_ROOTS]
        try:
            install(entry.repo, entry.skill, scope, entry.ref)
        except EngineError as e:
            raise SyncError(
                f"installing {entry.source!r} (line {entry.line}) failed: {e}\n"
                "run `agent-profile off` to remove what was installed"
            ) from e
        finally:
            # The conflict check proved none of these existed, so whatever
            # is there now (even a partial copy from a failed install) is ours.
            installed += [_rel(scope, c) for c in copies if c.exists()]


def _install_rules(
    scope: Scope, targets: list[tuple[LocalPath, LocalPath]], installed: list[str]
) -> None:
    """Create the scope's rules dir (if there are rules) and copy each rule
    file into it, appending each target to `installed` once it has landed."""
    if targets:
        scope.rules_dir.mkdir()
    for src, dst in targets:
        _copy_file(src, dst)
        installed.append(_rel(scope, dst))


def apply_profile(
    scope: Scope, home: LocalPath, name: str, install: Callable[[str, str, Scope, str | None], str]
) -> Activation | None:
    """Activate set `name`, first switching off any other active set.

    Returns None, touching nothing, if `name` is already active.
    """
    active = load_state(scope)
    if active is not None and active.profile == name:
        return None
    profile = load_profile(home, name)  # before switching anything off
    if active is not None:
        revert_profile(scope, active)

    targets = _rule_targets(scope, home, name)
    # The checks and pins key on the dir a token installs into: gh resolves the
    # skill argument, and the profile's token may name it by path too.
    _check_no_conflicts(scope, [entry.dir_name for entry in profile.entries], targets)

    installed: list[str] = []
    pins = tuple(
        Pin(skill=entry.dir_name, ref=entry.ref)
        for entry in profile.entries
        if entry.ref is not None
    )
    try:
        _install_skills(scope, profile, install, installed)
        _install_rules(scope, targets, installed)
    except OSError as e:
        raise CLIError(
            f"activation failed: {e}\nrun `agent-profile off` to remove what was installed"
        ) from e
    finally:
        state = ProfileState(profile=name, installed=tuple(installed), pins=pins)
        # sys.exc_info inside the nested except would report the save's own
        # OSError, so the in-flight check has to happen before the save.
        in_flight = sys.exc_info()[0]  # an error unwinding through here, else None
        try:
            save_state(scope, state)
        except OSError as e:
            if in_flight is not None:
                # The in-flight error is what the user must see; a save failure
                # here only shrinks what `off` will find to clean up.
                print(
                    f"agent-profile: warning: could not save state: {e}\n"
                    "off may not clean everything",
                    file=sys.stderr,
                )
            else:
                raise CLIError(
                    f"could not save {scope.state_file}: {e.strerror or e}\n"
                    "the profile's files are installed but not recorded, so `off` will"
                    " not remove them; fix the cause and remove them by hand"
                ) from e
    return Activation(state=state)


def _remove(path: LocalPath) -> None:
    p = str(path)
    if os.path.isdir(p) and not os.path.islink(p):
        shutil.rmtree(p)
    elif os.path.lexists(p):
        os.unlink(p)


def revert_profile(scope: Scope, state: ProfileState) -> None:
    """Delete what `state` lists, then the scope's cleanup dirs left empty.

    The state file goes last, so after a failure a re-run resumes.
    """
    try:
        for rel in state.installed:
            _remove(scope.root / rel)
        for rel in scope.cleanup_dirs:
            d = scope.root / rel
            if d.is_dir() and not d.list():
                d.delete()
        scope.state_file.delete()
    except OSError as e:
        raise CLIError(
            f"could not remove {e.filename or scope.root}: {e.strerror or e}\n"
            f"{scope.state_file} is kept; fix the cause and re-run `agent-profile off`"
        ) from e
