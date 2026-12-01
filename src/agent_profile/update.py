"""`agent-profile update`: bring the active set in line with its profile file
and rules dir; the CLI then has `gh skill update` refresh the skills kept.

Like activation, the conflict checks run before anything is touched, and the
state file is saved in a `finally`, so it lists what is installed even after a
failure.
"""

import filecmp
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from plumbum import LocalPath

from agent_profile.apply import (
    _check_no_conflicts,
    _copy_file,
    _install_skills,
    _rel,
    _remove,
    _rule_targets,
)
from agent_profile.engine import SKILL_ROOTS
from agent_profile.errors import CLIError
from agent_profile.profile import Profile, load_profile
from agent_profile.scope import Scope
from agent_profile.state import Pin, ProfileState, load_state, save_state


@dataclass(frozen=True)
class Update:
    state: ProfileState
    keep: tuple[str, ...]
    """Installed skills left as they were: what `gh skill update` gets."""
    lines: tuple[str, ...]
    """One line per change made (or, in a dry run, planned)."""


def _skill_of(path: str) -> str | None:
    """The skill an installed path is the dir of, None for a rule file."""
    parts = tuple(path.split("/"))
    return parts[-1] if parts[:-1] in SKILL_ROOTS else None


def _skills(paths: Sequence[str]) -> list[str]:
    """The skills installed paths are dirs of, once each, in order."""
    return list(dict.fromkeys(s for s in map(_skill_of, paths) if s is not None))


def update_profile(
    scope: Scope,
    home: LocalPath,
    names: Sequence[str],
    dry_run: bool,
    install: Callable[[str, str, Scope, str | None], str],
) -> Update:
    """Install the skills added to the active set's profile, remove the ones
    dropped from it, reinstall the ones whose pin changed, and copy, add and
    remove rule files to match the set's rules dir. Skill `names` restrict all
    this to those skills, and then rules are left alone."""
    state = load_state(scope)
    if state is None:
        raise CLIError("no profile active")
    profile = load_profile(home, state.profile)
    entries = {entry.dir_name: entry for entry in profile.entries}
    skills = _skills(state.installed)
    pins = {pin.skill: pin.ref for pin in state.pins}

    unknown = [name for name in names if name not in entries and name not in skills]
    if unknown:
        raise CLIError(f"not in profile {state.profile}: {', '.join(unknown)}")

    def wanted(skill: str) -> bool:
        return not names or skill in names

    drop = [
        s for s in skills
        if wanted(s) and (s not in entries or entries[s].ref != pins.get(s))
    ]
    add = [
        e for e in profile.entries
        if wanted(e.dir_name) and (e.dir_name not in skills or e.dir_name in drop)
    ]
    keep = tuple(s for s in skills if wanted(s) and s not in drop)
    drop_paths = [p for p in state.installed if _skill_of(p) in drop]

    rule_paths = [p for p in state.installed if _skill_of(p) is None]
    targets = [] if names else _rule_targets(scope, home, state.profile)
    target_paths = [_rel(scope, dst) for _, dst in targets]
    drop_rules = [] if names else [p for p in rule_paths if p not in target_paths]
    copies = [
        (src, dst) for src, dst in targets
        if not dst.exists() or not filecmp.cmp(src, dst, shallow=False)
    ]

    _check_no_conflicts(
        scope,
        [e.dir_name for e in add if e.dir_name not in drop],
        [(src, dst) for src, dst in targets if _rel(scope, dst) not in rule_paths],
    )

    if dry_run:
        lines = (
            *(f"would remove {p}" for p in drop_paths),
            *(f"would install {e.source}" for e in add),
            *(f"would remove {p}" for p in drop_rules),
            *(f"would copy {_rel(scope, dst)}" for _, dst in copies),
        )
        return Update(state=state, keep=keep, lines=lines)

    installed = list(state.installed)
    done: list[str] = []
    added = {e.dir_name for e in add}
    try:
        for path in drop_paths:
            _remove(scope.root / path)
            installed.remove(path)
            done.append(f"removed {path}")
        if add:
            new: list[str] = []
            try:
                _install_skills(scope, Profile(name=profile.name, entries=tuple(add)), install, new)
            finally:
                installed += new
            done += [f"installed {e.source}" for e in add]
        for path in drop_rules:
            _remove(scope.root / path)
            installed.remove(path)
            done.append(f"removed {path}")
        if copies:
            scope.rules_dir.mkdir()
        for src, dst in copies:
            _copy_file(src, dst)
            path = _rel(scope, dst)
            if path not in installed:
                installed.append(path)
            done.append(f"copied {path}")
    except OSError as e:
        raise CLIError(f"update failed: {e}") from e
    finally:
        # A skill (re)installed now carries its entry's pin; the others keep theirs.
        refs = {s: entries[s].ref if s in added else pins.get(s) for s in _skills(installed)}
        new_state = ProfileState(
            profile=state.profile,
            installed=tuple(installed),
            pins=tuple(Pin(skill=s, ref=ref) for s, ref in refs.items() if ref is not None),
        )
        # sys.exc_info inside except would report the save's own OSError, so
        # the in-flight check has to happen before the save (as in apply).
        in_flight = sys.exc_info()[0]  # an error unwinding through here, else None
        try:
            save_state(scope, new_state)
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
                    f"the set's changes are applied but not recorded, so `off` "
                    "will not remove them; fix the cause and remove them by hand"
                ) from e
    return Update(state=new_state, keep=keep, lines=tuple(done))
