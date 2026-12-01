import os
import re
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from conftest import FIXTURE_DIR, FIXTURE_REPO, project_files
from plumbum import ERROUT, TEE, LocalPath, local
from plumbum.commands.processes import ProcessExecutionError

from agent_profile.engine import (
    AGENT_TARGETS,
    SKILL_ROOTS,
    commands,
    install,
    noise_filter,
    pipeline,
    update,
    update_command,
)
from agent_profile.scope import Scope
from agent_profile.errors import EngineError


def test_targets_agents_through_their_own_dirs() -> None:
    # universal -> .agents/skills (ECA, Codex and OpenCode); claude-code -> .claude/skills.
    assert dict(AGENT_TARGETS) == {
        "universal": (".agents", "skills"),
        "claude-code": (".claude", "skills"),
    }
    assert SKILL_ROOTS == ((".agents", "skills"), (".claude", "skills"))


def test_commands_are_one_gh_install_per_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()  # drop conftest's --from-local routing
    assert commands(
        "anthropics/skills", "skill-creator", Scope.project(local.cwd.getpath())
    ) == [
        ["gh", "skill", "install", "anthropics/skills", "skill-creator", "--agent", "universal"],
        ["gh", "skill", "install", "anthropics/skills", "skill-creator", "--agent", "claude-code"],
    ]


def test_a_ref_pins_every_agent_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()  # drop conftest's --from-local routing
    # --pin is what gh resolves (tag, SHA or branch); it goes on both calls.
    assert commands(
        "anthropics/skills", "skill-creator", Scope.project(local.cwd.getpath()), "v1.2"
    ) == [
        ["gh", "skill", "install", "anthropics/skills", "skill-creator", "--pin", "v1.2", "--agent", "universal"],
        ["gh", "skill", "install", "anthropics/skills", "skill-creator", "--pin", "v1.2", "--agent", "claude-code"],
    ]


# --- the pipeline: gh < /dev/null, 2>&1 into a noise-dropping sed, & TEE ------


def test_noise_filter_drops_gh_boilerplate_and_keeps_the_rest() -> None:
    # Everything gh skill install prints around the install goes; the verdict
    # line - and anything not in GH_NOISY, like an error - stays.
    sample = "\n".join(
        [
            "Using ref main (e4bb5d96)",
            "Note: found 1 skill(s) at the repository root",
            "! Skills are not verified by GitHub and may contain prompt injections, "
            "hidden instructions, or malicious scripts. Always review skill contents before use.",
            "  skill-creator/",
            "  ├── SKILL.md",
            "  │   ├── agents",
            "      ├── __init__.py",
            "  └── scripts/",
            "! Skills may contain prompt injections or malicious scripts.",
            "  Review installed content before use:",
            "    gh skill preview anthropics/skills skill-creator@e4bb5",
            "",
            "✓ Installed skill-creator (from anthropics/skills@main) in .agents/skills",
        ]
    ) + "\n"
    assert ((local["cat"] << sample) | noise_filter())() == (
        "✓ Installed skill-creator (from anthropics/skills@main) in .agents/skills\n"
    )


def test_pipeline_merges_streams_drops_noise_and_maps_a_failed_gh(
    capfd: pytest.CaptureFixture[str],
) -> None:
    # gh's stdout verdict and stderr banner flow through one pipe; the
    # boilerplate is dropped; a failed gh raises with its exit code (and TEE
    # prints whatever survives live on the terminal, so it cannot recur in
    # an EngineError).
    call = (
        (
            local["sh"][
                "-c", "echo 'Using ref main' >&2; echo 'Installed alpha in .agents/skills'; exit 3"
            ]
            >= ERROUT
        )
        | noise_filter()
    )
    with pytest.raises(ProcessExecutionError) as excinfo:
        call & TEE
    assert excinfo.value.retcode == 3
    captured = capfd.readouterr()
    assert captured.out == "Installed alpha in .agents/skills\n"
    assert captured.err == ""


def test_pipeline_runs_gh_in_the_scope_root_and_with_its_env(tmp: LocalPath) -> None:
    # A stand-in gh records where it ran and what HOME it saw.
    fake = tmp / "gh"
    fake.write(f"#!/bin/sh\npwd > {tmp}/cwd.txt\necho $HOME > {tmp}/home.txt\nexit 0\n")
    fake.chmod(0o755)
    argv0 = str(fake)
    _retcode, _stdout, _stderr = pipeline(
        [argv0, "skill", "install", "o/r", "alpha", "--agent", "universal"],
        Scope.project(tmp),
    ) & TEE
    assert (tmp / "cwd.txt").read_text().strip() == str(tmp)
    (tmp / "home").mkdir()  # Popen needs the cwd to exist
    _retcode, _stdout, _stderr = pipeline(
        [argv0, "skill", "install", "o/r", "alpha", "--agent", "universal", "--scope", "user"],
        Scope.home(tmp / "home"),
    ) & TEE
    assert (tmp / "cwd.txt").read_text().strip() == str(tmp / "home")
    assert (tmp / "home.txt").read_text().strip() == str(tmp / "home")


