"""The per-scope state file: a record of exactly what agent-profile installed.

`off` deletes only what is listed here, so every path is validated to stay
inside the scope root (the project, or ~).
"""

import json
import os
import tempfile
from contextlib import suppress
from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from agent_profile.errors import StateError
from agent_profile.scope import STATE_FILE, Scope

__all__ = ["STATE_FILE", "ProfileState", "load_state", "save_state"]
VERSION: Literal[4] = 4


def _inside_project(value: str) -> str:
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or ".." in path.parts:
        raise ValueError(f"must be a relative path inside the scope root: {value!r}")
    return value


ProjectPath = Annotated[str, AfterValidator(_inside_project)]


class ProfileState(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[4] = VERSION
    profile: str = Field(min_length=1)
    installed: tuple[ProjectPath, ...] = ()
    """Every skill dir copy and rule file agent-profile installed, relative to the scope root."""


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
    payload = (state.model_dump_json(indent=2) + "\n").encode("utf-8")
    fd, tmp = tempfile.mkstemp(dir=str(dirname), prefix=STATE_FILE, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
        os.replace(tmp, str(scope.state_file))
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp)
        raise
