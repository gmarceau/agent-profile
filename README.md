# agent-profile

`agent-profile` switches a project between named sets of agent skills and ECA
rules. Skills are installed for ECA, Claude Code, Codex and OpenCode. One set
is the main everyday default, another a more
ambitious experiment. Activating a set installs its skills and rules into the
project. Deactivating it removes exactly what was installed and leaves
everything else alone.

### Relationship to gh skill

[`gh skill`](https://cli.github.com/manual/gh_skill) (in preview) is the
GitHub CLI's installer for agent skills. `gh skill install owner/repo skill`
fetches one skill from a GitHub repository and installs it for one agent.
`agent-profile` is a thin layer on top of `gh skill install` that adds what
it lacks:

- **Named sets.** A profile groups several skills under one name, so a
  single command installs all of them.
- **Several agents per skill.** `--agent` takes one value, so `agent-profile`
  runs one install per agent directory (see
  [Supported agents](#supported-agents)).
- **Rules.** `gh skill` only handles skills. `agent-profile` also installs ECA
  rule files alongside them.
- **Clean removal.** `agent-profile` records every file it creates and removes
  exactly those files, so you can try a set and then cleanly back it out.

Every skill install is still done by `gh skill install`. `agent-profile`
never fetches skills itself, and it never writes a skill into an agent's
directory itself. See [gh skill notes](#gh-skill-notes) for the behaviours
`agent-profile` relies on.

A feature comparison of `gh skill` with Vercel's `npx skills` is recorded in
bead `agent-2pa` (`bd show agent-2pa`); the `gh skill` half is checked, the
`npx skills` half is from memory and unverified.

### Scopes

`agent-profile` works in one of two scopes, and each scope has its own active
set:

| Scope             | Flag            | Root          | ECA rules dir                                              | State file                                        |
| ----------------- | --------------- | ------------- | ---------------------------------------------------------- | ------------------------------------------------- |
| project (default) | `-C <dir>`      | the project   | `<project>/.eca/rules/`                                    | `<project>/.agent-profile.json`                   |
| home              | `-g`/`--global` | `$HOME`       | `~/.config/eca/rules/`                                     | `~/.config/agent-profile/state.json`               |

The home rules dir is ECA's global rules directory. Both the rules and
agent-profile's own state always sit under `~/.config/`.

`-g` and `-C` are mutually exclusive.

In both scopes skills go into `.agents/skills/` and `.claude/skills/` under
the root (see [Supported agents](#supported-agents) for who reads them).
Project scope installs with `gh skill install --scope project`, home scope
with `--scope user`. A project-scope set is added on top of whatever the home
scope has installed.

**Project scope** is for experimenting: open a project, activate a set,
deactivate it when you're done, and your other projects stay unaffected.
The project is the git repository containing `-C` (or the current
directory), as it is for `gh skill`: run from a subdirectory, the set still
installs at the repo root, and the state file, `status` and `off` all use that
root. Outside a git repository, the project is the directory itself.

**Home scope** changes the skills every project sees. It differs from
project scope in two ways:

- `off` never removes directories in `~`. It deletes only the paths it
  recorded, and leaves `~/.agents/skills/`, `~/.claude/skills/`,
  `~/.config/eca/rules/` and their parents in place even when they end up
  empty.
- Rules go into ECA's global rules dir (`~/.config/eca/rules/`), next to any
  global rules you wrote yourself. A rule file of the same name there is a
  conflict, as in project scope. Other ECA configuration is never touched.

Rules are installed for ECA only, because `gh skill` has no way to deliver
rules to an agent. Claude Code, Codex and OpenCode still pick up the
project's conventions from `CLAUDE.md` or `AGENTS.md` as usual.

#### Migrating hand-made global skills

Skills you put in `~/.agents/skills/` or `~/.claude/skills/` by hand are
yours, and `agent-profile` never overwrites them. To bring them under a set:

1. Publish them (see [Publishing your own skills](#publishing-your-own-skills))
   and list them in a profile.
2. Run `agent-profile -g <set>`. The first activation fails and lists every
   existing copy as a conflict.
3. Delete those copies, then run `agent-profile -g <set>` again.

## Quick start

Prerequisites: `git`, `uv`, and the GitHub CLI `gh` 2.102 or later (the first
release with `gh skill`), logged in with `gh auth login`.

```sh
git clone https://github.com/gmarceau/agent-profile.git
cd agent-profile
uv run agent-profile -C ~/code/my-project main
```

`uv run` works without an install step. To put a persistent `agent-profile`
command on your `PATH`, run `uv tool install --editable .`.

## Usage

```sh
agent-profile                   # show the active set and what it installed
agent-profile <set>             # activate a set: install its skills and rules
agent-profile status            # show the active set and what it installed
agent-profile off               # remove everything the active set installed
agent-profile update [<skill>...] [--all] [--dry-run] [--force]
                                # sync the active set with its profile, then
                                # `gh skill update` its skills (see Update)
agent-profile -C <dir> <cmd>    # run against another project directory
agent-profile -g <cmd>          # run against the home scope ($HOME)
```

A scope (a project, or the home dir) can have only one active set at a time. Activating a set while
another one is active switches: `agent-profile` runs `off` for the active set
first, then activates the new one. Activating the set that is already active
does nothing.

Errors are printed to stderr and exit with status 2.

## How it works

Each set has two parts, both named after the set:

| Part   | Source                   | Installed to                                            |
| ------ | ------------------------ | ------------------------------------------------------- |
| Skills | `profiles/<set>.profile` | `<project>/.agents/skills/` and `<project>/.claude/skills/` |
| Rules  | `rules/<set>/*.md`       | `<project>/.eca/rules/` (home scope: `~/.config/eca/rules/`) |

`agent-profile` reads `profiles/` and `rules/` from
`~/.config/agent-profile`, where `~` is the invoking user's home. The
versioned sets themselves live outside the tool — in a dotfiles repo — and are
copied into the home dir once per machine.

### Supported agents

Every skill is installed with two calls, one per agent directory, because
`gh skill install --agent` takes a single value:

| `--agent`     | Installs to       | Read by               |
| ------------- | ----------------- | --------------------- |
| `universal`   | `.agents/skills/` | ECA, Codex, OpenCode, gptel |
| `claude-code` | `.claude/skills/` | Claude Code, OpenCode |

OpenCode reads both `.agents/skills/` and `.claude/skills/`, so it finds each
skill in two places under the same name. `gh skill` has many other agent
values, but most of them share `.agents/skills/` at project scope, so these
two cover every agent `agent-profile` supports.

### Activation

Cheap checks run before anything in the project changes. Activation stops if:

- the profile is missing or malformed (the active set, if any, stays active),
- one of the set's skills already exists in `.agents/skills/` or
  `.claude/skills/`, or
- one of the set's rule files already exists in the scope's rules dir
  (`.eca/rules/` in a project, `~/.config/eca/rules/` in home scope), or
- (project sets only) one of the set's skills is already installed in your
  home, in `~/.agents/skills/` or `~/.claude/skills/`, whether a home set put
  it there or you did. Agents would otherwise see the same skill twice, with
  possibly different contents: remove it from one of the sets. Home
  activation cannot know your projects, so it does not check them. A project
  whose root is `$HOME` itself (running without `-g` in `~`) gets the
  ordinary conflict check instead.

Every conflicting skill and rule, and every duplicate, is listed in a single
error. This is how
`agent-profile` never overwrites a file it did not create. (`gh skill` also
refuses to install over an existing skill, but it reports one conflict at a
time, after earlier skills are already installed.)

If another set is active, it is switched off next (see
[Deactivation](#deactivation)); the conflict checks then run against the
cleaned project.

It then installs each skill in order and copies the rule files. Last, it
writes the scope's state file (see [Scopes](#scopes)), holding the set's name
and a flat list of every path it installed, relative to the root: each
agent's copy of each skill directory, and each rule file. It also records
the ref of every skill the profile pinned, and `status` annotates each of
those skill dirs with `(pinned to <ref>)`.

Activation stops at the first failure and exits with status 2; nothing is
rolled back. The state file is still written, and lists everything installed
before the failure, plus any partial copy the failing install left behind
(the conflict check proved those paths did not exist before). Run
`agent-profile off` to clean up, then try again.

### Deactivation

`off` deletes each path listed in the state file that still exists. Then it
removes `.agents/skills/`, `.claude/skills/`, `.eca/rules/` and their parents
`.agents/`, `.claude/` and `.eca/`, deepest first, but only if each one is now
empty (project scope only: in home scope no directory is removed). Files you added inside those directories are never deleted. The state
file is deleted last, so if `off` fails or is interrupted, fix the cause and
run it again: it picks up where it left off.

Installed skills and rules are copies, not meant to be edited in place: `off`
deletes them whatever they contain. Keep your changes elsewhere (for example
in your own skill repository).

### Update

`update` refreshes the active set in place, in two steps:

1. It syncs the set with its profile file and rules dir: skills added to the
   profile are installed, skills dropped from it are removed, a skill whose
   `#ref` pin changed is reinstalled, and rule files are copied (new or
   changed) or removed (dropped). As in activation, the conflict checks run
   before anything is touched, and the state file is updated even after a
   failure. Re-pointing a skill at another repo or path is a no-op unless its
   `#ref` changes too: update reinstalls only what the pin bookkeeping sees
   (to re-point, change the `#ref`, or `off` and re-activate).
2. It runs `gh skill update` on the skills it left in place, with the same
   flags: gh compares each skill with its repository and re-downloads the
   ones that changed. A `checking N skills with gh skill update` line comes
   first, since gh lists the copy in each skill dir separately (two per
   skill). Its interface is gh's own
   ([`gh skill update`](https://cli.github.com/manual/gh_skill_update)): it
   asks for confirmation unless `--all`, `--force` re-downloads even
   up-to-date skills, and `--dry-run` only reports. `-g`/`-C` take the place
   of gh's `--dir`. `--unpin` is left out: pins come from the profile file,
   so edit the `#ref` there and run `update`. `update` exits with gh's exit
   code. gh skips a pinned skill with a terminal notice: a pinned skill
   refreshes when its `#ref` changes (and update reinstalls it then), never
   from `gh skill update` itself — `--force` does not override that.

With skill names, both steps only touch those skills, and rules are left
alone. With `--dry-run`, step 1 prints what it would do and changes nothing.

The state file has a format version. If it was written by an older
`agent-profile`, every command refuses to touch it: remove the files it lists
by hand, then delete the state file.

### Profiles

A profile lists one skill per line, and must list at least one. Blank lines
are ignored. A `#` starts a comment when it begins a line or follows
whitespace. Each line names a single skill from a GitHub repository, in one
of the forms `gh skill install` accepts for its skill argument, and may pin
it to a git ref:

```text
owner/repo@skill                        # the skill named <skill> in github.com/owner/repo
owner/repo@skills/prefix/skill          # or an exact in-repo path to the skill
owner/repo@skills/prefix/skill/SKILL.md # or any path ending in SKILL.md
owner/repo@skill#v1.2.0                 # optionally pinned to a git ref (tag, SHA, branch)
```

No other form is accepted. A whole repository (`owner/repo`), marketplace
skills (`@owner/skill`), npm packages and URLs are rejected, because
`agent-profile` must know where each skill will install before checking it
against what is already in the project. Entries whose tokens would install
into the same directory may appear only once per profile.

gh resolves the skill argument the way `gh skill install` does: a name is
matched against the frontmatter `name` field (not the directory name), and
when several skills share a name, gh installs the first one it finds — reach
a specific one with an exact path. The skill installs into a directory named
after that frontmatter `name`; keep it equal to the in-repo skill dir, which
is what standard collections do.

`#ref` pins the skill: agent-profile passes it to `gh skill install` as
`--pin <ref>`, and gh resolves a git tag, a commit SHA or a branch name
(checked against gh 2.102 with a full commit SHA, the default branch name
`main`, and a bogus SHA, which fails with gh's own `could not resolve
version` error). A ref may contain only `A-Z a-z 0-9 . _ / -` and cannot
start with `-`; anything else is rejected when the profile is parsed, chiefly
so a malformed ref is never swallowed by the comment rules. The pin is
recorded in the state file, and `status` annotates each pinned skill dir
with `(pinned to <ref>)`. An unpinned skill
is gh's choice: the repository's latest release tag, or the default branch's
HEAD if there is none.

Activation parses the whole profile before touching the project, so a bad
line fails fast with its line number.

### Rules

When a set is activated, each Markdown file in `rules/<set>/` is copied into
`<project>/.eca/rules/`, or ECA's global rules dir in home scope (see
[Scopes](#scopes)). Rules are optional: if a set has no rules directory,
no rules are installed.

## Publishing your own skills

To share your skills, put them in a GitHub repository that uses the same
collection layout as [`anthropics/skills`](https://github.com/anthropics/skills):

```text
skills/<skill>/SKILL.md
```

Then add `owner/repo@skill` lines for its skills to a profile. Repositories
from other people work the same way.

`gh skill install` finds skills by the `skills/*/SKILL.md` convention of the
[Agent Skills specification](https://agentskills.io/specification), "including
when the `skills/` directory is nested under a prefix (e.g.
`terraform/code-generation/skills/...`)" (from `gh skill install --help`).
Keep in mind (pinned by `tests/test_discovery.py`):

- `@skill` matches the **`name` field in the frontmatter**, not the directory
  name, and the skill is installed into a directory with that name. Keep the
  two the same.
- A flat `<skill>/SKILL.md` at the root of the repository is also found, but
  only one level down: `tools/<skill>/SKILL.md` is not. Use the collection
  layout.
- Skills under hidden directories, such as `.claude/skills/` or
  `.agents/skills/`, are skipped. gh only installs them with
  `--allow-hidden-dirs`, which `agent-profile` never passes.
- A skill that gh can't find makes the install fail, and activation fails
  with it.

## gh skill notes

`agent-profile` relies on these behaviours of `gh skill install`, checked
against gh 2.102:

- **It is a preview.** `gh skill` is marked as a preview in the GitHub CLI,
  so its flags and output may change between gh releases.
- **One `--agent` per call.** Installing for several agent directories takes
  one call each (see [Supported agents](#supported-agents)). Without
  `--agent`, a non-interactive call installs for GitHub Copilot only.
- **It refuses an existing skill.** Without `--force`, it won't install over a
  skill directory that already exists. `agent-profile` checks for conflicts
  itself before installing anything anyway (see [Activation](#activation)),
  and never passes `--force`.
- **Installed skills are marked.** Each installed `SKILL.md` gains source
  tracking metadata in its frontmatter (the source repository and version),
  so it is not a byte-for-byte copy of the original.
- **Unpinned means latest release.** With no version, it installs from the
  latest tagged release, or from the default branch's HEAD if there is none.
- **The skill argument takes a name or an exact path.** agent-profile passes
  a profile's token through verbatim; gh matches a name by frontmatter and
  resolves exact paths without a full repo traversal.
- **`--pin` resolves a tag, a SHA or a branch.** A `#ref` in the profile is
  passed through as `--pin <ref>`.
- **It prompts when it can.** `agent-profile` closes stdin on every call so
  `gh` never stops to ask a question.
- **The boilerplate is filtered out.** gh prints the same injection banner,
  file tree and `Using ref` lines on every install — twice per skill here.
  agent-profile merges each call's streams `2>&1` and pipes them through a
  `sed` filter, so that boilerplate never shows; the verdict line for each
  install, gh's errors, and anything new gh says still show the moment gh
  prints them.

## Development

Requires Python 3.12 or later and [go-task](https://taskfile.dev).

```sh
task check   # offline checks: pytest, then mypy --strict
task live    # smoke test against the real gh and GitHub (needs network)
```

Work on this tool is tracked in beads under `dotfiles-cvq` (v0),
`dotfiles-gv1` (multi-agent skills) and `dotfiles-83w` (moving to gh skill).

## License

GPL-3.0-or-later; see [LICENSE](LICENSE).