def test_update_command_names_the_skills_then_the_flags() -> None:
    assert update_command(("alpha", "beta"), ("--all", "--force")) == [
        "gh", "skill", "update", "alpha", "beta", "--all", "--force",
    ]


def _fake_gh_on_path(tmp: LocalPath, retcode: int) -> LocalPath:
    """A stand-in gh on PATH recording its argv, cwd and HOME."""
    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "gh"
    fake.write(
        f'#!/bin/sh\necho "$@" > {tmp}/argv.txt\npwd > {tmp}/cwd.txt\n'
        f"echo $HOME > {tmp}/home.txt\nexit {retcode}\n"
    )
    fake.chmod(0o755)
    return bin_dir


def test_update_runs_gh_in_the_scope_and_returns_its_exit_code(tmp: LocalPath) -> None:
    bin_dir = _fake_gh_on_path(tmp, 3)
    (tmp / "home").mkdir()
    with local.env(PATH=f"{bin_dir}:{local.env['PATH']}"):
        assert update(Scope.project(tmp), ("alpha",), ("--dry-run",)) == 3
        assert (tmp / "argv.txt").read().strip() == "skill update alpha --dry-run"
        assert (tmp / "cwd.txt").read().strip() == str(tmp)
        assert update(Scope.home(tmp / "home"), ("alpha",), ()) == 3
        assert (tmp / "cwd.txt").read().strip() == str(tmp / "home")
        assert (tmp / "home.txt").read().strip() == str(tmp / "home")


def test_update_without_gh_on_path_says_so(tmp: LocalPath) -> None:
    with local.env(PATH=str(tmp)):
        with pytest.raises(EngineError) as excinfo:
            update(Scope.project(tmp), ("alpha",), ())
    assert "gh not found on PATH" in str(excinfo.value)


# --- install through real gh (conftest.real_gh: fixture dir, --from-local) ---


def test_the_skill_argument_passes_through_verbatim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Parity with `gh skill install`: whatever token a profile carries - name,
    # namespaced name or in-repo path - gh gets it as one argv element (gh 2.102
    # handles names and paths itself; exact paths cannot be exercised from a
    # local dir, but are passed through just the same).
    monkeypatch.undo()  # drop conftest's --from-local routing
    assert commands(
        "anthropics/skills", "skills/skill-creator", Scope.project(local.cwd.getpath())
    ) == [
        ["gh", "skill", "install", "anthropics/skills", "skills/skill-creator", "--agent", "universal"],
        ["gh", "skill", "install", "anthropics/skills", "skills/skill-creator", "--agent", "claude-code"],
    ]


@pytest.mark.parametrize("token", ["extra/alpha", "skills/alpha/SKILL.md"])
def test_install_verifies_and_returns_the_dir_name_a_token_names(
    tmp: LocalPath, project: LocalPath, token: str, capfd: pytest.CaptureFixture[str]
) -> None:
    # gh's remote matching takes a token with a slash too (namespaced name or
    # in-repo path), but --from-local resolves bare names only (gh 2.102), so a
    # stand-in gh plays gh's remote resolution: whatever token it is given, it
    # creates both agents' copies of the skill's dir. The engine must verify
    # and return the dir name - not the token - and hand the token itself to
    # gh as one argv element.
    fake = tmp / "gh"
    fake.write(
        "#!/bin/sh\n"
        "for agent in .agents .claude; do\n"
        '  mkdir -p "$agent/skills/alpha"\n'
        '  printf \'name: alpha\\n\' > "$agent/skills/alpha/SKILL.md"\n'
        "done\n"
        'echo "Installed $4 (from fixture) in .agents/skills"\n'
    )
    fake.chmod(0o755)
    with local.env(PATH=f"{tmp}:{os.environ['PATH']}"):
        assert install(FIXTURE_REPO, token, Scope.project(project)) == "alpha"
    out = capfd.readouterr().out
    assert token in out  # the token reached gh as one argv element
    assert project_files(project) == [
        ".agents/skills/alpha/SKILL.md", ".claude/skills/alpha/SKILL.md",
    ]


