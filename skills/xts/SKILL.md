---
name: xts
description: Use before running, finding, adding or changing test suites in a repo that has test.xts or other .xts files.
---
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

# Test suites with xts

Install: `uv tool install git+https://github.com/rdkcentral/xts_core.git@2.0.0`. A missing `xts` is a failure to report, never a pass.

## Layout

One `test.xts` per module, beside its code. xts runs files only through aliases, so a run always names its project: use `<repo>-<module>`, unique on the machine. xts caches the file, so after editing run `xts alias refresh <repo>-<module>`. Suites are `core` (L1-L3), `integration` (L4) and `e2e` (L5) where they exist, plus `list`. They live under the project's alias (`xts <repo>-<module> test core`), not the `xts core` namespace. Levels follow the [Brick Model test strategy](https://github.com/rdkcentral/rdk-halif-aidl/wiki/Whitepaper:-Test-strategy-in-the-Brick-Model-%E2%80%94-a-failure-becomes-a-brick-test), and are for components that run on the box.

Tools (scripts, `.xts` cards, CLIs) are not components, so their suites carry no level. Name them by what they need: `fast` needs nothing outside the machine (fakes stand in for other programs) and runs on every change; `hosts` needs Docker or network, such as a throwaway server, and runs when the files it covers change and at a release. Some interfaces cannot be run end to end (a hosted service with no test instance): test your side against fakes, and say in the suite's description what is not covered, rather than skipping a test.

## Find the tests, then run them

xts runs a suite's command in the current directory, so `cd` to the module's directory first. Every run, one or many, gets its own run directory, made and exported first so the suite's command sees it:

```
export XTS_RUN_DIR=$(mktemp -d)
export TMPDIR=$XTS_RUN_DIR/tmp
mkdir -p "$TMPDIR"
```

Add the alias once, then ask the `list` suite what exists:

```
xts alias add ./test.xts --name <repo>-<module>
xts <repo>-<module> test list                              # each suite with level and covers, then each test
xts <repo>-<module> test core                              # the whole suite
xts <repo>-<module> test core -k test_handles_empty_input  # one test, by pytest's -k filter
```

Arguments after the suite name pass straight to its command, so use the runner's own filter (`-k` for pytest); a bare test name is read as a file path. Run only the tests that cover your change. Check a file with `xts validate test.xts`.

## Running several at once

Run suites as separate processes, outside your own turn, each with its own run directory as above. Put logs, reports, build output and temp files under `$XTS_RUN_DIR`; with it unset, a command writing `$XTS_RUN_DIR/log` writes `/log` and fails. Take ports from the OS, never a fixed number. Start fewer when free cores or memory are low; a suite marked `serial: true` runs alone. Wait for the processes to end without reading their output, then read each exit code and only the failures in its log.

## Frameworks

Check the aliases in `xts --help` for the `xts ut-core`, `xts raft` and `xts allocator` namespaces. Where one is present, use that framework's skill for how to write and run its tests, rather than guessing.

## Writing a test.xts

Each suite has a `description` starting with its level, a `level`, `covers`, and optionally `serial: true`. A tool's suite has no `level`; its description starts with `Fast:` or `Hosts:`. Listing is a command in the file, not an xts feature.

```yaml
test:
  description: Runner table and dev tools
  fast:
    description: "Fast: runner table and dev tools"
    covers: src/runners.py src/dev_tools.py
    command: pytest tests/test_runners.py --log-file=$XTS_RUN_DIR/log $@
    params: {passthrough: true}
  list:
    description: "List every suite, then every test"
    command: |
      grep -E '^  [a-z0-9_-]+:$|^    (level|covers):' test.xts
      pytest --collect-only -q tests/test_runners.py
```

That file is for a tool, so its suite is `fast` with no level. A component's suite is `core`, with `description: "L1-L3: ..."` and `level: L1-L3`.

With `params: {passthrough: true}`, xts swaps the literal text `$@` for the extra arguments anywhere in the command, including text pulled in through a YAML anchor. Where the shell's own `$@` is meant (inside a function, say), write `${@}`.

Name each test as a sentence of what it checks.

## Rules

- `covers` is one space-separated string of file globs; a list fails `xts validate`. Every source file is covered by a suite.
- `command` is one entry point, keeps `$@` so a test name passes through, and writes only under `$XTS_RUN_DIR`.
- A test file belongs to exactly one suite.
- New suite: add the test files, then the entry, run it to a pass, then `xts validate` the file.
- A module with no `test.xts`: draft one from its existing tests and ask a person to check it. Never invent tests.
- A bug found means a missing test: add it to the suite whose `covers` includes the file you fixed. For how to write those tests, see the ut-core and python_raft skills ([ut-core #271](https://github.com/rdkcentral/ut-core/issues/271), [python_raft #245](https://github.com/rdkcentral/python_raft/issues/245)).
