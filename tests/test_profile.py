import os
from pathlib import Path

import pytest
from plumbum import LocalPath

from agent_profile.errors import CLIError, ConfigError
from agent_profile.profile import ProfileEntry, load_profile, parse_profile


def _home(tmp: LocalPath, **profiles: str) -> LocalPath:
    (tmp / "profiles").mkdir()
    for name, text in profiles.items():
        (tmp / "profiles" / f"{name}.profile").write(text)
    return tmp


def test_comments_and_blank_lines_are_ignored() -> None:
    profile = parse_profile(
        "demo",
        "# heading comment\n"
        "\n"
        "   \n"
        "owner/repo@one   # trailing comment\n"
        "  # indented comment\n"
        "other/repo@two\n",
    )
    assert profile.name == "demo"
    assert [(e.line, e.source) for e in profile.entries] == [
        (4, "owner/repo@one"),
        (6, "other/repo@two"),
    ]


def test_pinned_source_parses_to_a_ref() -> None:
    # A `#` glued to the skill names a git ref (tag, SHA or branch), passed to
    # gh as --pin; the same `#` after whitespace is a comment.
    (entry,) = parse_profile("demo", "owner/repo@skill#v1.2\n").entries
    assert entry == ProfileEntry(line=1, repo="owner/repo", skill="skill", ref="v1.2")
    assert entry.source == "owner/repo@skill#v1.2"


@pytest.mark.parametrize(
    "ref",
    [
        "v1.2",
        "e4bb5d960d87126ff3b3a8af1a104b7db67560ba",  # a full commit SHA
        "dev",
        "1.1.2-rc.1",
        "wip/dev",
        ".hidden",
        "under_score",
    ],
)
def test_ref_charset(ref: str) -> None:
    (entry,) = parse_profile("demo", f"owner/repo@skill#{ref}\n").entries
    assert entry.ref == ref


@pytest.mark.parametrize(
    "bad",
    [
        "owner/repo@skill#",  # empty ref
        "owner/repo@skill#-v1",  # a leading - would look like a gh flag
        "owner/repo@skill#v1 junk",  # not a comment (# is glued to the skill)
        "owner/repo@skill#ac#b",  # a ref cannot contain another #
        "owner/repo#dev",  # no @skill: rejected, never silently eaten as a comment
    ],
)
def test_bad_ref_forms_are_rejected(bad: str) -> None:
    with pytest.raises(ConfigError) as excinfo:
        parse_profile("demo", bad + "\n")
    message = str(excinfo.value)
    assert bad.split(maxsplit=1)[0] in message
    assert "owner/repo@skill" in message


def test_hash_after_whitespace_is_still_a_comment() -> None:
    profile = parse_profile(
        "demo", "a/b@one#v1  # trailing\n" "c/d@two   # mentions ref syntax like a/b@x#v1\n"
    )
    assert [e.source for e in profile.entries] == ["a/b@one#v1", "c/d@two"]


def test_entry_model() -> None:
    (entry,) = parse_profile("demo", "my.org/repo_name@skill-1\n").entries
    assert entry == ProfileEntry(line=1, repo="my.org/repo_name", skill="skill-1")
    assert entry.source == "my.org/repo_name@skill-1"
    assert entry.dir_name == "skill-1"


@pytest.mark.parametrize(
    ("token", "dir_name"),
    [
        # gh's own argument forms, passed through verbatim (gh 2.102 --help):
        ("copilot/skill-name", "skill-name"),  # namespaced: gh matches this by name
        ("skills/skill-name", "skill-name"),  # exact in-repo path
        ("skills/author/skill-name", "skill-name"),  # -> dir named by frontmatter name
        ("packages/agent-skills/code-review", "code-review"),
        ("skills/one/twin/SKILL.md", "twin"),  # SKILL.md suffix: its enclosing dir
        ("dot.y-bit_1/ok", "ok"),
        ("./relative", "relative"),
    ],
)
def test_the_skill_part_takes_gh_s_argument_forms(token: str, dir_name: str) -> None:
    # Parity with `gh skill install <repo> <skill>`: the same token gh accepts,
    # verbatim; entries derive the installed dir from its last component.
    (entry,) = parse_profile("demo", f"owner/repo@{token}\n").entries
    assert entry.skill == token
    assert entry.dir_name == dir_name


