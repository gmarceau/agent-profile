"""Profile definitions: `<home>/profiles/<set>.profile`.

One GitHub `owner/repo@skill` per line, optionally pinned to a git ref as
`owner/repo@skill#ref` (passed to gh as `--pin`). The skill part carries
whatever gh's own skill argument accepts: a name, a namespaced `author/name`,
or an in-repo path inside `owner/repo`. `#` starts a comment at the
beginning of a line or after whitespace; `owner/repo#dev` (no `@skill`) is
neither a pin nor a comment, so it is rejected instead of silently dropped.
"""

import re
from pathlib import Path

from plumbum import LocalPath
from pydantic import BaseModel, ConfigDict, Field

from agent_profile.errors import ConfigError

_NAME = r"[\w.-]+"
_SKILL = r"[\w./-]+"
"""The skill part: whatever `gh skill install` accepts as its skill argument -
a name, a namespaced `author/name`, or an in-repo path (it may contain `/`).
No `@` or `#` (those separate the repo and the ref); anything gh itself
cannot resolve fails the install loudly."""
_REF = r"[A-Za-z0-9._/][-A-Za-z0-9._/]*"
"""Charset for a gh --pin ref: [A-Za-z0-9._/-] without a leading '-'."""
SOURCE = re.compile(
    rf"(?P<repo>[A-Za-z0-9][\w.-]*/{_NAME})@(?P<skill>{_SKILL})(?:#(?P<ref>{_REF}))?"
)
"""GitHub `owner/repo@skill`, optionally pinned to a git ref by a `#ref`
glued onto the skill: naming the skill lets activation check for collisions
before installing."""
EXPECTED = (
    "owner/repo@skill or owner/repo@skill#ref "
    "(skill: a name, namespaced author/name, or an in-repo path; one per line)"
)
SET_NAME = re.compile(r"[A-Za-z0-9][\w-]*")
_COMMENT = re.compile(r"(^|\s)#.*$")


class ProfileEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    line: int = Field(ge=1)
    repo: str = Field(min_length=1)
    skill: str = Field(min_length=1)
    ref: str | None = Field(default=None, min_length=1)
    """Optional git ref pinning the skill, passed to gh as `--pin`; gh resolves
    a git tag, a commit SHA or a branch name."""

    @property
    def dir_name(self) -> str:
        """The directory gh installs this entry's skill into: it is named after
        SKILL.md's frontmatter `name`, which profiles keep equal to the in-repo
        skill dir (see README); a `.../SKILL.md` path targets its enclosing
        dir. Same rule engine.install applies to verify the install."""
        parts = self.skill.split("/")
        return parts[-2] if len(parts) > 1 and parts[-1] == "SKILL.md" else parts[-1]

    @property
    def source(self) -> str:
        tail = "" if self.ref is None else f"#{self.ref}"
        return f"{self.repo}@{self.skill}{tail}"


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
        entry = ProfileEntry(
            line=number, repo=match["repo"], skill=match["skill"], ref=match["ref"]
        )
        if entry.dir_name in seen:
            # Both would install into the same <root>/<dir_name> dir.
            raise ConfigError(
                f"{where}: line {number}: skill {entry.dir_name!r} is already listed "
                f"on line {seen[entry.dir_name]}"
            )
        seen[entry.dir_name] = number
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
