"""The per-scope state file: a record of exactly what agent-profile installed.

`off` deletes only what is listed here, so every path is validated to stay
inside the scope root (the project, or ~). The pins of the profile that was
activated are recorded too (skill -> ref), so `status` can show them.
"""

import json
import os
from contextlib import suppress
from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from agent_profile.errors import StateError
from agent_profile.scope import STATE_FILE, Scope

__all__ = ["STATE_FILE", "Pin", "ProfileState", "load_state", "save_state"]
VERSION: Literal[5] = 5


def _inside_project(value: str) -> str:
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or ".." in path.parts:
        raise ValueError(f"must be a relative path inside the scope root: {value!r}")
    return value


ProjectPath = Annotated[str, AfterValidator(_inside_project)]


class Pin(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    skill: str = Field(min_length=1)
    ref: str = Field(min_length=1)
    """A profile entry activated pinned to git `ref`; unique per skill."""


class ProfileState(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[5] = VERSION
    profile: str = Field(min_length=1)
    installed: tuple[ProjectPath, ...] = ()
    """Every skill dir copy and rule file agent-profile installed, relative to the scope root."""
    pins: tuple[Pin, ...] = ()
    """The entries of the activated profile that carry a `#ref`, one per skill."""


def load_state(scope: Scope) -> ProfileState | None:
    path = scope.state_file
    if not path.exists():
        return None
    cleanup = f"\n  remove what it installed by hand, then delete {path}"
    try:
        data = json.loads(path.read(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise StateError(f"{path}: malformed state file: {e}{cleanup}") from e
    except OSError as e:
        raise StateError(f"{path}: unreadable state file: {e}{cleanup}") from e
    version = data.get("version") if isinstance(data, dict) else None
    if version != VERSION:
        raise StateError(
            f"{path}: unsupported state file version {version!r} (expected {VERSION}){cleanup}"
        )
    try:
        return ProfileState.model_validate(data)
    except ValidationError as e:
        raise StateError(f"{path}: malformed state file:\n{e}{cleanup}") from e


def save_state(scope: Scope, state: ProfileState) -> None:
    dirname = scope.state_file.dirname
    dirname.mkdir()
    tmp = dirname / (scope.state_file.name + ".tmp")
    try:
        tmp.write(state.model_dump_json(indent=2) + "\n", "utf-8")
        os.replace(tmp, scope.state_file)
    except BaseException:
        with suppress(OSError):
            os.unlink(str(tmp))
        raise
