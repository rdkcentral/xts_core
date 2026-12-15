<!--
If not stated otherwise in this file or this component's LICENSE file the
following copyright and licenses apply:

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
-->

# Agent guidance for xts_core

This is the single source of guidance for AI agents working on xts_core. Claude Code reads it directly; `.github/copilot-instructions.md` is a symlink to it for Copilot.

## Project context

XTS Core is a Python CLI for running declarative command workflows defined in `.xts` YAML files. Target Linux and Python 3.10+. Prioritize the alias-based workflow described in [README.md](README.md) over direct file execution.

## Architecture

- Keep changes aligned with the existing split between CLI entrypoints, alias management, argument parsing, and plugins under `src/xts_core/`.
- Treat `.xts` files as the user-facing workflow definition format and Python modules as the execution/runtime layer.
- Keep plugin work isolated to `src/xts_core/plugins/` and follow the existing `BaseXTSPlugin` abstraction.
- Prefer small, local changes over broad refactors unless the task explicitly requires restructuring.

## Build and test

- Set up with `python -m venv .venv`, activate it, then `pip install -e .`. Dependencies come from the project metadata; do not duplicate them.
- Run the focused test file for your change first, for example `pytest test/<file>`.
- Run `pytest test/` only for wider checks, such as a change that touches shared CLI behaviour.

## Workflow and built-in commands

xts runs `.xts` files only through aliases. The built-ins are:

- `xts alias add <file-or-url> --name <name>`, `xts alias list`, `xts alias remove <name>`, `xts alias refresh <name>` (xts caches the file, so refresh after editing it).
- `xts validate <file>`: run it after any `.xts` change.
- `xts create`: interactively create an `.xts` file.
- `xts demo`: interactive demo.
- `xts skills install|list|update|remove`: agent skills from a list, and which need updating. xts prints one stderr line a day when an installed skill has moved; `XTS_NO_SKILL_CHECK=1` turns it off.

Run an alias with `xts <alias> <group> <command>`. See [examples/hello_world.xts](examples/hello_world.xts) for the file layout.

## Conventions

- Preserve the Apache 2.0 header format in Python source files.
- Use helpers from `xts_core.utils` for user-facing terminal output, not ad hoc `print()`.
- Keep YAML examples and `.xts` fixtures readable, minimal, and consistent with `examples/hello_world.xts`.
- Detailed rules live in `.github/instructions/`: [python-conventions](.github/instructions/python-conventions.instructions.md), [test-conventions](.github/instructions/test-conventions.instructions.md) and [xts-yaml-format](.github/instructions/xts-yaml-format.instructions.md).

## Technical debt and test gaps

- Don't leave technical debt. Fix what you find in the code you touch. If it's too big for this change, raise an issue for it before you finish and link it in the PR.
- Every bug is a test gap. Before fixing a bug, write a test that fails because of it, at the lowest level that can catch it, then fix the bug and keep the test. If the bug crossed a boundary no test exercises (for example a client calling a server), add a test at that boundary. If the jig can't show the fault, extend the jig first.
- New code brings new tests and coverage in the same change.
- Interface first: a change that needs a new or changed interface waits until the interface is upgraded and its tests are updated.
- The Brick Model test strategy is the source of truth: https://github.com/rdkcentral/rdk-halif-aidl/wiki/Whitepaper:-Test-strategy-in-the-Brick-Model-%E2%80%94-a-failure-becomes-a-brick-test

## Keep xts_core generic

xts_core stays generic. Testing features belong in the frameworks (`xts ut-core`, `xts raft`, `xts allocator`), and new core commands go in `core.xts` ([#87 Ship a default core.xts](https://github.com/rdkcentral/xts_core/issues/87)).

## Branches and issues

Every change needs an issue in [xts_core/issues](https://github.com/rdkcentral/xts_core/issues). Branch from `develop` as `feature/<issue>-<synopsis>` (`bugfix/<issue>-<synopsis>` for a bug), where `<issue>` is the issue number and `<synopsis>` a short reason for the branch, then open a pull request against `develop`. See [CONTRIBUTING.md](CONTRIBUTING.md).
