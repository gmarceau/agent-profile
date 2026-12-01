import json

import pytest
from plumbum import LocalPath

from agent_profile.errors import CLIError, StateError
from agent_profile.scope import Scope
from agent_profile.state import (
    STATE_FILE,
    Pin,
    ProfileState,
    load_state,
    save_state,
)


def _write(tmp: LocalPath, payload: object) -> None:
    (tmp / STATE_FILE).write(json.dumps(payload))


VALID = {
    "version": 5,
    "profile": "ambitious",
    "installed": [".agents/skills/react", ".claude/skills/react", ".eca/rules/tdd.md"],
    "pins": [{"skill": "react", "ref": "v1.2.0"}],
}


def test_no_state_file_means_no_profile(tmp: LocalPath) -> None:
    assert load_state(Scope.project(tmp)) is None


def test_loads_valid_state(tmp: LocalPath) -> None:
    _write(tmp, VALID)
    assert load_state(Scope.project(tmp)) == ProfileState(
        profile="ambitious",
        installed=(".agents/skills/react", ".claude/skills/react", ".eca/rules/tdd.md"),
        pins=(Pin(skill="react", ref="v1.2.0"),),
    )


def test_save_then_load_round_trips(tmp: LocalPath) -> None:
    state = ProfileState(
        profile="main",
        installed=(".agents/skills/a", ".claude/skills/a", ".eca/rules/b.md"),
        pins=(Pin(skill="a", ref="main"),),
    )
    save_state(Scope.project(tmp), state)
    assert json.loads((tmp / STATE_FILE).read())["version"] == 5
    assert load_state(Scope.project(tmp)) == state


def test_unpinned_activation_state_has_no_pins(tmp: LocalPath) -> None:
    state = ProfileState(profile="main", installed=(".agents/skills/a",))
    save_state(Scope.project(tmp), state)
    assert load_state(Scope.project(tmp)) == state
    assert json.loads((tmp / STATE_FILE).read())["pins"] == []


def test_save_then_load_round_trips_non_ascii_names(tmp: LocalPath) -> None:
    installed = (".agents/skills/café", ".claude/skills/日本語", ".eca/rules/naïve.md")
    state = ProfileState(profile="précis", installed=installed)
    save_state(Scope.project(tmp), state)
    raw = (tmp / STATE_FILE).read(mode="rb")
    assert raw == (state.model_dump_json(indent=2) + "\n").encode("utf-8")
    assert load_state(Scope.project(tmp)) == state


def test_save_writes_a_temp_file_then_replaces_it(tmp: LocalPath) -> None:
    state = ProfileState(profile="main", installed=(".agents/skills/a", ".eca/rules/b.md"))
    save_state(Scope.project(tmp), state)
    assert load_state(Scope.project(tmp)) == state
    assert sorted(f.name for f in tmp.list()) == [STATE_FILE]


def test_save_overwrites_an_existing_state_file(tmp: LocalPath) -> None:
    save_state(Scope.project(tmp), ProfileState(profile="old"))
    new = ProfileState(profile="new", installed=(".eca/rules/b.md",))
    save_state(Scope.project(tmp), new)
    assert load_state(Scope.project(tmp)) == new
    assert sorted(f.name for f in tmp.list()) == [STATE_FILE]


def test_failed_save_removes_the_temp_file(
    tmp: LocalPath, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = ProfileState(profile="main")
    seen: dict[str, str] = {}

    def failing_replace(src: str, dst: str) -> None:
        seen["src"] = src
        seen["dst"] = dst
        raise OSError("boom")

    monkeypatch.setattr("os.replace", failing_replace)
    with pytest.raises(OSError):
        save_state(Scope.project(tmp), state)
    assert seen["dst"] == str(tmp / STATE_FILE)
    assert seen["src"] != seen["dst"]
    assert [f.name for f in tmp.list()] == []
    assert not (tmp / STATE_FILE).exists()


def test_loads_raw_utf8_bytes_without_mojibake(tmp: LocalPath) -> None:
    payload = {**VALID, "profile": "précis", "installed": [".agents/skills/café"]}
    (tmp / STATE_FILE).write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    assert load_state(Scope.project(tmp)) == ProfileState(
        profile="précis", installed=(".agents/skills/café",), pins=(Pin(skill="react", ref="v1.2.0"),)
    )


def test_state_is_frozen() -> None:
    state = ProfileState(profile="x")
    with pytest.raises(Exception):
        state.profile = "y"  # type: ignore[misc]


@pytest.mark.parametrize(
    "payload",
    [
        {**VALID, "unexpected": 1},  # typo'd / unknown key
        {**VALID, "profile": ""},
        {**VALID, "installed": "not-a-list"},
        {**VALID, "pins": "not-a-list"},
        {**VALID, "pins": [{"skill": "react"}]},  # a pin without its ref
        {**VALID, "pins": [{"ref": "v1.2.0"}]},  # a pin without its skill
        {k: v for k, v in VALID.items() if k != "profile"},
        {**VALID, "installed": ["/etc/passwd"]},  # absolute path
        {**VALID, "installed": ["../outside.md"]},  # escapes the project
        {**VALID, "installed": [".agents/../../outside"]},
        {**VALID, "installed": ["."]},  # the project itself
        {**VALID, "installed": [""]},
        ["not", "an", "object"],
    ],
)
def test_rejects_malformed_state(tmp: LocalPath, payload: object) -> None:
    _write(tmp, payload)
    with pytest.raises(StateError):
        load_state(Scope.project(tmp))


@pytest.mark.parametrize("version", [4, 3, 1, 99, None, "5"])
def test_rejects_unknown_version_with_cleanup_hint(tmp: LocalPath, version: object) -> None:
    payload = {**VALID, "version": version}
    if version is None:
        del payload["version"]
    _write(tmp, payload)
    with pytest.raises(StateError) as excinfo:
        load_state(Scope.project(tmp))
    message = str(excinfo.value)
    assert "version" in message
    assert "by hand" in message and STATE_FILE in message


def test_rejects_invalid_json(tmp: LocalPath) -> None:
    (tmp / STATE_FILE).write("{not json")
    with pytest.raises(StateError) as excinfo:
        load_state(Scope.project(tmp))
    assert STATE_FILE in str(excinfo.value)


def test_state_path_replaced_by_a_directory_raises_state_error(tmp: LocalPath) -> None:
    (tmp / STATE_FILE).mkdir()
    with pytest.raises(StateError) as excinfo:
        load_state(Scope.project(tmp))
    message = str(excinfo.value)
    assert "by hand" in message and STATE_FILE in message


def test_state_error_is_a_cli_error() -> None:
    assert issubclass(StateError, CLIError)
