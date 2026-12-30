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
import os
import sys

import pytest
from rich.cells import cell_len

from xts_core import xts_alias, xts_menu
from xts_core.xts import XTS

XTS_FILE = """\
description: Tools for the demo board
board:
  description: Control the board
  flash:
    description: Write an image to the board
    command: echo flashed
  say:
    description: "L1: Repeat the arguments"
    command: echo $@
    params: {passthrough: true}
notes: {owner: me}
"""


@pytest.fixture
def run(monkeypatch, tmp_path, capfd):
    """Run xts with one alias, `demo-board`, and return (code, stdout, stderr)."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # home on Windows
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


@pytest.fixture
def forced_color(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setenv("TERM", "xterm-256color")


@pytest.mark.parametrize("args", [(), ("--help",), ("-h",)])
def test_main_menu_lists_aliases_by_their_own_description(run, args):
    code, out, err = run(*args)
    assert code == 0 and err == ""
    assert "demo-board   Tools for the demo board" in out
    assert "validate     Check an .xts file" in out


def test_main_menu_shows_the_source_of_an_alias_without_a_description(run):
    (run.home / "plain.xts").write_text("a:\n  command: echo a\n", encoding="utf-8")
    xts_alias.add_alias_from_input(str(run.home / "plain.xts"), "plain")
    assert f"plain        ~{os.sep}plain.xts" in run()[1]


def test_main_menu_still_shows_when_an_alias_cannot_be_read(run):
    cached = json.loads((run.home / "aliases.json").read_text())["demo-board"]["cached_path"]
    with open(cached, "w", encoding="utf-8") as stream:
        stream.write("broken: [")
    code, out, _ = run()
    assert code == 0
    assert "demo-board   Cannot be read:" in out


def test_main_menu_aligns_unicode_alias_names(run):
    source = run.home / "unicode.xts"
    source.write_text("description: Unicode alias\nrun:\n  command: echo hi\n", encoding="utf-8")
    xts_alias.add_alias_from_input(str(source), "固件工具套件")
    lines = run()[1].splitlines()
    wide = next(line for line in lines if "固件工具套件" in line)
    normal = next(line for line in lines if "demo-board" in line)
    assert cell_len(wide[:wide.index("Unicode alias")]) == cell_len(normal[:normal.index("Tools")])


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


@pytest.mark.parametrize("tree", [False, True])
def test_unicode_names_and_descriptions_fit_and_align(capsys, monkeypatch, tree):
    monkeypatch.setenv("COLUMNS", "30")
    node = {
        "固件": {"description": "将最新的固件镜像写入开发板然后重新启动设备", "command": "true"},
        "flash": {"description": "L1: Write firmware safely", "command": "true"},
    }
    if tree:
        xts_menu.print_tree(["demo"], node)
    else:
        xts_menu.print_group_menu(["demo"], node)
    lines = capsys.readouterr().out.splitlines()
    rows = [line for line in lines if not line.startswith(("Run one with:", "See "))]
    assert all(cell_len(line) <= 30 for line in rows)
    first = next(line for line in rows if "将" in line)
    second = next(line for line in rows if "L1:" in line)
    assert cell_len(first[:first.index("将")]) == cell_len(second[:second.index("L1:")])


def test_unicode_description_retains_level_style(capsys, monkeypatch, forced_color):
    monkeypatch.setenv("COLUMNS", "40")
    xts_menu.print_group_menu(["demo"], {
        "flash": {"description": "L1: 将固件写入开发板", "command": "true"}})
    assert "\x1b[35mL1\x1b[0m" in capsys.readouterr().out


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
    ("xts ", {"demo-board", "alias", "validate", "demo", "create", "migrate"}),
    ("xts demo-board ", {"board"}),
    ("xts demo-board board ", {"flash", "say"}),
    ("xts --json demo-board ", {"board"}),
    ("xts --dry-run --yes demo-board board ", {"flash", "say"}),
    ("xts --timeout 5 demo-board board ", {"flash", "say"}),
    ("xts --hang-after=5 demo-board ", {"board"}),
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


def test_menu_lines_have_no_trailing_spaces(run):
    for out in (run()[1], run("demo-board")[1], run("demo-board", "board")[1]):
        assert all(line == line.rstrip() for line in out.splitlines()), out


def test_groups_are_marked_with_how_many_commands_they_hold(run):
    out = run("demo-board")[1]
    assert "  board \u25b8   Control the board (2 commands)" in out
    assert "\u25b8" not in run("demo-board", "board")[1]


def test_levels_names_and_hints_are_coloured_on_a_terminal(run, forced_color):
    out = run("demo-board", "board")[1]
    assert "\x1b[35mL1\x1b[0m" in out          # the level, magenta
    assert "  \x1b[36mflash" in out             # a command, cyan
    assert "\x1b[2mRun one with:" in out        # the hint, dim
    assert "\x1b[33m" in run("demo-board")[1]   # a group, yellow


def test_menu_points_to_the_tree(run):
    assert "See every command: xts demo-board --tree" in run("demo-board")[1]


def test_tree_shows_every_command_below_an_alias(run):
    code, out, err = run("demo-board", "--tree")
    assert (code, err) == (0, "")
    lines = out.splitlines()
    assert lines[0] == "xts demo-board  Tools for the demo board"
    assert lines[1].startswith("\u2514\u2500\u2500 board \u25b8")
    assert lines[2].startswith("    \u251c\u2500\u2500 flash")
    assert "Write an image to the board" in lines[2]
    assert lines[3].startswith("    \u2514\u2500\u2500 say") and "L1: Repeat" in lines[3]
    assert "notes" not in out


def test_tree_starts_at_the_group_it_is_given(run):
    out = run("demo-board", "board", "--tree")[1].splitlines()
    assert out[0] == "xts demo-board board  Control the board"
    assert [line.split()[1] for line in out[1:]] == ["flash", "say"]


def test_tree_after_a_command_goes_to_the_command(run):
    assert run("demo-board", "board", "say", "--tree")[:2] == (0, "--tree\n")


def test_tree_wraps_under_its_description(run, monkeypatch):
    monkeypatch.setenv("COLUMNS", "34")
    out = run("demo-board", "--tree")[1].splitlines()
    assert all(len(line) <= 34 and line == line.rstrip() for line in out), out
    flash = next(i for i, line in enumerate(out) if "flash" in line)
    assert out[flash + 1].startswith("    \u2502") and out[flash + 1].strip("\u2502 ")


def test_ascii_marks_when_the_terminal_cannot_show_unicode():
    class Plain:
        encoding = "ascii"
    marks = xts_menu._marks(Plain())
    assert marks.group == ">" and marks.last == "`-- " and marks.pipe == "|   "


def test_a_group_count_is_never_split_across_lines(run, monkeypatch):
    monkeypatch.setenv("COLUMNS", "36")
    out = run("demo-board")[1]
    assert "(2 commands)" in out and "(2\n" not in out


def test_multi_line_descriptions_wrap_as_one_paragraph(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "40")
    description = "L1: Write an image\nto the\tboard and then\n\nrestart it"
    xts_menu.print_group_menu(["demo"], {"description": "Two\nlines",
                                         "flash": {"description": description,
                                                   "command": "true"}})
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "xts demo  Two lines"
    rows = [line.split(maxsplit=1)[-1] if line.startswith("  flash") else line.strip()
            for line in lines[2:-2]]
    assert " ".join(rows) == "L1: Write an image to the board and then restart it"


@pytest.mark.parametrize("args, shown", [
    ((), "Tools for the demo board"),
    (("demo-board",), "Control the board (2 commands)"),
    (("demo-board", "board"), "Write an image to the board"),
    (("demo-board", "--tree"), "Write an image to the board"),
])
def test_descriptions_stay_inside_a_narrow_terminal(run, monkeypatch, args, shown):
    monkeypatch.setenv("COLUMNS", "24")
    out = run(*args)[1]
    # Hints are single commands to copy, so they are left to the terminal.
    rows = [line for line in out.splitlines()
            if not line.startswith(("Run one with:", "See "))]
    assert all(len(line) <= 24 and line == line.rstrip() for line in rows), out
    assert shown in " ".join(" ".join(rows).replace("\u2502", " ").split()), out


def test_a_narrow_terminal_puts_descriptions_under_their_names(run, monkeypatch):
    monkeypatch.setenv("COLUMNS", "24")
    lines = run("demo-board", "board")[1].splitlines()
    flash = lines.index("  flash")
    assert lines[flash + 1] == "    Write an image to"


def test_menu_classifies_a_node_by_its_command_key(capsys):
    # xts rejects an empty command before a menu is shown (#121); the menu
    # still goes by the key alone, so a malformed value cannot crash it.
    node = {"empty": {"command": ""}, "none": {"command": []},
            "group": {"description": "Not a command", "inner": {"command": []}}}
    assert list(xts_menu.choices(node)) == ["empty", "none", "group"]
    assert xts_menu.is_group(node["group"]) and not xts_menu.is_group(node["none"])
    xts_menu.print_group_menu(["demo"], {"only": {"command": ""}})
    xts_menu.print_tree(["demo"], {"only": {"command": []}})
    assert capsys.readouterr().out.count("only") == 2


def test_the_main_menu_lists_the_options_that_go_before_an_alias(run):
    out = run()[1]
    assert "Options (before alias)" in out
    for option in ("--dry-run", "--json", "--timeout SECONDS", "--hang-after SECONDS", "--yes"):
        assert f"  {option}" in out
