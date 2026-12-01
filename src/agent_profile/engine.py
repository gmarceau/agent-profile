"""Seam around `gh skill install`, so tests never hit gh or the network."""

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from plumbum import ERROUT, TEE, local
from plumbum.commands import BaseCommand
from plumbum.commands.processes import CommandNotFound, ProcessExecutionError

from agent_profile.errors import EngineError

if TYPE_CHECKING:
    from agent_profile.scope import Scope

GH_NOISY: tuple[str, ...] = (
    # The boilerplate gh skill install prints on every one of the two calls it
    # gets per skill (live-verified against gh 2.102 on 2026-11-30). Filtering
    # these out keeps the activation to the per-install verdict lines (stdout
    # only) and whatever gh says for the first time - errors, upgrade notices.
    r"^Using ref ",
    r"^Note: found ",
    r"^! Skills are not verified by GitHub",
    r"^! Skills may contain prompt injections",
    r"^  Review installed content before use:",
    r"^    gh skill preview ",
    r"new release of gh",  # gh's own upgrade notice
    r"^[ \t]*[│├└]",  # file-tree lines, box-drawing glyph at any indent
    r"^  [^ /]+/$",  # the file-tree root line, `  <skill>/`
    r"^$",  # the blank separators around the banner and the tree
)

AGENT_TARGETS: Mapping[str, tuple[str, str]] = {
    # `gh skill install --agent` value -> project skill dir it installs into.
    "universal": (".agents", "skills"),  # read by ECA, Codex and OpenCode
    "claude-code": (".claude", "skills"),  # Claude Code reads only this one
}

SKILL_ROOTS: tuple[tuple[str, str], ...] = tuple(AGENT_TARGETS.values())


def skill_of(path: str) -> str | None:
    """The skill an installed state path is the dir of, None for a rule file:
    its leading components are an agent's skills dir from SKILL_ROOTS, and its
    tail is the skill dir gh named after SKILL.md's frontmatter name."""
    parts = tuple(path.split("/"))
    return parts[-1] if parts[:-1] in SKILL_ROOTS else None


def noise_filter() -> BaseCommand:
    """`sed` dropping every line matching GH_NOISY; it is the stage gh's output
    pipes into. It always exits 0, so unlike `grep -v` (exit code 1 when it
    drops every line) it cannot poison the pipeline's retcode verification,
    which checks every stage."""
    scripts = [f"/{p.replace('/', chr(92) + '/')}/d" for p in GH_NOISY]
    return local["sed"]["-E", *[arg for script in scripts for arg in ("-e", script)]]


def commands(
    repo: str, skill: str, scope: "Scope", ref: str | None = None
) -> list[list[str]]:
    """One `gh skill install` argv per agent root; see install."""
    # gh's default scope is project, so it is only spelled out for user.
    extra = ["--scope", "user"] if scope.gh_scope == "user" else []
    pin = ["--pin", ref] if ref is not None else []
    return [
        ["gh", "skill", "install", repo, skill, *pin, "--agent", agent, *extra]
        for agent in AGENT_TARGETS
    ]


def pipeline(argv: Sequence[str], scope: "Scope") -> BaseCommand:
    """One install call as a plumbum pipeline; see install."""
    extra_env = {"HOME": str(scope.root)} if scope.gh_scope == "user" else {}
    gh = local[argv[0]].with_cwd(scope.root).with_env(**extra_env)[tuple(argv[1:])]
    return ((gh < "/dev/null") >= ERROUT) | noise_filter()


def install(repo: str, skill: str, scope: "Scope", ref: str | None = None) -> str:
    """Install `skill` from GitHub `repo` into `scope`; return its dir name.

    With a `ref`, every call gets `--pin <ref>`, pinning the skill to that git
    tag, commit SHA or branch name; without one, gh picks the latest release
    tag, or the default branch's HEAD if there is none.

    Runs `gh skill install` once per agent in AGENT_TARGETS. Project scope runs
    in the project (gh installs at the enclosing git repo's root); home scope
    passes --scope user and HOME set to the scope root, so gh installs exactly
    where the scope says.

    Each call is one plumbum pipeline: gh reads /dev/null (`gh skill install`
    prompts whenever it can read stdin), its two streams merge with `2>&1` and
    pipe into noise_filter(), so the boilerplate never reaches the terminal
    while verdicts, errors and anything new gh says flow through the moment
    gh prints them. `& TEE` keeps that output live while handing back the
    retcode; plumbum verifies every pipeline stage, which in practice means it
    raises as soon as gh fails (sed cannot fail: it always exits 0)."""
    source = f"{repo}@{skill}#{ref}" if ref is not None else f"{repo}@{skill}"
    # gh installs into a dir named after SKILL.md's frontmatter `name`; profiles
    # keep that equal to the in-repo skill dir, and a `.../SKILL.md` path
    # targets its enclosing dir. Same rule as profile.ProfileEntry.dir_name,
    # kept local so the engine stays decoupled from the profile module.
    parts = skill.split("/")
    dir_name = parts[-2] if len(parts) > 1 and parts[-1] == "SKILL.md" else parts[-1]
    for argv in commands(repo, skill, scope, ref):
        try:
            _retcode, _stdout, _stderr = pipeline(argv, scope) & TEE
        except ProcessExecutionError as e:
            raise EngineError(
                f"{source}: {' '.join(argv)} failed with exit code {e.retcode}"
            ) from e
        except CommandNotFound as e:
            # The whole pipeline - gh and its noise_filter sed stage alike - is
            # constructed inside this try, so the missing program can be any of
            # them; name the one that actually is. (plumbum's CommandNotFound
            # carries the program it looked up, see its processes.py.)
            if e.program == "gh":
                raise EngineError(
                    f"{source}: gh not found on PATH; "
                    "install the GitHub CLI (a version with `gh skill`)"
                ) from e
            raise EngineError(f"{source}: {e.program} not found on PATH") from e
    missing = [
        "/".join(parts) for parts in SKILL_ROOTS if not scope.root.join(*parts, dir_name).exists()
    ]
    if missing:
        raise EngineError(
            f"{source} did not install {dir_name} into {', '.join(missing)} "
            "(gh exited 0)"
        )
    return dir_name


def update_command(skills: Sequence[str], flags: Sequence[str]) -> list[str]:
    """The `gh skill update` argv for `update`."""
    return ["gh", "skill", "update", *skills, *flags]


def update(scope: "Scope", skills: Sequence[str], flags: Sequence[str]) -> int:
    """Run `gh skill update <skills> <flags>` in `scope`; return gh's exit code.

    One call covers every agent root (gh scans them all). The skill names are
    always given: in project scope gh also scans the user's home, which the
    names keep out. Unlike install, gh keeps the terminal and its output is
    unfiltered: it prompts for confirmation unless --all, exactly as when run
    by hand. Home scope sets HOME to the scope root, as install does."""
    argv = update_command(skills, flags)
    extra_env = {"HOME": str(scope.root)} if scope.gh_scope == "user" else {}
    try:
        gh = local[argv[0]].with_cwd(scope.root).with_env(**extra_env)[tuple(argv[1:])]
    except CommandNotFound as e:
        raise EngineError(
            "gh not found on PATH; install the GitHub CLI (a version with `gh skill`)"
        ) from e
    retcode, _stdout, _stderr = gh.run(retcode=None, stdin=None, stdout=None, stderr=None)
    return int(retcode)
