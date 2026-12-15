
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
- **From a directory (adds all .xts files in the directory):**
  ```sh
  xts alias /path/to/dir/ [--name prefix]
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

### Listing Aliases

```sh
xts alias list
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

This command reports syntax errors clearly and exits with code `0` for valid files or `1` for invalid files.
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
