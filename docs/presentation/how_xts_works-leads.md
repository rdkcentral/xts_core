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

# How xts works

One command runner for people, CI and AI agents

<!-- Ten minutes. What xts is, what it gives teams, and where the agent work is going. Anything marked "planned" has an issue behind it. -->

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

# The problem

- Every repo has its own scripts for build, test and devices
- Nobody can find them, and CI runs them differently from people
- AI agents guess commands, or need glue code per tool
- Shared devices are taken by hand and held too long

<!-- The same work is done three ways: by a person at a shell, by CI, and now by agents. Each invents its own commands. -->

---

<!-- _class: diagram -->

# xts: named commands in a file

![w:1150](../diagrams/context.svg)

<!-- A project writes its commands once in an .xts file and registers it as an alias. Then "xts <alias> <command>" runs them, the same for a person and for CI. Dashed means planned: the agent path. -->

---

<!-- _class: diagram -->

# Frameworks bring their own commands

![w:1150](../diagrams/namespaces.svg)

<!-- xts stays generic. Testing commands come with the test frameworks: ut-core, python_raft, the allocator. Install the framework and its commands and agent skill appear under its own name. Only project aliases and the allocator file (PR 31) exist today; the rest is planned. -->

---

<!-- _class: diagram -->

# Agents use the same commands

![w:1150](../diagrams/agent-stack.svg)

<!-- Planned. An MCP server turns every xts command into a tool for Claude Code, Copilot or Leah. No glue per tool: a new .xts file is a new set of tools. The allocator gives the agent a real device or a vDevice for the length of its job. -->

---

<!-- _class: diagram -->

# Safe by default

![w:1150](../diagrams/safety.svg)

<!-- Planned. Commands are marked safe or destructive. Destructive ones are hidden from agents unless a person turns them on, and every risky call is confirmed. Secrets are declared and never printed. -->

---

<!-- _class: diagram -->

# Better with use

![w:1150](../diagrams/feedback-loop.svg)

<!-- Planned. Every run is logged. The log and test results score tool descriptions; DSPy suggests better ones; a person decides. Nothing changes without review. -->

---

# What's planned

| When | What |
|---|---|
| First | Metadata in `.xts` files, JSON output, timeouts, dry run ([#80](https://github.com/rdkcentral/xts_core/issues/80), [#81](https://github.com/rdkcentral/xts_core/issues/81)) |
| Then | Safety marking, credentials, `xts core` ([#82](https://github.com/rdkcentral/xts_core/issues/82), [#88](https://github.com/rdkcentral/xts_core/issues/88), [#87](https://github.com/rdkcentral/xts_core/issues/87)) |
| Then | MCP server example ([#84](https://github.com/rdkcentral/xts_core/issues/84)); allocator renew and agent role ([#39](https://github.com/rdkcentral/xts_allocator_server/issues/39), [#40](https://github.com/rdkcentral/xts_allocator_server/issues/40)) |
| Last | Run history and DSPy ([#83](https://github.com/rdkcentral/xts_core/issues/83), [#85](https://github.com/rdkcentral/xts_core/issues/85)) |

<!-- Order of work from the plan. Each line is a GitHub issue on xts_core or xts_allocator_server. -->

---

# Where to read more

- How xts works (wiki): https://github.com/rdkcentral/xts_core/wiki
- xts_core: https://github.com/rdkcentral/xts_core
- Allocator: https://github.com/rdkcentral/xts_allocator_server
- Open issues: https://github.com/rdkcentral/xts_core/issues

<!-- The engineers' deck covers the commands and flows in detail. -->
