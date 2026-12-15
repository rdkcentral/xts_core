#!/usr/bin/env python3
#** *****************************************************************************
# *
# * If not stated otherwise in this file or this component's LICENSE file the
# * following copyright and licenses apply:
# *
# * Copyright 2026 RDK Management
# *
# * Licensed under the Apache License, Version 2.0 (the "License");
# * you may not use this file except in compliance with the License.
# * You may obtain a copy of the License at
# *
# *
# http://www.apache.org/licenses/LICENSE-2.0
# *
# * Unless required by applicable law or agreed to in writing, software
# * distributed under the License is distributed on an "AS IS" BASIS,
# * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# * See the License for the specific language governing permissions and
# * limitations under the License.
# *
#* ******************************************************************************

import json
import sys

import pytest

from xts_core import xts_alias
from xts_core.xts import XTS

XTS_FILE = """\
description: Tools for the demo board
board:
  description: Control the board
  flash:
    description: Write an image to the board
    command: echo flashed
  say:
    description: Repeat the arguments
    command: echo $@
    params: {passthrough: true}
notes: {owner: me}
"""


@pytest.fixture
def run(monkeypatch, tmp_path, capfd):
    """Run xts with one alias, `demo-board`, and return (code, stdout, stderr)."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("COLUMNS", "80")
    monkeypatch.setattr(xts_alias, "CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(xts_alias, "ALIAS_FILE", str(tmp_path / "aliases.json"))
    source = tmp_path / "board.xts"
    source.write_text(XTS_FILE, encoding="utf-8")
    xts_alias.add_alias_from_input(str(source), "demo-board")

    def _run(*args):
        monkeypatch.setattr(sys, "argv", ["xts", *args])
        with pytest.raises(SystemExit) as result:
            XTS().run()
        out, err = capfd.readouterr()
        return result.value.code, out, err

    _run.home = tmp_path
    return _run


@pytest.mark.parametrize("args", [(), ("--help",), ("-h",)])
def test_main_menu_lists_aliases_by_their_own_description(run, args):
    code, out, err = run(*args)
    assert code == 0 and err == ""
    assert "demo-board   Tools for the demo board" in out
    assert "validate     Check an .xts file" in out


def test_main_menu_shows_the_source_of_an_alias_without_a_description(run):
    (run.home / "plain.xts").write_text("a:\n  command: echo a\n", encoding="utf-8")
    xts_alias.add_alias_from_input(str(run.home / "plain.xts"), "plain")
    assert "plain        ~/plain.xts" in run()[1]


def test_main_menu_still_shows_when_an_alias_cannot_be_read(run):
    cached = json.loads((run.home / "aliases.json").read_text())["demo-board"]["cached_path"]
    with open(cached, "w", encoding="utf-8") as stream:
        stream.write("broken: [")
    code, out, _ = run()
    assert code == 0
    assert "demo-board   Cannot be read: " in out


@pytest.mark.parametrize("args, name", [
    ((), "board"),
    (("board",), "flash"),
])
def test_group_without_a_command_shows_a_menu_and_fails(run, args, name):
    code, out, err = run("demo-board", *args)
    assert code == 2 and err == ""
    assert f"  {name}" in out
    assert "{" not in out and "notes" not in out


def test_group_help_shows_the_same_menu_and_succeeds(run):
    assert run("demo-board", "board", "--help") == (0, run("demo-board", "board")[1], "")


def test_long_descriptions_wrap_in_their_column(run, monkeypatch):
    monkeypatch.setenv("COLUMNS", "30")
    lines = run("demo-board", "board")[1].splitlines()
    wrapped = lines[lines.index(next(x for x in lines if x.startswith("  flash"))) + 1]
    assert wrapped.startswith(" " * 10) and wrapped.strip()


def test_unknown_command_names_the_word_and_the_valid_ones(run):
    code, out, err = run("demo-board", "board", "flsh")
    assert code == 2 and out == ""
    assert '"flsh" is not a command of "xts demo-board board".' in err
    assert "Did you mean: xts demo-board board flash" in err
    assert "Choose from: flash, say" in err


def test_commands_still_run_and_pass_help_through(run):
    assert run("demo-board", "board", "flash")[:2] == (0, "flashed\n")
    assert run("demo-board", "board", "say", "hi", "--help")[:2] == (0, "hi --help\n")


def test_menus_are_plain_text_when_piped(run):
    assert "\x1b" not in run()[1] + run("demo-board")[1] + run("nope")[2]


@pytest.mark.parametrize("words, expected", [
    ("xts ", {"demo-board", "alias", "validate", "demo", "create"}),
    ("xts demo-board ", {"board"}),
    ("xts demo-board board ", {"flash", "say"}),
])
def test_tab_completion_still_lists_every_level(run, monkeypatch, words, expected):
    monkeypatch.setenv("_XTS_COMPLETE", "complete_bash")
    # xts sets these two itself; setting them here makes monkeypatch undo it.
    monkeypatch.setenv("_ARGPARSE_COMPLETE", "complete_bash")
    monkeypatch.delenv("_YAML_RUNNER_COMPLETE", raising=False)
    monkeypatch.setenv("_YAML_RUNNER_COMPLETE", "")
    monkeypatch.setenv("COMP_WORDS", words)
    monkeypatch.setenv("COMP_CWORD", str(len(words.split())))
    assert set(run()[1].split()) == expected
