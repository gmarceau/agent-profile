"""CLI tests. Activation runs real `gh skill install` in a sandbox git repo
(see conftest.real_gh): assertions are on the files on disk and on stdout/stderr."""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import FIXTURE_DIR, FIXTURE_REPO, project_files
from plumbum import LocalPath, local

from agent_profile import main
from agent_profile.cli import AgentProfile
from agent_profile.engine import install
from agent_profile.scope import Scope
from agent_profile.state import STATE_FILE, ProfileState, load_state, save_state


def run(project: LocalPath, *args: str) -> int:
    return main(["agent-profile", "--project", str(project), *args])


def _home_with(tmp: LocalPath, name: str, skills: str, rules: dict[str, str] | None = None) -> LocalPath:
    home = tmp / "home"
    (home / "profiles").mkdir()
    (home / "profiles" / f"{name}.profile").write(
        "".join(f"{FIXTURE_REPO}@{s}\n" for s in skills.split())
    )
    for rule, text in (rules or {}).items():
        (home / "rules" / name).mkdir()
        (home / "rules" / name / rule).write(text)
    return home


def _installed_by_gh(skill: str, root: str) -> str:
    """gh's stdout line for one install from the fixture dir."""
    return rf"Installed {skill} \(from {re.escape(str(FIXTURE_DIR))}\) in {re.escape(root)}"


def _skill_files(*skills: str) -> list[str]:
    return [f"{root}/skills/{s}/SKILL.md" for s in skills for root in (".agents", ".claude")]


# --- status (no engine involved) ---------------------------------------------


def test_status_without_profile(tmp: LocalPath, capfd: pytest.CaptureFixture[str]) -> None:
    assert run(tmp, "status") == 0
    assert re.fullmatch(r"no profile active\n", capfd.readouterr().out)


def test_status_with_active_profile(tmp: LocalPath, capfd: pytest.CaptureFixture[str]) -> None:
    save_state(
        Scope.project(tmp),
        ProfileState(
            profile="ambitious",
            installed=(".agents/skills/react-best-practices", ".eca/rules/tdd.md"),
        ),
    )
    assert run(tmp, "status") == 0
    assert re.fullmatch(
        r"active profile: ambitious\ninstalled:\n"
        r"  \.agents/skills/react-best-practices\n  \.eca/rules/tdd\.md\n",
        capfd.readouterr().out,
    )


def test_status_with_corrupt_state_exits_2(tmp: LocalPath, capfd: pytest.CaptureFixture[str]) -> None:
    (tmp / STATE_FILE).write("{oops")
    assert run(tmp, "status") == 2
    assert re.match(rf"agent-profile: .*{re.escape(STATE_FILE)}", capfd.readouterr().err)


def test_status_defaults_to_cwd(tmp: LocalPath, capfd: pytest.CaptureFixture[str]) -> None:
    save_state(Scope.project(tmp), ProfileState(profile="main"))
    with local.cwd(tmp):
        assert main(["agent-profile", "status"]) == 0
    assert re.match(r"active profile: main\n", capfd.readouterr().out)


def test_bare_invocation_shows_status(tmp: LocalPath, capfd: pytest.CaptureFixture[str]) -> None:
    save_state(
        Scope.project(tmp),
        ProfileState(profile="ambitious", installed=(".agents/skills/react-best-practices",)),
    )
    with local.cwd(tmp):
        assert main(["agent-profile"]) == 0
    assert re.fullmatch(
        r"active profile: ambitious\ninstalled:\n"
        r"  \.agents/skills/react-best-practices\n",
        capfd.readouterr().out,
    )


def test_bare_invocation_without_profile(tmp: LocalPath, capfd: pytest.CaptureFixture[str]) -> None:
    with local.cwd(tmp):
        assert main(["agent-profile"]) == 0
    assert capfd.readouterr().out == "no profile active\n"