def test_install_of_an_unresolvable_token_fails_naming_it(
    real_gh: Callable[[str, str, Scope, str | None], str], project: LocalPath
) -> None:
    with pytest.raises(EngineError) as excinfo:
        real_gh(FIXTURE_REPO, "no-such/anywhere", Scope.project(project), None)
    assert "no-such/anywhere" in str(excinfo.value)


def test_install_puts_the_skill_in_both_roots(
    real_gh: Callable[[str, str, Scope, str | None], str], project: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    assert real_gh(FIXTURE_REPO, "alpha", Scope.project(project), None) == "alpha"
    out = capfd.readouterr().out
    assert re.findall(r"(?m)^Installed alpha \(from (.*)\) in (\S+)$", out) == [
        (str(FIXTURE_DIR), ".agents/skills"),
        (str(FIXTURE_DIR), ".claude/skills"),
    ]
    assert project_files(project) == [
        ".agents/skills/alpha/SKILL.md", ".claude/skills/alpha/SKILL.md",
    ]
    for root in SKILL_ROOTS:
        text = Path(project.join(*root, "alpha", "SKILL.md")).read_text()
        assert re.search(r"(?m)^name: alpha$", text)
        assert re.search(r"(?m)^description: Test fixture skill alpha for agent-profile\.$", text)


def test_unknown_skill_fails_on_the_first_agent_and_names_the_source(
    real_gh: Callable[[str, str, Scope, str | None], str], project: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(EngineError) as excinfo:
        real_gh(FIXTURE_REPO, "typo", Scope.project(project), None)
    assert re.fullmatch(
        rf"{FIXTURE_REPO}@typo: gh skill install {re.escape(str(FIXTURE_DIR))} typo "
        r"--from-local --agent universal failed with exit code 1",
        str(excinfo.value),
    )
    # gh's own error text reached the terminal through the pipeline; agent-
    # profile's error line (printed to stderr) adds just the source and exit.
    captured = capfd.readouterr()
    assert re.search(r'skill "typo" not found in local directory', captured.out + captured.err)
    assert not re.search(r"claude-code|\.claude/skills", captured.out + captured.err)
    assert project_files(project) == []


def test_missing_gh_is_an_engine_error_with_install_hint(tmp: LocalPath) -> None:
    # Real engine, PATH stripped of gh: must be EngineError (exit 2), not a traceback.
    with local.env(PATH=str(tmp)):
        with pytest.raises(EngineError) as excinfo:
            install(FIXTURE_REPO, "skill", Scope.project(tmp))
    assert str(excinfo.value) == (
        f"{FIXTURE_REPO}@skill: gh not found on PATH; "
        "install the GitHub CLI (a version with `gh skill`)"
    )


def test_missing_sed_is_not_misreported_as_missing_gh(tmp: LocalPath) -> None:
    # noise_filter's sed is constructed inside the same try as gh: with gh
    # present but sed gone, the error must name sed, not the gh hint.
    fake = tmp / "gh"
    fake.write("#!/bin/sh\nexit 0\n")
    fake.chmod(0o755)
    with local.env(PATH=str(tmp)):
        with pytest.raises(EngineError) as excinfo:
            install(FIXTURE_REPO, "skill", Scope.project(tmp))
    assert str(excinfo.value) == f"{FIXTURE_REPO}@skill: sed not found on PATH"


# --- stdin discipline --------------------------------------------------------


@pytest.fixture
def open_stdin() -> Iterator[None]:
    """Point fd 0 at a pipe whose write end stays open, so anything reading the
    inherited stdin blocks (as it would on an interactive terminal)."""
    r, w = os.pipe()
    saved = os.dup(0)
    os.dup2(r, 0)
    try:
        yield
    finally:
        os.close(w)  # unblock a reader that is still waiting
        os.dup2(saved, 0)
        os.close(saved)
        os.close(r)


@pytest.mark.usefixtures("open_stdin")
def test_pipeline_closes_stdin(tmp: LocalPath) -> None:
    # `gh skill install` prompts whenever it can read stdin; the pipeline
    # gives gh /dev/null instead.
    fake = tmp / "gh"
    fake.write("#!/bin/sh\ncat\n")
    fake.chmod(0o755)
    done = threading.Event()

    def run() -> None:
        _retcode, _stdout, _stderr = pipeline(
            [str(fake), "skill", "install", "o/r", "alpha", "--agent", "universal"],
            Scope.project(tmp),
        ) & TEE
        done.set()

    threading.Thread(target=run, daemon=True).start()
    assert done.wait(timeout=5), "cat read the inherited stdin and hung"
