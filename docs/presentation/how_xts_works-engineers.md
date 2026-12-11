---
marp: true
theme: default
paginate: true
size: 16:9
style: |
  section { font-size: 26px; }
  section.diagram { padding-top: 30px; }
  section.diagram h1 { font-size: 36px; margin-bottom: 8px; }
  section.diagram p { text-align: center; margin: 0; }
  table { font-size: 20px; }
  code { font-size: 0.9em; }
---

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

# How xts works: for engineers

Commands, aliases, the runner, and the planned agent stack

<!-- Twenty minutes. What the code does today on develop (xts 2.0.0), then the planned work, each with its issue. Dashed boxes in diagrams are planned. -->

---

# What is it?

- xts runs named commands from a `.xts` file: build, test, deploy, whatever a project needs
- Each framework brings its own `.xts` file: ut-core, raft, the allocator
- People, CI and AI agents all run the same commands the same way

<!--
One line to remember: xts is the one front door to testing. It doesn't test anything itself; it runs the commands each framework publishes.
-->

---

# The big picture of testing

![w:1150](../diagrams/big-picture.svg)

- Highlighted: xts, the one command runner every part of testing goes through
- Dashed: planned, with its ticket

<!--
Everything on this picture is reached through xts. The rest of this talk opens up the highlighted box.
-->

---

<!-- _class: diagram -->

# xts in one picture

![w:1150](../diagrams/context.svg)

<!-- xts is a general command runner. It reads .xts files you register as aliases and hands the chosen command to yaml_runner, which runs it in /bin/sh. Nothing testing-specific lives in xts. -->

---

<!-- _class: diagram -->

# Inside xts_core

![h:540](../diagrams/components.svg)

<!-- xts.py parses the first word: a built-in or an alias. The allocator client plugin is in the package but nothing dispatches to it; xts_core #59 wires it in and moves it to the current routes. -->

---

# .xts files

```yaml
test:
  description: Unit tests for this module
  core:
    description: "L1-L3: parser and runner"
    command: pytest tests/ $@
    params: {passthrough: true}
```

