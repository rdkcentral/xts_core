<!-- Source of the wiki page "How xts works". Edit it here; the wiki copy is overwritten. -->
<!--
Copyright 2026 RDK Management

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.

SPDX-License-Identifier: Apache-2.0
-->

# How xts works

This page describes xts_core 2.0.0 as it is on `develop`, and the work planned on top of it. Anything not built yet is marked **Planned** with its issue; in the diagrams, planned parts have a dashed outline.

## What xts is

```mermaid
flowchart LR
  person([Engineer]) --> xts
  ci([CI job]) --> xts
  agent([AI agent]) -.->|"MCP server, planned"| xts
  files[".xts files<br/>path, folder or URL"] -->|"xts alias add"| store
  xts["xts"] -->|"resolve alias"| store[("~/.xts/aliases.json<br/>~/.xts/cache/")]
  xts -->|"run()"| yr["yaml_runner"]
  yr --> shell["Shell commands<br/>build, test, curl, ssh"]
  classDef planned stroke-dasharray: 6 4,stroke:#888,color:#555
  class agent planned
```

xts is a general command runner. Anyone can use it, for anything, by writing commands into `.xts` files and adding those files as aliases. `xts <alias> <command path> [args]` then runs the shell commands that path names. xts holds nothing specific to testing: test suites, results and devices come from the files people register, not from xts itself.

