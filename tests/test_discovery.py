"""Pins gh skill's discovery rules, which README "Publishing your own skills"
states. Runs the real `gh skill install --from-local` (offline; gh documents
that local discovery uses the same conventions as remote repositories) on a
throwaway repo built per test. Built in tmp rather than under tests/fixtures
so no `.claude/skills` tree sits inside this checkout."""

import subprocess

import pytest
from plumbum import LocalPath, local

LAYOUTS = {
    # SKILL.md location -> frontmatter name
    "skills/collection/SKILL.md": "collection",
    "flat/SKILL.md": "flat",
    "tools/two-deep/SKILL.md": "two-deep",
    "terraform/code-generation/skills/nested/SKILL.md": "nested",
    "skills/dir-name/SKILL.md": "frontmatter-name",
    ".claude/skills/hidden/SKILL.md": "hidden",
}


@pytest.fixture
def source(tmp: LocalPath) -> LocalPath:
    src = tmp / "src"
    for rel, name in LAYOUTS.items():
        md = src / rel
        md.dirname.mkdir()
        md.write(f"---\nname: {name}\ndescription: test skill {name}\n---\nbody\n")
    local["git"]("init", "-q", str(src))
    return src


def install(source: LocalPath, dest: LocalPath, skill: str) -> bool:
    """True when gh installed `skill`; it exits non-zero when it finds none."""
    result = subprocess.run(
        ["gh", "skill", "install", str(source), skill, "--from-local", "--dir", str(dest)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
    )
    return result.returncode == 0


@pytest.mark.parametrize("skill", ["collection", "nested", "flat"])
def test_found_layouts_install_under_their_name(
    source: LocalPath, tmp: LocalPath, skill: str
) -> None:
    dest = tmp / "dest"
    assert install(source, dest, skill)
    assert (dest / skill / "SKILL.md").is_file()


def test_flat_layout_only_at_the_repo_root(source: LocalPath, tmp: LocalPath) -> None:
    assert not install(source, tmp / "dest", "two-deep")


def test_skill_is_matched_by_frontmatter_name_not_dir_name(
    source: LocalPath, tmp: LocalPath
) -> None:
    dest = tmp / "dest"
    assert not install(source, dest, "dir-name")
    assert install(source, dest, "frontmatter-name")
    assert (dest / "frontmatter-name" / "SKILL.md").is_file()


def test_hidden_dirs_are_skipped(source: LocalPath, tmp: LocalPath) -> None:
    assert not install(source, tmp / "dest", "hidden")
