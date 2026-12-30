
<div align="center">
  <img src="docs/images/XTS_Logo_250.png" alt="XTS Logo"/>
</div>


# XTS Core

**eXtendable Task Syntax (XTS)**

XTS is a flexible, declarative command orchestration system for embedded and developer workflows. It replaces ad-hoc scripts with structured, reusable, and readable command definitions written in YAML, making complex command workflows consistent, discoverable, and easy to maintain.

---

## Table of Contents

- [Why XTS?](#why-xts)
- [Features](#features)
- [Use Cases](#use-cases)
- [Installation](#installation)
- [Alias Management & Usage](#alias-management--usage)
- [Example .xts File](#example-xts-file)
- [Using xts with AI agents](#using-xts-with-ai-agents)
- [Contributing](#contributing)
- [License](#license)

---

## Why XTS?

- **Unified Command Interface:** One consistent way to run test, build, and utility commands.
- **Human-Readable YAML:** Easy to define, review, and update command logic.
- **Discoverable & Structured:** No need to memorize scripts—`xts <alias> --help` shows all available commands for an alias.
- **Extensible:** Add new commands or workflows by editing or adding `.xts` files and managing aliases.
- **Reduces Errors:** Encourages reuse of tested command patterns, reducing manual mistakes.

## Features

- **Alias-Only Usage:** All XTS command execution is routed through an alias. Direct discovery of .xts files in the current directory is no longer supported.
- **Declarative YAML Configuration:** Define commands in portable, version-controlled `.xts` files.
- **Command Grouping:** Organize commands into logical sections (e.g., `run`, `build`).
- **CLI Access:** Use `xts <alias> <group> <command>` to execute defined commands directly.
- **Plugin Support:** Extend XTS with Python plugins (see `src/xts_core/plugins`).
- **Resource Awareness:** Integrates with external tools (e.g., Allocator Client) for hardware resource management.
- **Linux Support:** Designed for Linux environments (Python 3.10+ required).

## Use Cases

- **Embedded Testing:** Run hardware/software tests across devices or setups.
- **Build Automation:** Standardize how code is compiled or packaged.
- **System Utilities:** Automate setup tasks like logging, flashing, or cleanup routines.
- **Developer Workflows:** Save time with shortcuts for repetitive development commands.

## Installation

### Requirements
- Python 3.10 or above
- Linux OS

### Install Steps
```sh
pip install git+https://github.com/rdkcentral/xts_core.git@master
xts-install
```
After installation, the `xts` binary is placed in `$HOME/.xts/bin/`. Add this to your PATH:
```sh
export PATH="$HOME/.xts/bin:$PATH"
```
To make this permanent:
```sh
echo 'export PATH="$HOME/.xts/bin:$PATH"' >> ~/.bashrc
```

### Windows
xts runs on Windows with [uv](https://docs.astral.sh/uv/) and [Git for Windows](https://git-scm.com/download/win), whose bash runs the commands. `xts-install` is not needed:
```powershell
winget install --source winget Git.Git astral-sh.uv
uv tool install git+https://github.com/rdkcentral/xts_core.git@master
uv tool update-shell
```
Open a new terminal to use it. A command that calls a program Windows does not have, such as `sudo` or `apt`, fails as it would in Git Bash.

## Alias Management & Usage

All XTS usage is now via **aliases**. You must add an alias for each .xts file (local or remote) you want to use. Direct usage of .xts files in the current directory is not supported.

### Adding Aliases

- **From a local file:**
  ```sh
  xts alias /path/to/yourfile.xts [--name myalias]
  # or
  xts alias add /path/to/yourfile.xts [--name myalias]
  ```
- **From a remote URL:**
  ```sh
  xts alias https://example.com/yourfile.xts [--name myalias]
  # or
  xts alias add https://example.com/yourfile.xts [--name myalias]
  ```
- **From a repo folder (one alias for the repo's own file):**
  ```sh
  cd ut-core
  xts alias add ut .
  # the same as: xts alias add . --name ut
  ```
  The folder's file is `<name>.xts`, or its only `.xts` file, in the folder or its `xts/` folder. Commands from a file added from disk get `XTS_FILE_DIR`, the folder the file came from, so they can run scripts kept beside it with nothing installed.
- **From a directory of several files (adds each .xts file):**
  ```sh
  xts alias add /path/to/dir/ --name prefix
  # aliases will be named as prefix/filename
  ```

A file that is not valid YAML, or has no commands, is refused. `xts alias refresh` makes the same check and keeps the last working copy.

### Running a Setup Command on Add

A file can name one of its own commands to run straight after it is added or refreshed, with a top-level `on_add` key:

```yaml
on_add: skills install
skills:
  install:
    description: Install the skills
    command: ./install-skills.sh
```

`xts alias add` and `xts alias refresh` show the command and ask before running it; `--yes` runs it without asking. With no terminal to ask on, xts prints the command to run instead. Declining leaves the alias added; a failing command makes `alias add` or `alias refresh` exit with its code. `xts validate` checks that `on_add` names a command in the file.

```sh
xts alias add https://example.com/core.xts --name core --yes
```

An alias cannot take the name of a built-in (`alias`, `create`, `demo`, `migrate`, `validate`). One stored by an earlier release is ignored with a warning; remove it with `xts alias remove <name>`.

### Listing Aliases

```sh
xts alias list
```

An alias whose local file has been edited is marked `(changed)`, and one whose file has gone is marked `(missing)`. Running a changed alias prints a warning and uses the copy you added. Add `--check` to also check aliases added from a URL.

### Knowing When an Alias Is Out of Date

An alias runs the copy of its `.xts` file you added. The file can change after that, and so can anything it pulls in: a skill, a script, another `.xts`.

**Once a day**, the first time you run an xts command, xts compares each alias's file with the URL or path you added it from, and tells you in one short message on stderr:

```text
$ xts core skills status
xts: updates available (checked once a day; xts alias list --check shows more):
  core: its file has changed. Run: xts alias refresh core
...
```

The daily check runs nothing from any alias and fetches only the URL each alias was added from. It gives up after 10 seconds, stays quiet when you are offline, and never changes a command's output or exit code. `xts alias list` skips it. Set `XTS_NO_UPDATE_CHECK=1` to turn it off.

**`xts alias list --check`** does more, because you asked for it:

```mermaid
flowchart TD
    A["Your alias<br/>(core)"] --> F["1. Its .xts file<br/>has the file at its URL or path changed?"]
    A --> S["2. Its sources:<br/>has any URL it lists changed?"]
    S --> X["another .xts in sources:<br/>its own sources are checked too"]
    A --> C["3. Its check command<br/>anything it says needs updating"]
```

1. **The `.xts` file itself**, as above.
2. **Its `sources:`.** Every URL the file lists under `sources:` is fetched (redirects are not followed). The first fetch after you add or refresh the alias is remembered, and later ones are compared with it. If a source is itself an `.xts` file, its own `sources:` are checked too, so the whole tree is covered.
3. **Its `check` command.** If the file has a top-level `check` command, xts runs it exactly as `xts <alias> check` would and shows what it prints. Use it for state only the alias knows, such as which skills it installed and whether they have moved.

```yaml
sources:                       # what this file depends on: any URL, a file or a folder
  - https://example.com/tools/SKILL.md
  - https://example.com/tools/workflow.xts
check:
  description: Say what needs updating; print nothing when all is current
  command: ./check-skills.sh
```

A GitHub folder is watched through its API URL (`https://api.github.com/repos/<owner>/<repo>/contents/<folder>?ref=<branch>`), which changes whenever any file in it does.

### Removing Aliases with Missing Files
```bash
xts alias clean        # lists them, then asks
xts alias clean --yes  # does not ask
```

### Removing an Alias

```sh
xts alias remove myalias
```

### Refreshing an Alias (re-download or re-copy from original source)

```sh
xts alias refresh myalias
```

### Using an Alias to Run Commands

Once an alias is added, use it as the first argument to XTS:

```sh
xts myalias <group> <command> [args...]
# Example (if your .xts file has a 'run' group and 'hello_world' command):
xts myalias run hello_world
```

To see available commands for an alias:
```sh
xts myalias --help
```

### Options for Running a Command

These go before the alias name:

| Option | Effect |
|---|---|
| `--dry-run` | Print the shell commands that would run, with passthrough arguments filled in, and run nothing. Needs no confirmation or credentials |
| `--json` | Print the result as JSON on stdout: alias, command, arguments, exit code, duration and each shell line's stdout, stderr and timing. The command's own output goes to stderr. Credentials show as `***`. Works with `--dry-run` |
| `--timeout SECONDS` | Stop each shell line that runs longer than this, with everything it started. xts exits 124 |
| `--hang-after SECONDS` | Stop each shell line that prints nothing for this long. xts exits 124 |
| `--yes` | Run a command marked destructive without asking |

```sh
xts --dry-run myalias run hello_world
xts --json --timeout 600 myalias test core
```

Options after the command name belong to the command. Lines a command prints starting `XTS-PROGRESS` or `XTS-HEARTBEAT` go to stderr, and an `XTS-EXPORT NAME=value` line sets `NAME` for the commands after it in the same list; it isn't printed.

### Menus

`xts` lists your aliases and the built-in commands. `xts <alias>` and `xts <alias> <group>` list what is inside, and exit with code 2 because no command ran; add `--help` to exit with 0. A group is marked `▸` with how many commands it holds.

`xts <alias> --tree`, or `xts <alias> <group> --tree`, shows every group and command below it at once, and exits with 0:

```
xts cec
├── build ▸   Build the VTS binaries (3 commands)
│   ├── linux   Build for a Linux target with the host compiler
│   ├── arm     Build for an Arm target; source the cross toolchain first
│   └── clean   Remove the test objects
└── test ▸    HDMI-CEC VTS suites (2 commands)
    ├── core      L1-L2: every HAL function, on a device with no CEC device connected
    └── scripts   L1: the host scripts' exit codes, with no device
```

In a terminal, commands are cyan, groups yellow, a leading test level such as `L1-L2:` magenta, and hints dim. Output is plain text when piped or when `NO_COLOR` is set.

An alias is shown with the `description` at the top of its `.xts` file, or with the file's location when it has none:

```yaml
description: Tools for the demo board
run:
  ...
```

### Validate an .xts File

Use the built-in validator to check YAML syntax for an `.xts` file without running it:

```sh
xts validate /path/to/file.xts
```

It checks the YAML, the structure and every key xts owns, prints the schema the file is read as, and warns about keys newer than the file's `requires`. It exits `0` for valid files and `1` for invalid ones.

### Migrate an .xts File

`xts migrate` rewrites a file to the newest schema. It shows a diff first and writes only after you confirm, or with `--yes`; `--dry-run` shows the diff and writes nothing.

```sh
xts migrate /path/to/file.xts
```
### Interactive Demo

A new interactive demo command is available to guide first-time users through alias setup and execution:

```sh
xts demo
```

It will add a sample alias from `examples/hello_world.xts`, list the alias, and execute the example `hello_world` command.

### Tab Completion

In bash, press Tab to complete aliases, groups and commands. Installing xts installs it; open a new terminal to use it. It needs the `bash-completion` package.

- `pip install --user`, or into the system, works on its own.
- `uv tool install`, `pipx` or a virtual environment works on its own with bash-completion 2.12 or later. With an older one, such as Ubuntu 24.04's 2.11, run `xts-install` once.

## Example .xts File

```yaml
run:
  hello_world:
    command: echo "hello world"
    description: Print hello world in stdout
  echo_passthrough:
    description: Print all arguments passed after echo_passthrough.
    command: echo $@
    params:
      passthrough: true
  example:
    description: Example of how nested commands work.
    nested:
      description: Run the nested command.
      command: echo "This is the nested command"
    list:
      description: Run a list of commands
      command:
        - echo "These"
        - echo "are"
        - echo "separate"
        - echo "echoes"
    list_passthrough:
      description: Run each command listed, substituting the extra args in.
      command:
        - echo "echo 1"
        - echo "$@"
        - echo "echo 2"
        - echo "$@"
      params:
        passthrough: true
```

## The .xts Format

### Schema versions

A file declares its schema with `schema: xts/<major>`. A file without it is a legacy file and is read as `xts/1`, so files written for earlier releases run unchanged.

| Rule | Behaviour |
|---|---|
| Within a major | Changes only add: new optional keys and new commands |
| Renaming, removing or changing the meaning of a key | Needs a new major, with its own loader; older majors keep loading |
| File declares a newer major than this xts reads | Refused, with the command to upgrade xts |
| Dropping an old major | Deprecated with a warning for at least one minor release first |

Each major is published as a JSON Schema for editors and for `xts validate`: [`src/xts_core/schema/xts-1.json`](src/xts_core/schema/xts-1.json). To check as you type in VS Code, map `*.xts` to YAML and add `# yaml-language-server: $schema=<URL of xts-1.json>` as the file's first line.

### Keys xts owns

Every other key is metadata: it may hold a scalar, list or map, tools can read it, and xts ignores it at run time. [`examples/format_features.xts`](examples/format_features.xts) uses each key below.

| Key | Where | Value | Effect |
|---|---|---|---|
| `schema` | top level | `xts/1` | Schema the file is written in |
| `requires` | top level | `{xts: ">=2.1.0", python: [...]}` | xts refuses to add, refresh or run the file when its version does not match |
| `command` | command | string, or list run in order | Makes the map a command |
| `description` | group, command | string | Help text |
| `params` | command | `{passthrough: true}` | Arguments after the command become its shell arguments: write `"$@"` to pass them on with their quoting |
| `safety` | file, group, command | `safe` or `destructive` | A destructive command asks before it runs and is marked `(destructive)` in help; `--yes` skips the question |
| `credentials` | file, group, command | `{NAME: {from: env\|file\|keyring, required: true}}` | Checked before the command runs, put in its environment, shown as `***` in output |
| `inputs` | command | list of `{name, type, required, help}` | Describes the command's parameters for agents and tools |
| `timeout` | command | seconds | Each shell line of the command is stopped after this long, with everything it started; xts exits 124. `--timeout` overrides it |
| `env`, `env_file` | file, group, command | `{NAME: value}`; path or list of paths | Set for the command; inner levels override outer ones, and `${VAR}` expands. `env_file` paths are read from the `.xts` file's folder |
| `functions` | file | `name: {command: text}` | Reusable snippets for yaml_runner, used inside a command as `{{name}}`. Not commands themselves, and not listed as commands |
| `exports` | command | list of variable names | Names the variables the command sets with `XTS-EXPORT NAME=value` lines, for readers and tools. Every such line sets its variable for the commands after it in the same list |

`--yes` goes before the alias (`xts --yes myalias device flash`) or anywhere after a destructive command. Without `--yes` and without a terminal to ask on, a destructive command is refused. `--dry-run`, `--json`, `--timeout` and `--hang-after` go before the alias. Any other option goes after the command: one placed between the alias and the command is refused and nothing runs. `xts <alias> <group> <command> --help` shows help without asking or needing credentials.

Credential sources: `from: env` reads the variable of the same name (or `var:`), `from: file` reads `path:` as it is, dropping only one line ending at the end, and `from: keyring` reads the system keyring (`service:`, default `xts`; `username:`, default the credential name). A declared credential that is not found (an optional one) is removed from the command's environment, so the command never inherits an unmasked value of that name from your shell.

A legacy file that breaks these rules still runs, with a warning, and keeps the `safety` and `credentials` it declares correctly; a command whose `credentials` are malformed is refused, as they could not be masked. A file that declares `schema:` must pass them all.

### Optional packages

xts does not install these. Install one only to use its feature.

| Package | Licence | Used for |
|---|---|---|
| `jsonschema` (`pip install xts[schema]`) | MIT | `xts validate` also checks the file against the published JSON Schema |
| `keyring` (`pip install xts[keyring]`) | MIT | Credentials with `from: keyring` |

## Using xts with AI agents

The repository ships an agent skill, [skills/xts/SKILL.md](skills/xts/SKILL.md), that teaches AI coding agents how to find, run and write `.xts` test suites. To install it, copy the `skills/xts` folder into `~/.claude/skills/` or `~/.agents/skills/`, or into a repository's `.agents/skills/`:

```bash
mkdir -p ~/.agents/skills
cp -r skills/xts ~/.agents/skills/
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines.

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE).