The AI agent path is **Planned**: an MCP server in front of xts ([xts_core #84](https://github.com/rdkcentral/xts_core/issues/84)).

## The big picture of testing

Where this fits among everything that runs a test. The highlighted box is xts, the one command runner every part of testing goes through; dashed parts are planned.

```mermaid
flowchart LR
  subgraph who["Who runs tests"]
    direction TB
    dev(["Developer<br/>L1 to L4, before commit"])
    lrm(["Layer Release Manager<br/>L5, at the wall gate"])
    ci(["CI job"])
    agent(["AI agent<br/>over MCP, xts_core #84"])
  end
  xts["xts<br/>one command runner<br/>for every framework"]
  subgraph host["Test host"]
    raft["ut-raft + python_raft<br/>drive the suite menu,<br/>rack config, consoles"]
  end
  alloc["XTS allocator<br/>books a device,<br/>gives it back"]
  subgraph box["Device: real in a rack, or vDevice (xts_allocator_server #42)"]
    direction TB
    suite["Suite binary<br/>ut-core + ut-control"]
    brick["Brick under test"]
    suite --> brick
  end
  results[("Results<br/>one file, ut-core #273")]
  dev --> xts
  lrm --> xts
  ci --> xts
  agent -.-> xts
  xts -->|"book, release"| alloc
  alloc -->|"slot"| box
  xts -->|"run suites"| raft
  raft -->|"console"| suite
  suite -.-> results
  classDef planned stroke-dasharray: 6 4,stroke:#888,color:#555
  classDef here fill:#fff3b0,stroke:#b8860b,stroke-width:3px
  class agent,results planned
  class xts here
```

## Inside xts_core

```mermaid
flowchart LR
  plugin["plugins/xts_allocator_client.py<br/>not reachable from the CLI"] -.->|"wiring: #59"| cli
  cli["xts.py<br/>parse first word,<br/>dispatch"] --> alias["xts_alias.py<br/>add, list, refresh, remove"]
  alias --> store[("~/.xts/aliases.json<br/>~/.xts/cache/")]
  cli --> validate["validate<br/>structure, shell quoting"]
  cli --> create["create.py<br/>write an .xts by prompts"]
  cli --> demo["demo.py<br/>guided tour"]
  cli -->|"run()"| yr["yaml_runner 2.2.0 (pinned)<br/>match, build, run"]
  install["install.py: xts-install<br/>binary, bash completion"]
  classDef planned stroke-dasharray: 6 4,stroke:#888,color:#555
  class plugin planned
```

| Built-in | What it does today |
|---|---|
| `xts alias add <path\|folder\|url> [--name n]` | Copies or downloads the file into `~/.xts/cache/` and maps the name to it in `~/.xts/aliases.json`. The default name is the file name without `.xts`; a folder adds every `*.xts` in it as `<folder>/<file>`. |
| `xts alias list` | Prints each alias and its source. |
| `xts alias refresh <name>` | Copies or downloads the file again from its source. |
| `xts alias remove <name>` (or `rm`) | Removes the mapping and deletes the cached copy. |
| `xts validate <file>` | Checks the YAML parses, every `command` is a string or list of strings with balanced shell quoting, and no other key holds a list. Warns about sections with no `command`. |
| `xts create [path]` | Writes a new `.xts` file from prompts. |
| `xts demo` | A guided tour of the commands above. |
| `xts-install` | Builds a single `xts` binary into `~/.xts/bin/` with PyInstaller and adds bash completion. |

The package also holds an allocator client plugin (`plugins/xts_allocator_client.py`, a `BaseXTSPlugin`). It is listed in the `XTS` class but nothing dispatches to it, so its commands cannot be reached from `xts`. Wiring it in, and moving it to the server's current `/allocate_slot` and `/deallocate_slot` routes, is **Planned** in [xts_core #59](https://github.com/rdkcentral/xts_core/issues/59). The allocator's own `.xts` file (below) does the same job today.

## .xts files

```yaml
test:
  description: Unit tests for this module
  core:
    description: "L1-L3: parser and runner"
    command: pytest tests/ $@
    params:
      passthrough: true
  list:
    description: List the suites
    command:
      - grep -E '^  [a-z_]+:$' test.xts
      - pytest --collect-only -q tests/
```

- A top-level key whose mapping contains a `command` somewhere below it is a command section; other top-level keys are ignored.
- Each nesting level is one word on the command line: `xts <alias> test core`.
- `command` is one shell string or a list run in order, stopping at the first failure.
- `params: {passthrough: true}` puts the remaining command-line words where `$@` appears.
- `description` is the help text.

`xts validate` rejects any list outside `command`, so a file carrying list-valued metadata fails today, including the repo's own `examples/hello_world.xts`. Accepting any extra key as metadata, with a reserved `inputs` key for typed arguments, is **Planned** in [xts_core #80](https://github.com/rdkcentral/xts_core/issues/80).

## Aliases and the cache

```mermaid
stateDiagram-v2
  direction LR
  [*] --> Registered: xts alias add (path, folder or URL)
  Registered --> Registered: xts alias refresh
  Registered --> Stale: source edited
  Stale --> Registered: xts alias refresh
  Registered --> [*]: xts alias remove
  Stale --> [*]: xts alias remove
```

xts runs only from the cached copy, so an edited source is stale until `xts alias refresh`. Re-adding a name overwrites its mapping.

| Source | Cached as |
|---|---|
| Local file | `~/.xts/cache/<name>.<hash of path>.xts` |
| URL | `~/.xts/cache/<file name>` |

Two URLs with the same file name share one cache file, so the second `alias add` replaces the first alias's commands: [xts_core #99](https://github.com/rdkcentral/xts_core/issues/99). This blocks one alias per allocator server until fixed.

**Planned** in [xts_core #90](https://github.com/rdkcentral/xts_core/issues/90): `alias add --replace` for install scripts, and `alias list` showing each alias's declared version. [xts_core #89](https://github.com/rdkcentral/xts_core/issues/89) lets a file declare the xts version it needs.

## How a command resolves and runs

```mermaid
%%{init: {"sequence": {"mirrorActors": false, "messageFontSize": 17, "actorFontSize": 17, "noteFontSize": 16}}}%%
sequenceDiagram
  actor U as User
  participant X as xts
  participant A as aliases.json
  participant C as cached .xts
  participant Y as yaml_runner
  participant S as /bin/sh
  U->>X: xts myproj test core -k foo
  X->>A: look up "myproj"
  A-->>X: ~/.xts/cache/test.HASH.xts
  X->>C: load YAML, keep sections holding a command
  X->>Y: YamlRunner(sections, program "xts myproj").run(args)
  Y->>Y: match "test core" in the command tree (engine)
  Y->>Y: put passthrough args where $@ is
  loop each entry of command, stop at first failure
    Y->>S: Popen(command, shell=True)
    S-->>Y: stdout and stderr streamed, exit code
  end
  Y-->>X: exit codes
  X-->>U: exits with the highest code
```

- xts reads the first word. A built-in (`alias`, `validate`, `create`, `demo`) runs directly; anything else must be an alias.
- xts pins yaml_runner 2.2.0 in `pyproject.toml` (and 2.0.0 in `requirements.txt`) and calls its `run()`, which returns only output and exit codes.
- Each command runs through `/bin/sh` with no timeout. Output is printed as it arrives and also captured.
- xts exits with the highest exit code of the commands that ran.

yaml_runner 2.3.0 already has `execute()`, which returns a result object per command, plus `{{name}}` arguments. **Planned**: yaml_runner 2.4.0 adds the final command string, start time, duration and timeouts to each result, `plan()` to build commands without running them, and the extra keys on each command node ([yaml_runner #25](https://github.com/rdkcentral/yaml_runner/issues/25), [#26](https://github.com/rdkcentral/yaml_runner/issues/26), [#27](https://github.com/rdkcentral/yaml_runner/issues/27)). xts then moves to `execute()` and gains `--json`, `--dry-run` and timeouts (exit code 124) in [xts_core #81](https://github.com/rdkcentral/xts_core/issues/81), with matching pins.

## Frameworks bring their own namespaces

```mermaid
flowchart TB
  proj["Your project<br/>test.xts per module"] -->|"xts alias add"| a1["xts repo-module"]
  alloc["Allocator server<br/>serves /allocator.xts"] -->|"xts alias add URL"| a2["xts allocator"]
  ut["ut-core<br/>xts/ut-core.xts<br/>skills/ut-core/"] -->|"template build.sh"| a3["xts ut-core"]
  raft["python_raft<br/>xts/raft.xts<br/>skills/python_raft/"] -->|"install script"| a4["xts raft"]
  core["xts_core<br/>data/core.xts"] -->|"xts-install"| a5["xts core"]
  classDef planned stroke-dasharray: 6 4,stroke:#888,color:#555
  class ut,raft,core,a3,a4,a5 planned
```

Each framework ships an `xts/<name>.xts` file and a `skills/<name>/` skill, and registers them under its own name when it is installed. Choosing the framework is all the setup there is; namespaces never overlap, and a short name such as `xts test` is just another alias of the same file. Your project's own commands go in your own `.xts` files, for example a `test.xts` per module, under your own aliases.

| Namespace | From | Holds | Status |
|---|---|---|---|
| `xts <repo>-<module>` | your `test.xts` | your suites | Works today |
| `xts allocator` (one per server) | the server's `/allocator.xts` | search, allocate, release, test lifecycle | `allocator.xts` is on [xts_allocator_server PR #31](https://github.com/rdkcentral/xts_allocator_server/pull/31), not yet merged |
| `xts ut-core` | `xts/ut-core.xts` in ut-core | results, flaky tests, coverage, affected tests | **Planned**: [ut-core #273](https://github.com/rdkcentral/ut-core/issues/273), [#275](https://github.com/rdkcentral/ut-core/issues/275) |
| `xts raft` | `xts/raft.xts` in python_raft | run merging, summaries, device details | **Planned**: [python_raft #246](https://github.com/rdkcentral/python_raft/issues/246) |
| `xts core` | `core.xts` shipped in xts_core | skills, doctor, later MCP | **Planned**: [xts_core #87](https://github.com/rdkcentral/xts_core/issues/87) |

```mermaid
%%{init: {"sequence": {"mirrorActors": false, "messageFontSize": 17, "actorFontSize": 17, "noteFontSize": 16}}}%%
sequenceDiagram
  actor D as Developer
  participant I as Framework install step
  participant X as xts
  participant K as .agents/skills/
  D->>I: choose the framework (build.sh, install script)
  I->>X: is xts on PATH?
  alt xts present
    I->>X: xts alias add ./fw/xts/fw.xts --name fw --replace
    X-->>I: alias "fw" points at this version
    I->>K: copy fw/skills/fw/
  else xts missing
    I-->>D: one line: how to install xts (build carries on)
  end
  D->>X: xts fw ...
```

The install step is **Planned** with each framework: ut-core's template `build.sh` ([ut-core #273](https://github.com/rdkcentral/ut-core/issues/273)), python_raft's `installation/install_requirements.sh` ([python_raft #246](https://github.com/rdkcentral/python_raft/issues/246)). For an allocator, the install step is adding the server's URL; the server will also serve its skill ([xts_allocator_server #41](https://github.com/rdkcentral/xts_allocator_server/issues/41)), and will hand out the command sets a box needs when it is allocated ([xts_allocator_server #44](https://github.com/rdkcentral/xts_allocator_server/issues/44)). Today `allocator.xts` fails `xts validate` because it uses lists ([xts_core #80](https://github.com/rdkcentral/xts_core/issues/80), [xts_allocator_server #37](https://github.com/rdkcentral/xts_allocator_server/issues/37)).

## xts core

**Planned** in [xts_core #87](https://github.com/rdkcentral/xts_core/issues/87). `src/xts_core/data/core.xts` ships in the package and `xts-install` registers it as the alias `core`, so new general tooling is written as `.xts` commands calling small Python modules, not as Python built-ins:

- `xts core skills install|list|update` copies `skills/*/SKILL.md` from the repos a project names into `~/.claude/skills/`, `~/.agents/skills/` or `.agents/skills/`.
- `xts core doctor` checks the xts version, PATH, aliases, and `uv` or `pip`.
- `xts core mcp` serves the MCP server once the example ([xts_core #84](https://github.com/rdkcentral/xts_core/issues/84)) is proven.

The suites named `core` in a project's `test.xts` (`xts <repo>-<module> test core`) are unrelated to this namespace.

## Skills for agents

```mermaid
flowchart LR
  s1["xts_core<br/>skills/xts/ (PR #78)"] --> inst["xts core skills install #87"]
  s2["ut-core<br/>skills/ut-core/ #271"] --> inst
  s3["Allocator server<br/>/skills/allocator/ #41"] --> inst
  s1 -->|"today: copy by hand"| dst
  inst --> dst[("~/.claude/skills/<br/>~/.agents/skills/<br/>.agents/skills/")]
  dst --> agent["Agent loads a skill<br/>when a task matches"]
  classDef planned stroke-dasharray: 6 4,stroke:#888,color:#555
  class s1,s2,s3,inst planned
```

A skill is a `SKILL.md` an agent loads when its description matches the task. The xts skill, `skills/xts/SKILL.md`, is on [xts_core PR #78](https://github.com/rdkcentral/xts_core/pull/78) for [xts_core #76](https://github.com/rdkcentral/xts_core/issues/76), not yet merged. It tells an agent:

- One `test.xts` per module, registered as `<repo>-<module>`; refresh the alias after editing.
- Make a run directory per run (`XTS_RUN_DIR`, `TMPDIR`) and write only under it, so runs can go in parallel.
- Ask `xts <alias> test list` what exists, then run only the suites that cover the change, filtering with the runner's own options passed through `$@`.
- Each suite has a `description`, `level` and `covers`; every source file is covered; a bug found means a missing test.
- Look for the `xts ut-core`, `xts raft` and `xts allocator` namespaces and use their skills.

Until `xts core skills install` exists, a skill is copied by hand into a skills folder.

## Agents, end to end

```mermaid
flowchart LR
  agents["Claude Code<br/>Copilot<br/>Leah"] -->|"list tools,<br/>call tool"| mcp["MCP server<br/>example #84<br/>later xts core mcp"]
  agents -.->|"reads"| skills["Skills<br/>xts #76<br/>allocator #41"]
  mcp -->|"xts ... --json"| xts["xts"]
  xts --> fw["xts ut-core<br/>xts raft"]
  xts --> alloc["xts allocator"]
  alloc -->|"allocate, renew,<br/>release"| server["Allocator server"]
  server --> dev["Device in a rack"]
  server --> vdev["vDevice slot #42"]
  fw -->|"run tests"| dev
  fw --> vdev
  classDef planned stroke-dasharray: 6 4,stroke:#888,color:#555
  class mcp,skills,fw,vdev planned
```

Everything from the MCP server down to the frameworks is **Planned**; xts, the allocator's real-device slots and the allocate and release routes exist today.

| Piece | What it adds | Issue |
|---|---|---|
| MCP server | Each alias and command becomes an MCP tool: name, description, JSON Schema from `inputs`. Commands marked `slash: true` also appear as slash commands. Starts as an example. | [xts_core #84](https://github.com/rdkcentral/xts_core/issues/84) |
| Structured metadata | `inputs` and other keys pass `xts validate` | [xts_core #80](https://github.com/rdkcentral/xts_core/issues/80) |
| `--json`, `--dry-run`, timeouts | A result an agent can parse; see what would run; nothing hangs | [xts_core #81](https://github.com/rdkcentral/xts_core/issues/81) |
| Safety marking | `safety: safe\|destructive`, confirmation, `--yes` | [xts_core #82](https://github.com/rdkcentral/xts_core/issues/82) |
| Credentials | A file declares the secrets it needs; xts checks and injects them and never prints them | [xts_core #88](https://github.com/rdkcentral/xts_core/issues/88) |
| Run history | One JSON line per run, with the caller (human, CI, agent) | [xts_core #83](https://github.com/rdkcentral/xts_core/issues/83) |
| Allocator: token, JSON, inputs | `allocator.xts` sends its token, has `inputs`, prints JSON | [xts_allocator_server #36](https://github.com/rdkcentral/xts_allocator_server/issues/36), [#37](https://github.com/rdkcentral/xts_allocator_server/issues/37), [#38](https://github.com/rdkcentral/xts_allocator_server/issues/38) |
| Allocator: renew, agent role | Extend a lease; an agent identity tied to its owner | [xts_allocator_server #39](https://github.com/rdkcentral/xts_allocator_server/issues/39), [#40](https://github.com/rdkcentral/xts_allocator_server/issues/40) |
| vDevice slots | Virtual devices allocated like real ones | [xts_allocator_server #42](https://github.com/rdkcentral/xts_allocator_server/issues/42) |

```mermaid
%%{init: {"sequence": {"mirrorActors": false, "messageFontSize": 17, "actorFontSize": 17, "noteFontSize": 16}}}%%
sequenceDiagram
  participant G as Agent
  participant M as MCP server, planned
  participant X as xts
  participant A as Allocator server
  participant B as Device or vDevice
  G->>M: list tools
  M->>X: read aliases, descriptions, inputs (#35;80)
  M-->>G: one tool per command
  G->>M: call allocator alloc(target, duration)
  M->>X: xts allocator alloc ... --json (#35;81)
  X->>A: POST /allocate_slot with token (#35;88)
  A-->>G: slot id, expiry (via xts and MCP)
  G->>M: call fw test core
  M->>X: xts fw test core --json, timeout (#35;81)
  X->>B: run the suite
  B-->>G: exit code, results
  G->>M: call allocator renew (#35;39) while working
  G->>M: call allocator release_me
  M->>X: xts allocator release_me
  X->>A: POST /deallocate_slot
```

## Safety and confirmation

```mermaid
flowchart LR
  call["Agent asks<br/>for a tool"] --> mark{"safety<br/>mark #82"}
  mark -->|"safe"| run["xts runs it"]
  mark -->|"none, read-only name<br/>list, show, get"| run
  mark -->|"none, other name"| ask["MCP asks the client<br/>to confirm"]
  mark -->|"destructive"| shown{"started with<br/>--allow-destructive?"}
  shown -->|"no"| hidden["tool not listed"]
  shown -->|"yes"| ask
  ask -->|"confirmed"| yes["xts ... --yes"]
  ask -->|"refused"| stop["not run"]
  yes --> run
  classDef planned stroke-dasharray: 6 4,stroke:#888,color:#555
  class mark,ask,shown,hidden,yes planned
```

xts itself will ask before a `destructive` command unless `--yes` is given ([xts_core #82](https://github.com/rdkcentral/xts_core/issues/82)). The MCP server adds a second gate: destructive tools are hidden unless it was started with `--allow-destructive` or an alias allow-list, and destructive or unmarked commands that are not read-only by name need the client's confirmation ([xts_core #84](https://github.com/rdkcentral/xts_core/issues/84)). The allocator's agent role cannot change device state, edit devices or racks, or borrow boxes ([xts_allocator_server #40](https://github.com/rdkcentral/xts_allocator_server/issues/40)).

## The feedback loop

```mermaid
flowchart LR
  runs["xts runs<br/>human, CI, agent"] --> hist["Run history #83<br/>one JSON line per run"]
  hist --> dspy["DSPy GEPA example #85<br/>scores descriptions on<br/>history + test results"]
  dspy --> review{"Person<br/>reviews"}
  review -->|"accept"| edit["Update .xts<br/>xts validate, tests"]
  edit --> runs
  review -->|"reject"| hist
  classDef planned stroke-dasharray: 6 4,stroke:#888,color:#555
  class hist,dspy planned
```

The aim is a tool library that improves with use. Run history ([xts_core #83](https://github.com/rdkcentral/xts_core/issues/83)) records every call, so the tools that fail or are misused show up. A small task set, scored by history and test results, drives a DSPy example using its GEPA optimiser ([xts_core #85](https://github.com/rdkcentral/xts_core/issues/85)); it prints suggested descriptions and never applies them. A person accepts or rejects each one, and an accepted change goes through `xts validate` and the tests like any other change.

## Other planned work

| Issue | What |
|---|---|
| [xts_core #86](https://github.com/rdkcentral/xts_core/issues/86) | Examples: CI, parallel agent run, device flashing, a minimal framework |
| [xts_core #91](https://github.com/rdkcentral/xts_core/issues/91) | Validate every shipped `.xts` file in CI |
| [xts_core #92](https://github.com/rdkcentral/xts_core/issues/92) | Document how xts is meant to be used |
| [xts_core #95](https://github.com/rdkcentral/xts_core/issues/95) | Reusable CI workflow that runs a repo's `test.xts` |
| [xts_core #98](https://github.com/rdkcentral/xts_core/issues/98) | Reusable workflow to build docs to PDF |
| [ut-raft #111](https://github.com/rdkcentral/ut-raft/issues/111) | ut-raft reads the results file instead of console output |
| [ut-raft #115](https://github.com/rdkcentral/ut-raft/issues/115) | Run ut-raft's `test.xts` on every pull request |
