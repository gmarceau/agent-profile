"""CLI tests. Activation runs real `gh skill install` in a sandbox git repo
(see conftest.real_gh): assertions are on the files on disk and on stdout/stderr."""

import re
from pathlib import Path

import pytest
from conftest import FIXTURE_DIR, FIXTURE_REPO, project_files
from plumbum import LocalPath, local

from agent_profile import cli as cli_module
from agent_profile import main
from agent_profile.scope import Scope
from agent_profile.state import STATE_FILE, Pin, ProfileState, load_state, save_state


def run(project: LocalPath, *args: str) -> int:
    return main(["agent-profile", "--project", str(project), *args])


def _home_with(fake_home: LocalPath, name: str, skills: str, rules: dict[str, str] | None = None) -> LocalPath:
    """Profiles and rules under the default home: ~/.config/agent-profile."""
    home = fake_home / ".config" / "agent-profile"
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


def test_status_annotates_pinned_skills(tmp: LocalPath, capfd: pytest.CaptureFixture[str]) -> None:
    save_state(
        Scope.project(tmp),
        ProfileState(
            profile="ambitious",
            installed=(
                ".agents/skills/react-best-practices",
                ".claude/skills/react-best-practices",
                ".eca/rules/tdd.md",
            ),
            pins=(Pin(skill="react-best-practices", ref="v1.2.0"),),
        ),
    )
    assert run(tmp, "status") == 0
    assert re.fullmatch(
        r"active profile: ambitious\ninstalled:\n"
        r"  \.agents/skills/react-best-practices \(pinned to v1\.2\.0\)\n"
        r"  \.claude/skills/react-best-practices \(pinned to v1\.2\.0\)\n"
        r"  \.eca/rules/tdd\.md\n",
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
    save_state(Scope.home(fake_home), ProfileState(profile="main"))
    with local.cwd(tmp):
        assert main(["agent-profile", "-g"]) == 0
    assert re.fullmatch(
        r"active profile: main\ninstalled:\n",
        capfd.readouterr().out,
    )


# --- activation through real gh ----------------------------------------------


def test_activate_installs_each_skill_for_both_agents(
    tmp: LocalPath, project: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    _home_with(fake_home, "demo", "alpha beta")
    assert run(project, "demo") == 0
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


def test_profiles_are_read_from_the_users_config(
    project: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    """No --home: profiles are the invoking user's ~/.config/agent-profile."""
    _home_with(fake_home, "envset", "alpha")
    assert run(project, "envset") == 0
    assert re.search(r"(?m)^activated profile envset in ", capfd.readouterr().out)
    assert project_files(project) == sorted([*_skill_files("alpha"), STATE_FILE])


def test_a_namespaced_skill_token_installs_its_dir(
    project: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """gh accepts a namespaced argument (matched by name); the profile passes
    the token through and the summary lists the installed dir. --from-local
    resolves bare names only (gh 2.102), so the engine is stood in for; the
    real pass-through is covered at engine level (stand-in gh) and live."""
    import agent_profile.cli as cli_module

    _home_with(fake_home, "demo", "extra/alpha")

    def fake_install(repo: str, skill: str, scope: Scope, ref: str | None = None) -> str:
        dir_name = skill.rsplit("/", 1)[-1]
        for agent in (".agents", ".claude"):
            d = scope.root.join(agent, "skills", dir_name)
            d.mkdir()
            d.join("SKILL.md").write("")
        return dir_name

    monkeypatch.setattr(cli_module, "install", fake_install)
    assert run(project, "demo") == 0
    assert capfd.readouterr().out.endswith(
        f"activated profile demo in {project}\n"
        "installed:\n  .agents/skills/alpha\n  .claude/skills/alpha\n"
    )
    assert project_files(project) == sorted([*_skill_files("alpha"), STATE_FILE])
    state = load_state(Scope.project(project))
    assert state is not None
    assert state.installed == (".agents/skills/alpha", ".claude/skills/alpha")


def test_activation_in_a_home_without_profiles_says_so(
    project: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    assert run(project, "nope") != 0
    err = capfd.readouterr().err
    assert "no profile sets in" in err
    assert "<set>.profile" in err


def test_activate_then_status_then_off_empties_the_project(
    tmp: LocalPath, project: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    _home_with(fake_home, "ambitious", "alpha", {"scope.md": "Go big.\n"})
    assert run(project, "ambitious") == 0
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
    tmp: LocalPath, project: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    """gh installs at the git toplevel; state, checks and cleanup follow it."""
    _home_with(fake_home, "demo", "alpha")
    sub = project / "sub"
    sub.mkdir()
    assert run(sub, "demo") == 0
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
    tmp: LocalPath, project: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    _home_with(fake_home, "demo", "alpha no-such-skill beta")
    assert run(project, "demo") == 2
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
    tmp: LocalPath, project: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    _home_with(fake_home, "demo", "alpha")
    with local.env(PATH=str(tmp)):  # an existing dir without gh in it
        assert run(project, "demo") == 2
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


def test_unknown_set_exits_2(tmp: LocalPath, project: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]) -> None:
    _home_with(fake_home, "ambitious", "alpha")
    assert run(project, "nope") == 2
    assert re.search(r"unknown profile 'nope' .*\n  available: ambitious\n", capfd.readouterr().err)
    assert project_files(project) == []


def test_validate_subcommand_is_gone(tmp: LocalPath, project: LocalPath, fake_home: LocalPath) -> None:
    _home_with(fake_home, "ambitious", "alpha")
    assert run(project, "validate", "ambitious") != 0
    assert project_files(project) == []


# --- shipped data --------------------------------------------------------------


def test_profile_home_expands_the_invocations_user(tmp: LocalPath) -> None:
    """profile_home() is the invoking user's $HOME-based dir, so fake homes work."""
    from agent_profile.scope import profile_home

    fake = tmp / "fakehome"
    with local.env(HOME=str(fake)):
        assert profile_home() == fake / ".config" / "agent-profile"
    assert profile_home() != fake / ".config" / "agent-profile"


def test_a_versioned_home_has_profiles_and_rules(tmp: LocalPath) -> None:
    """Profiles/ and rules/ dirs are all a home needs."""
    from agent_profile.profile import load_profile

    home = tmp / ".config" / "agent-profile"
    (home / "profiles").mkdir()
    (home / "profiles" / "seeded.profile").write(f"{FIXTURE_REPO}@alpha\n")
    (home / "rules" / "seeded").mkdir()
    (home / "rules" / "seeded" / "scope.md").write("Go big.\n")

    loaded = load_profile(home, "seeded")
    assert loaded.entries
    assert list((home / "rules" / "seeded").glob("*.md"))


# --- -g: home scope --------------------------------------------------------------

HOME_STATE = ".config/agent-profile/state.json"
HOME_RULES = (".config/eca/rules/scope.md", ".config/eca/rules/tests.md")


def _home_files(fake_home: LocalPath) -> list[str]:
    """Files under the fake HOME, minus gh's own state (.local/state/gh)."""
    return [f for f in project_files(fake_home) if not f.startswith(".local/state/gh/")]


def test_global_activate_status_off(
    tmp: LocalPath, project: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    _home_with(fake_home, "main", "alpha", {"scope.md": "rule\n", "tests.md": "rule\n"})
    assert main(["agent-profile", "-g", "main"]) == 0
    out = capfd.readouterr().out
    assert re.search(_installed_by_gh("alpha", ".agents/skills"), out)
    assert re.search(
        rf"activated profile main in {re.escape(str(fake_home))}\ninstalled:\n"
        r"  \.agents/skills/alpha\n  \.claude/skills/alpha\n"
        r"  \.config/eca/rules/scope\.md\n  \.config/eca/rules/tests\.md\n$",
        out,
    )
    assert _home_files(fake_home) == sorted(
        [
            *_skill_files("alpha"),
            *HOME_RULES,
            ".config/agent-profile/profiles/main.profile",
            ".config/agent-profile/rules/main/scope.md",
            ".config/agent-profile/rules/main/tests.md",
            HOME_STATE,
        ]
    )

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
    # off removes only what activation installed; the seeded home stays
    assert _home_files(fake_home) == sorted(
        [
            ".config/agent-profile/profiles/main.profile",
            ".config/agent-profile/rules/main/scope.md",
            ".config/agent-profile/rules/main/tests.md",
        ]
    )
    assert (fake_home / ".config" / "eca" / "rules").is_dir()  # emptied, kept
    assert main(["agent-profile", "-g", "status"]) == 0
    assert capfd.readouterr().out == "no profile active\n"


def test_global_off_leaves_the_project_alone(
    tmp: LocalPath, project: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    _home_with(fake_home, "demo", "alpha")
    assert run(project, "demo") == 0
    with local.cwd(project):
        assert main(["agent-profile", "-g", "off"]) == 0
    assert capfd.readouterr().out.endswith("no profile active\n")
    assert project_files(project) == sorted([*_skill_files("alpha"), STATE_FILE])


@pytest.mark.parametrize("sub", [(), ("status",), ("off",)])
def test_global_and_project_are_mutually_exclusive(
    project: LocalPath, fake_home: LocalPath,
    capfd: pytest.CaptureFixture[str], sub: tuple[str, ...],
) -> None:
    args = sub or ("demo",)
    assert main(["agent-profile", "-g", "-C", str(project), *args]) == 2
    # plumbum raises the exclusions at parse time and prints its own error and
    # help; still exit 2, nothing was touched, and agent-profile adds nothing.
    # Either switch may be reported as the offending "Given" one.
    captured = capfd.readouterr()
    assert re.match(
        r"Error: Given -(C|g), the following are invalid \['-(g|C)'\]\n------\n", captured.out
    )
    assert not captured.err
    assert project_files(project) == []
    assert _home_files(fake_home) == []


def test_project_activation_refuses_a_skill_already_in_home(
    tmp: LocalPath, project: LocalPath, fake_home: LocalPath, capfd: pytest.CaptureFixture[str]
) -> None:
    (fake_home / ".claude" / "skills" / "alpha").mkdir()
    _home_with(fake_home, "demo", "alpha")
    assert run(project, "demo") == 2
    assert capfd.readouterr().err == (
        "agent-profile: skill alpha is already installed in your home "
        "(~/.claude/skills/alpha); remove it from one of the sets\n"
    )
    assert project_files(project) == []


# --- update -------------------------------------------------------------------


@pytest.fixture
def gh_updates(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Scope, tuple[str, ...], tuple[str, ...]]]:
    """Stand-in for engine.update: records each call and exits 0."""
    calls: list[tuple[Scope, tuple[str, ...], tuple[str, ...]]] = []

    def fake(scope: Scope, skills: tuple[str, ...], flags: tuple[str, ...]) -> int:
        calls.append((scope, skills, flags))
        return 0

    monkeypatch.setattr(cli_module, "gh_update", fake)
    return calls


def test_update_without_a_profile_says_so(
    project: LocalPath, gh_updates: list[object], capfd: pytest.CaptureFixture[str]
) -> None:
    assert run(project, "update") == 0
    assert capfd.readouterr().out == "no profile active\n"
    assert gh_updates == []


def test_update_syncs_then_hands_the_kept_skills_and_flags_to_gh(
    project: LocalPath,
    fake_home: LocalPath,
    gh_updates: list[tuple[Scope, tuple[str, ...], tuple[str, ...]]],
    capfd: pytest.CaptureFixture[str],
) -> None:
    _home_with(fake_home, "demo", "alpha")
    assert run(project, "demo") == 0
    _home_with(fake_home, "demo", "alpha beta")
    capfd.readouterr()
    assert run(project, "update", "--all", "--force") == 0
    out = capfd.readouterr().out
    assert re.search(rf"(?m)^installed {FIXTURE_REPO}@beta$", out)
    assert out.endswith(
        f"updated profile demo in {project}\ninstalled:\n"
        "  .agents/skills/alpha\n  .claude/skills/alpha\n"
        "  .agents/skills/beta\n  .claude/skills/beta\n"
        "checking 1 skill with gh skill update"
        " (gh lists the copies in .agents/skills and .claude/skills separately):\n"
    )
    ((scope, skills, flags),) = gh_updates
    assert (scope.root, skills, flags) == (project, ("alpha",), ("--all", "--force"))


def test_update_returns_gh_s_exit_code(
    project: LocalPath, fake_home: LocalPath, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home_with(fake_home, "demo", "alpha")
    assert run(project, "demo") == 0
    monkeypatch.setattr(cli_module, "gh_update", lambda scope, skills, flags: 1)
    assert run(project, "update") == 1


def test_update_dry_run_prints_the_plan_and_asks_gh_for_a_dry_run(
    project: LocalPath,
    fake_home: LocalPath,
    gh_updates: list[tuple[Scope, tuple[str, ...], tuple[str, ...]]],
    capfd: pytest.CaptureFixture[str],
) -> None:
    _home_with(fake_home, "demo", "alpha beta")
    assert run(project, "demo") == 0
    _home_with(fake_home, "demo", "alpha")
    capfd.readouterr()
    before = project_files(project)
    assert run(project, "update", "--dry-run", "alpha", "beta") == 0
    assert capfd.readouterr().out == (
        "would remove .agents/skills/beta\nwould remove .claude/skills/beta\n"
        "checking 1 skill with gh skill update"
        " (gh lists the copies in .agents/skills and .claude/skills separately):\n"
    )
    assert project_files(project) == before
    ((_scope, skills, flags),) = gh_updates
    assert (skills, flags) == (("alpha",), ("--dry-run",))


def test_update_with_nothing_left_to_update_skips_gh(
    project: LocalPath,
    fake_home: LocalPath,
    gh_updates: list[object],
) -> None:
    home = _home_with(fake_home, "demo", "alpha beta")
    assert run(project, "demo") == 0
    (home / "profiles" / "demo.profile").write(f"{FIXTURE_REPO}@alpha\n")
    assert run(project, "update", "beta") == 0
    assert gh_updates == []


def test_a_home_scope_update_syncs_in_the_home(
    tmp: LocalPath,
    fake_home: LocalPath,
    gh_updates: list[tuple[Scope, tuple[str, ...], tuple[str, ...]]],
    capfd: pytest.CaptureFixture[str],
) -> None:
    _home_with(fake_home, "main", "alpha")
    assert main(["agent-profile", "-g", "main"]) == 0
    _home_with(fake_home, "main", "alpha beta")
    capfd.readouterr()
    assert main(["agent-profile", "-g", "update"]) == 0
    out = capfd.readouterr().out
    assert re.search(rf"(?m)^installed {FIXTURE_REPO}@beta$", out)
    assert out.endswith(
        f"updated profile main in {fake_home}\ninstalled:\n"
        "  .agents/skills/alpha\n  .claude/skills/alpha\n"
        "  .agents/skills/beta\n  .claude/skills/beta\n"
        "checking 1 skill with gh skill update"
        " (gh lists the copies in .agents/skills and .claude/skills separately):\n"
    )
    ((scope, skills, flags),) = gh_updates
    assert (scope.root, scope.gh_scope, skills, flags) == (fake_home, "user", ("alpha",), ())