def test_bare_invocation_in_home_scope(
    tmp: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    save_state(Scope.home(local.env.getdict()), ProfileState(profile="main"))
    with local.cwd(tmp):
        assert main(["agent-profile", "-g"]) == 0
    assert re.fullmatch(
        r"active profile: main\ninstalled:\n",
        capfd.readouterr().out,
    )


# --- activation through real gh ----------------------------------------------


def test_cli_defaults_to_the_installed_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()  # drop conftest's engine swaps
    assert AgentProfile.engine is install


def test_activate_installs_each_skill_for_both_agents(
    tmp: LocalPath, project: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    home = _home_with(tmp, "demo", "alpha beta")
    assert run(project, "--home", str(home), "demo") == 0
    out = capfd.readouterr().out
    for skill in ("alpha", "beta"):
        assert re.search(_installed_by_gh(skill, ".agents/skills"), out)
        assert re.search(_installed_by_gh(skill, ".claude/skills"), out)
    assert re.search(
        rf"activated profile demo in {re.escape(str(project))}\ninstalled:\n"
        r"  \.agents/skills/alpha\n  \.claude/skills/alpha\n"
        r"  \.agents/skills/beta\n  \.claude/skills/beta\n$",
        out,
    )
    assert project_files(project) == sorted([*_skill_files("alpha", "beta"), STATE_FILE])
    skill_md = Path(project / ".claude" / "skills" / "beta" / "SKILL.md").read_text()
    assert re.search(r"(?m)^name: beta$", skill_md)
    assert re.search(r"(?m)^\s+local-path: .*/fixtures/skills/beta$", skill_md)


def test_home_from_xdg_config_home(
    tmp: LocalPath, project: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    """No --home and no env override: the default home resolves via XDG."""
    home = tmp / "agent-profile"
    (home / "profiles").mkdir()
    (home / "profiles" / "envset.profile").write(f"{FIXTURE_REPO}@alpha\n")
    with local.env(XDG_CONFIG_HOME=str(tmp)):
        assert run(project, "envset") == 0
    assert re.search(r"(?m)^activated profile envset in ", capfd.readouterr().out)
    assert project_files(project) == sorted([*_skill_files("alpha"), STATE_FILE])


def test_activation_in_a_home_without_profiles_says_so(
    tmp: LocalPath, project: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    assert run(project, "--home", str(tmp), "nope") != 0
    err = capfd.readouterr().err
    assert "no profile sets in" in err
    assert "<set>.profile" in err


def test_activate_then_status_then_off_empties_the_project(
    tmp: LocalPath, project: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    home = _home_with(tmp, "ambitious", "alpha", {"scope.md": "Go big.\n"})
    assert run(project, "--home", str(home), "ambitious") == 0
    assert re.search(r"(?m)^  \.eca/rules/scope\.md$", capfd.readouterr().out)
    assert (project / ".eca" / "rules" / "scope.md").read() == "Go big.\n"

    assert run(project, "status") == 0
    assert re.fullmatch(
        r"active profile: ambitious\ninstalled:\n"
        r"  \.agents/skills/alpha\n  \.claude/skills/alpha\n  \.eca/rules/scope\.md\n",
        capfd.readouterr().out,
    )

    assert run(project, "off") == 0
    assert re.fullmatch(
        rf"removed profile ambitious from {re.escape(str(project))}\n", capfd.readouterr().out
    )
    assert project_files(project) == []
    assert [p.name for p in project.list()] == [".git"]


def test_activate_and_off_from_a_subdir_use_the_repo_root(
    tmp: LocalPath, project: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    """gh installs at the git toplevel; state, checks and cleanup follow it."""
    home = _home_with(tmp, "demo", "alpha")
    sub = project / "sub"
    sub.mkdir()
    assert run(sub, "--home", str(home), "demo") == 0
    assert re.search(
        rf"activated profile demo in {re.escape(str(project))}\n", capfd.readouterr().out
    )
    assert project_files(project) == sorted([*_skill_files("alpha"), STATE_FILE])

    assert run(sub, "status") == 0
    assert capfd.readouterr().out.startswith("active profile: demo\n")

    assert run(sub, "off") == 0
    assert capfd.readouterr().out == f"removed profile demo from {project}\n"
    assert project_files(project) == []
    assert sorted(p.name for p in project.list()) == [".git", "sub"]


def test_bad_skill_name_exits_2_and_off_cleans_up(
    tmp: LocalPath, project: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    home = _home_with(tmp, "demo", "alpha no-such-skill beta")
    assert run(project, "--home", str(home), "demo") == 2
    captured = capfd.readouterr()
    # gh's own error text is on stderr through the pipeline; agent-profile's
    # error line adds the source, exit code and the off-clean-up hint.
    assert re.search(r'skill "no-such-skill" not found in local directory', captured.out + captured.err)
    assert re.search(
        rf"agent-profile: installing '{FIXTURE_REPO}@no-such-skill' \(line 2\) failed: "
        r".*--agent universal failed with exit code 1\n"
        r"run `agent-profile off` to remove what was installed\n",
        captured.err,
    )
    # stopped at the bad line: beta never installed
    assert not re.search(r"Installed beta", captured.out)
    assert project_files(project) == sorted([*_skill_files("alpha"), STATE_FILE])
    state = load_state(Scope.project(project))
    assert state is not None
    assert state.installed == (".agents/skills/alpha", ".claude/skills/alpha")

    assert run(project, "off") == 0
    assert project_files(project) == []


def test_gh_missing_from_path_exits_2_with_a_hint(
    tmp: LocalPath, project: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    home = _home_with(tmp, "demo", "alpha")
    with local.env(PATH=str(tmp)):  # an existing dir without gh in it
        assert run(project, "--home", str(home), "demo") == 2
    captured = capfd.readouterr()
    assert re.fullmatch(
        rf"agent-profile: installing '{FIXTURE_REPO}@alpha' \(line 1\) failed: "
        rf"{FIXTURE_REPO}@alpha: gh not found on PATH; install the GitHub CLI "
        r"\(a version with `gh skill`\)\n"
        r"run `agent-profile off` to remove what was installed\n",
        captured.err,
    )
    assert "Traceback" not in captured.out + captured.err
    assert project_files(project) == [STATE_FILE]


def test_unknown_set_exits_2(tmp: LocalPath, project: LocalPath, capfd: pytest.CaptureFixture[str]) -> None:
    home = _home_with(tmp, "ambitious", "alpha")
    assert run(project, "--home", str(home), "nope") == 2
    assert re.search(r"unknown profile 'nope' .*\n  available: ambitious\n", capfd.readouterr().err)
    assert project_files(project) == []


def test_validate_subcommand_is_gone(tmp: LocalPath, project: LocalPath) -> None:
    home = _home_with(tmp, "ambitious", "alpha")
    assert run(project, "--home", str(home), "validate", "ambitious") != 0
    assert project_files(project) == []


# --- shipped data --------------------------------------------------------------


def test_default_home_resolves_through_xdg() -> None:
    from agent_profile.profile import default_home

    xdg = local.path("/cfg")
    assert default_home({"XDG_CONFIG_HOME": str(xdg), "HOME": "/h"}) == xdg / "agent-profile"
    assert default_home({"HOME": "/h"}) == local.path("/h") / ".config" / "agent-profile"


def test_seeded_home_parses_and_has_rules(tmp: LocalPath) -> None:
    """A versioned home (profiles + rules dirs) is all `--home` needs."""
    from agent_profile.profile import default_home, load_profile

    home = tmp / "agent-profile"
    (home / "profiles").mkdir()
    (home / "profiles" / "seeded.profile").write(f"{FIXTURE_REPO}@alpha\n")
    (home / "rules" / "seeded").mkdir()
    (home / "rules" / "seeded" / "scope.md").write("Go big.\n")

    loaded = load_profile(home, "seeded")
    assert loaded.entries
    assert list((home / "rules" / "seeded").glob("*.md"))
    assert default_home({"XDG_CONFIG_HOME": str(tmp)}) == home


# --- -g: home scope --------------------------------------------------------------

HOME_STATE = ".config/agent-profile/state.json"
HOME_RULES = (".config/eca/rules/scope.md", ".config/eca/rules/tests.md")


@pytest.fixture
def fake_home(tmp: LocalPath) -> Iterator[LocalPath]:
    """HOME = tmp/fakehome for the CLI (it reads plumbum's local.env), with
    XDG_CONFIG_HOME unset so state lands in fakehome/.config."""
    fake = tmp / "fakehome"
    fake.mkdir()
    with local.env(HOME=str(fake)):
        local.env.pop("XDG_CONFIG_HOME", "")
        yield fake


def _home_files(fake_home: LocalPath) -> list[str]:
    """Files under the fake HOME, minus gh's own state (.local/state/gh)."""
    return [f for f in project_files(fake_home) if not f.startswith(".local/state/gh/")]


def test_global_activate_status_off(
    tmp: LocalPath, project: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    home = _home_with(tmp, "main", "alpha", {"scope.md": "rule\n", "tests.md": "rule\n"})
    assert main(["agent-profile", "--home", str(home), "-g", "main"]) == 0
    out = capfd.readouterr().out
    assert re.search(_installed_by_gh("alpha", ".agents/skills"), out)
    assert re.search(
        rf"activated profile main in {re.escape(str(fake_home))}\ninstalled:\n"
        r"  \.agents/skills/alpha\n  \.claude/skills/alpha\n"
        r"  \.config/eca/rules/scope\.md\n  \.config/eca/rules/tests\.md\n$",
        out,
    )
    assert _home_files(fake_home) == sorted([*_skill_files("alpha"), *HOME_RULES, HOME_STATE])

    # plain status still shows the project (cwd), not home
    with local.cwd(project):
        assert main(["agent-profile", "status"]) == 0
    assert capfd.readouterr().out == "no profile active\n"

    assert main(["agent-profile", "-g", "status"]) == 0
    assert re.fullmatch(
        r"active profile: main\ninstalled:\n  \.agents/skills/alpha\n  \.claude/skills/alpha\n"
        r"  \.config/eca/rules/scope\.md\n  \.config/eca/rules/tests\.md\n",
        capfd.readouterr().out,
    )

    assert main(["agent-profile", "--global", "off"]) == 0
    assert capfd.readouterr().out == f"removed profile main from {fake_home}\n"
    assert _home_files(fake_home) == []
    assert (fake_home / ".config" / "eca" / "rules").is_dir()
    assert main(["agent-profile", "-g", "status"]) == 0
    assert capfd.readouterr().out == "no profile active\n"


def test_global_off_leaves_the_project_alone(
    tmp: LocalPath, project: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    home = _home_with(tmp, "demo", "alpha")
    assert run(project, "--home", str(home), "demo") == 0
    with local.cwd(project):
        assert main(["agent-profile", "-g", "off"]) == 0
    assert capfd.readouterr().out.endswith("no profile active\n")
    assert project_files(project) == sorted([*_skill_files("alpha"), STATE_FILE])


@pytest.mark.parametrize("sub", [(), ("status",), ("off",)])
def test_global_and_project_are_mutually_exclusive(
    tmp: LocalPath, project: LocalPath, fake_home: LocalPath,
    capfd: pytest.CaptureFixture[str], sub: tuple[str, ...],
) -> None:
    home = _home_with(tmp, "demo", "alpha")
    args = sub or ("demo",)
    assert main(["agent-profile", "--home", str(home), "-g", "-C", str(project), *args]) == 2
    assert capfd.readouterr().err == "agent-profile: -g and -C are mutually exclusive\n"
    assert project_files(project) == []
    assert _home_files(fake_home) == []


def test_project_activation_refuses_a_skill_already_in_home(
    tmp: LocalPath, project: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    (fake_home / ".claude" / "skills" / "alpha").mkdir()
    home = _home_with(tmp, "demo", "alpha")
    assert run(project, "--home", str(home), "demo") == 2
    assert capfd.readouterr().err == (
        "agent-profile: skill alpha is already installed in your home "
        "(~/.claude/skills/alpha); remove it from one of the sets\n"
    )
    assert project_files(project) == []