def test_entries_installing_the_same_dir_are_duplicates() -> None:
    with pytest.raises(ConfigError) as excinfo:
        parse_profile("demo", "a/b@prefix/twin\nc/d@twin\n")
    message = str(excinfo.value)
    assert "twin" in message and "line 2" in message and "line 1" in message


@pytest.mark.parametrize(
    "bad",
    [
        "owner/repo",  # whole repo: skill name unknown, so collisions are uncheckable
        "@facebook/verify",  # marketplace
        "npm:@company/skills@1.1.2",  # npm
        "https://github.com/org/repo",  # URL
        "git@github.com:team/private-repo.git",
        "just-a-name",
        "./local/dir",
        "/abs/dir",
        "owner/repo/extra@skill",
        "owner/repo@",
        "owner/repo@a@b",
        "owner/repo@skill extra-token",
    ],
)
def test_rejected_source_forms_name_line_and_expected_form(bad: str) -> None:
    with pytest.raises(ConfigError) as excinfo:
        parse_profile("demo", "# ok\nowner/repo@ok\n" + bad + "\n")
    message = str(excinfo.value)
    assert "line 3" in message
    assert bad.split()[0] in message
    assert "owner/repo@skill" in message


def test_same_skill_twice_is_rejected() -> None:
    with pytest.raises(ConfigError) as excinfo:
        parse_profile("demo", "a/b@dup\nc/d@other\ne/f@dup\n")
    message = str(excinfo.value)
    assert "line 3" in message and "line 1" in message and "dup" in message


def test_empty_profile_is_rejected() -> None:
    with pytest.raises(ConfigError) as excinfo:
        parse_profile("demo", "# only comments\n\n")
    assert "no sources" in str(excinfo.value)


def test_load_profile_reads_from_home(tmp: LocalPath) -> None:
    home = _home(tmp, ambitious="owner/repo@one\nother/repo@two\n")
    profile = load_profile(home, "ambitious")
    assert [e.source for e in profile.entries] == ["owner/repo@one", "other/repo@two"]


def test_unknown_set_lists_available_sets(tmp: LocalPath) -> None:
    home = _home(tmp, conservative="a/b@x\n", ambitious="c/d@y\n")
    with pytest.raises(ConfigError) as excinfo:
        load_profile(home, "wild")
    message = str(excinfo.value)
    assert "wild" in message
    assert "ambitious, conservative" in message


def test_unknown_set_with_no_profiles_at_all(tmp: LocalPath) -> None:
    with pytest.raises(ConfigError) as excinfo:
        load_profile(tmp, "wild")
    assert "no profile sets in" in str(excinfo.value)
    assert "<set>.profile" in str(excinfo.value)


@pytest.mark.parametrize("name", ["../escape", "a/b", "", ".hidden", "Has Space"])
def test_set_names_cannot_escape_profiles_dir(tmp: LocalPath, name: str) -> None:
    _home(tmp, ok="a/b@x\n")
    with pytest.raises(ConfigError):
        load_profile(tmp, name)


def test_profile_path_pointing_at_a_directory_raises_config_error(tmp: LocalPath) -> None:
    home = _home(tmp, ok="a/b@x\n")
    (home / "profiles" / "funky.profile").mkdir()
    with pytest.raises(ConfigError) as excinfo:
        load_profile(home, "funky")
    assert "funky" in str(excinfo.value)


@pytest.mark.skipif(os.geteuid() == 0, reason="root may read chmod-000 files")
def test_unreadable_profile_file_raises_config_error(tmp: LocalPath) -> None:
    home = _home(tmp, locked="a/b@x\n")
    os.chmod(str(home / "profiles" / "locked.profile"), 0o000)
    with pytest.raises(ConfigError) as excinfo:
        load_profile(home, "locked")
    message = str(excinfo.value)
    assert "cannot read profile 'locked'" in message
    assert "locked.profile" in message


def test_profile_with_invalid_utf8_raises_config_error(tmp: LocalPath) -> None:
    home = _home(tmp)
    Path(str(home / "profiles" / "bad.profile")).write_bytes(b"owner/repo@one\n\xff")
    with pytest.raises(ConfigError) as excinfo:
        load_profile(home, "bad")
    message = str(excinfo.value)
    assert "cannot read profile 'bad'" in message
    assert "bad.profile" in message


def test_config_error_is_a_cli_error() -> None:
    assert issubclass(ConfigError, CLIError)
