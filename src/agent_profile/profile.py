"""Profile definitions: `<home>/profiles/<set>.profile`.

One GitHub `owner/repo@skill` per line. `#` starts a comment at the beginning of a
line or after whitespace; `owner/repo#dev` is a (rejected) git ref, not a
comment, so it is never silently dropped.
"""

import re
from pathlib import Path

from plumbum import LocalPath
from pydantic import BaseModel, ConfigDict, Field

from agent_profile.errors import ConfigError

_NAME = r"[\w.-]+"
SOURCE = re.compile(rf"(?P<repo>[A-Za-z0-9][\w.-]*/{_NAME})@(?P<skill>{_NAME})")
"""GitHub `owner/repo@skill` only: naming the skill lets activation check for
collisions before installing. No `#ref` / pinned version support yet."""
EXPECTED = "owner/repo@skill (one GitHub skill per line; git refs like #branch are not supported)"
SET_NAME = re.compile(r"[A-Za-z0-9][\w-]*")
_COMMENT = re.compile(r"(^|\s)#.*$")

PROFILE_HOME = "~/.config/agent-profile"
"""The directory holding `profiles/` and `rules/`; `~` is the invoking user's
home, expanded against the current env when turned into a `LocalPath`."""


class ProfileEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    line: int = Field(ge=1)
    repo: str = Field(min_length=1)
    skill: str = Field(min_length=1)

    @property
    def source(self) -> str:
        return f"{self.repo}@{self.skill}"


class Profile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1)
    entries: tuple[ProfileEntry, ...] = Field(min_length=1)


def parse_profile(name: str, text: str, origin: str | None = None) -> Profile:
    where = origin or f"profile {name!r}"
    entries: list[ProfileEntry] = []
    seen: dict[str, int] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        source = _COMMENT.sub("", raw).strip()
        if not source:
            continue
        match = SOURCE.fullmatch(source)
        if match is None:
            raise ConfigError(
                f"{where}: line {number}: unsupported source {source!r}\n"
                f"  expected {EXPECTED}"
            )
        entry = ProfileEntry(line=number, repo=match["repo"], skill=match["skill"])
        if entry.skill in seen:
            # Both would install into the same <root>/<skill> dir.
            raise ConfigError(
                f"{where}: line {number}: skill {entry.skill!r} is already listed "
                f"on line {seen[entry.skill]}"
            )
        seen[entry.skill] = number
        entries.append(entry)
    if not entries:
        raise ConfigError(f"{where}: no sources; a profile must list at least one")
    return Profile(name=name, entries=tuple(entries))


def available_sets(home: LocalPath) -> list[str]:
    profiles = home / "profiles"
    if not profiles.exists():
        return []
    return sorted(p.stem for p in profiles.glob("*.profile"))


def load_profile(home: LocalPath, name: str) -> Profile:
    path = home / "profiles" / f"{name}.profile"
    if not SET_NAME.fullmatch(name) or not path.is_file():
        sets = ", ".join(available_sets(home))
        if not sets:
            raise ConfigError(
                f"no profile sets in {home / 'profiles'}\n"
                f"  create {home / 'profiles'}/<set>.profile (one owner/repo@skill per line)"
            )
        raise ConfigError(
            f"unknown profile {name!r} in {home / 'profiles'}\n  available: {sets}"
        )
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        # Unreadable (permissions) or undecodable (bad UTF-8); cli.run only
        # reports CLIError, so it must not escape as a traceback.
        raise ConfigError(
            f"cannot read profile {name!r} from {path}: "
            f"{getattr(e, 'strerror', None) or e}"
        ) from e
    return parse_profile(name, text, origin=str(path))