- Nesting = words: `xts myproj test core -k foo`
- `command`: a string, or a list run in order, stop on failure
- `passthrough` puts extra words at `$@`
- `xts validate`: no list outside `command` (metadata: [#80](https://github.com/rdkcentral/xts_core/issues/80))

<!-- Top-level sections without a command anywhere below are ignored. Validate rejects list-valued keys today, which is why hello_world.xts and allocator.xts fail it. -->

---

<!-- _class: diagram -->

# Aliases and the cache

![w:1000](../diagrams/alias-lifecycle.svg)

- `add` / `list` / `refresh` / `remove`; runs use the cached copy
- URLs with the same file name clash: [#99](https://github.com/rdkcentral/xts_core/issues/99)

<!-- Local files are cached as name.hash.xts, URLs by file name only, so two allocator servers' allocator.xts overwrite each other. Planned: --replace and versions in alias list (#90), required xts version (#89). -->

---

<!-- _class: diagram -->

# How a command resolves and runs

![h:560](../diagrams/resolve-run.svg)

<!-- yaml_runner 2.2.0 is pinned (requirements.txt says 2.0.0). xts calls run(), gets exit codes only, and exits with the highest. No timeout, no process group. -->

---

# yaml_runner 2.4 and xts #81 (planned)

- Results carry command, start, duration, `timed_out` ([yaml_runner #25](https://github.com/rdkcentral/yaml_runner/issues/25))
- `plan()` builds without running ([#25](https://github.com/rdkcentral/yaml_runner/issues/25))
- Per-command timeouts, exit 124 ([#26](https://github.com/rdkcentral/yaml_runner/issues/26))
- Extra keys on each command node ([#27](https://github.com/rdkcentral/yaml_runner/issues/27))
- xts moves to `execute()`: `--json`, `--dry-run`, `--timeout` ([xts_core #81](https://github.com/rdkcentral/xts_core/issues/81))

<!-- execute() already exists in yaml_runner 2.3.0; xts is not on it yet. #81 also makes the two pins agree. -->

---

<!-- _class: diagram -->

# Frameworks: their own namespaces

![w:1150](../diagrams/namespaces.svg)

<!-- Each framework ships xts/<name>.xts and skills/<name>/. ut-core: #273, #275. python_raft: #246. xts core: #87. The allocator's allocator.xts is on xts_allocator_server PR 31. Short names like "xts test" are just aliases. -->

---

<!-- _class: diagram -->

# Installing a framework registers it (planned)

![h:540](../diagrams/framework-install.svg)

<!-- ut-core's template build.sh (#273) and python_raft's install script (#246). Without xts the build carries on. Allocator: add the server URL; it serves its skill (#41) and will hand out a box's command sets on allocate (xts_allocator_server #44). -->

---

<!-- _class: diagram -->

# xts core and skills

![w:1000](../diagrams/skills.svg)

- `xts core skills install|list|update`, `doctor`, later `mcp` ([#87](https://github.com/rdkcentral/xts_core/issues/87))
- xts skill: [PR #78](https://github.com/rdkcentral/xts_core/pull/78) for [#76](https://github.com/rdkcentral/xts_core/issues/76)

<!-- The xts skill: one test.xts per module as <repo>-<module>, a run directory per run, list then run only what covers the change, covers on every suite, a bug means a missing test, use the framework skills. Today a skill is copied by hand. -->

---

<!-- _class: diagram -->

# Agents, end to end (planned)

![w:1150](../diagrams/agent-stack.svg)

<!-- MCP server example #84, later xts core mcp. Metadata #80, --json and timeouts #81, safety #82, credentials #88, history #83. Allocator: token #36, inputs #37, JSON #38, renew #39, agent role #40, vDevice #42. -->

---

<!-- _class: diagram -->

# An agent session (planned)

![h:560](../diagrams/agent-session.svg)

<!-- The agent never sees curl or tokens: it calls tools. xts injects the allocator token (#88), returns JSON (#81), and kills hung suites. Renew keeps the lease while it works (#39). -->

---

<!-- _class: diagram -->

# Safety and confirmation (planned)

![w:1150](../diagrams/safety.svg)

<!-- Two gates. xts asks before a destructive command unless --yes (#82). The MCP server hides destructive tools unless started with --allow-destructive, and asks the client to confirm risky calls (#84). The allocator agent role cannot change device state or borrow boxes (#40). -->

---

<!-- _class: diagram -->

# The feedback loop (planned)

![w:1150](../diagrams/feedback-loop.svg)

<!-- History #83 logs every call with its caller. A task set scored by history and test results drives the DSPy GEPA example #85. It suggests; a person decides; validate and tests gate the change. -->

---

# Other planned work

| Issue | What |
|---|---|
| [xts_core #86](https://github.com/rdkcentral/xts_core/issues/86) | Examples: CI, parallel agents, device flashing, framework |
| [xts_core #91](https://github.com/rdkcentral/xts_core/issues/91) | Validate every shipped `.xts` in CI |
| [xts_core #95](https://github.com/rdkcentral/xts_core/issues/95) | Reusable CI workflow running a repo's `test.xts` |
| [xts_core #98](https://github.com/rdkcentral/xts_core/issues/98) | Reusable workflow building docs to PDF |
| [ut-raft #111](https://github.com/rdkcentral/ut-raft/issues/111) | ut-raft reads the results file |

<!-- Plus #89 required version, #90 alias --replace, #92 docs. -->

---

# Where to read more

- How xts works (wiki): https://github.com/rdkcentral/xts_core/wiki
- Source: https://github.com/rdkcentral/xts_core
- yaml_runner: https://github.com/rdkcentral/yaml_runner
- Allocator: https://github.com/rdkcentral/xts_allocator_server
- Issues: https://github.com/rdkcentral/xts_core/issues

<!-- The written page has every diagram and table from this deck. -->
