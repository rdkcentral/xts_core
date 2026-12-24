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

import sys

import pytest

from xts_core import xts_alias
from xts_core.xts import XTS

GOOD = "run:\n  hi:\n    command: echo %s\n"


@pytest.fixture
def run(monkeypatch, tmp_path, capfd):
    """Run xts against an empty home and return (code, stdout, stderr)."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("COLUMNS", "300")
    monkeypatch.setattr(xts_alias, "CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(xts_alias, "ALIAS_FILE", str(tmp_path / "aliases.json"))

    def _run(*args):
        monkeypatch.setattr(sys, "argv", ["xts", *map(str, args)])
        with pytest.raises(SystemExit) as result:
            XTS().run()
        out, err = capfd.readouterr()
        return result.value.code, out, err

    return _run


class Reply:
    """A stand-in for a requests response."""

    encoding = "utf-8"
    is_redirect = False

    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass

    def iter_content(self, size):
        yield self.text.encode("utf-8")

    def close(self):
        pass


@pytest.mark.parametrize("text, problem", [
    ("run:\n  hi: [\n", "is not valid YAML at line"),
    ("run:\n\thi: 1\n", "is not valid YAML at line 2"),
    ("- a\n- b\n", "has no commands"),
    ("run:\n  hi: 1\n", "has no commands"),
    ("", "has no commands"),
    ("run:\n  hi:\n    command: 42\n", 'the command of "run hi" must be text'),
    ("run:\n  hi:\n    command: echo hi\nother:\n  command: null\n", 'the command of "other" is empty'),
    ("run:\n  hi:\n    command: echo hi\n  g:\n    x:\n      command: ''\n",
     'Empty command at "root/run/g/x/command"'),
    ("run:\n  hi:\n    command: []\n", 'Empty command at "root/run/hi/command"'),
    ("run:\n  1:\n    command: echo one\n  hi:\n    command: echo hi\n", '"run 1" needs a name in quotes'),
    ("run:\n  true:\n    command: echo t\n", '"run True" needs a name in quotes'),
    ("run:\n  '':\n    command: echo empty\n", 'a command or group in "run" has no name'),
    ("when: 2026-13-45\nrun:\n  hi:\n    command: echo hi\n", "is not valid YAML"),
    ("run:\n  hi:\n    command: [echo a, 42]\n", 'the command of "run hi" must be text'),
    ("run:\n  hi:\n    command:\n      nested:\n        command: echo hi\n",
     'the command of "run hi" must be text'),
    ("description:\n  run:\n    hi:\n      command: echo hi\n", "has no commands"),
])
def test_a_file_that_cannot_run_is_refused(run, tmp_path, text, problem):
    (tmp_path / "bad.xts").write_text(text, encoding="utf-8")
    code, out, err = run("alias", "add", tmp_path / "bad.xts")
    assert code == 2 and out == ""
    assert "bad.xts" in err and problem in err and "Usage" not in err
    assert xts_alias.load_aliases() == {}


def test_one_bad_file_in_a_folder_adds_none(run, tmp_path):
    folder = tmp_path / "many"
    folder.mkdir()
    (folder / "a.xts").write_text(GOOD % "a", encoding="utf-8")
    (folder / "b.xts").write_text("broken: [", encoding="utf-8")
    assert run("alias", "add", folder)[0] == 2
    assert xts_alias.load_aliases() == {}


def test_invalid_alias_does_not_run_its_setup_command(run, tmp_path):
    marker = tmp_path / "ran"
    source = tmp_path / "setup.xts"
    source.write_text(
        f"on_add: setup run\nsetup:\n  run:\n    command: touch {marker}\n"
        "bad:\n  command: ''\n",
        encoding="utf-8",
    )
    assert run("alias", "add", source, "--yes")[0] == 2
    assert not marker.exists()
    assert xts_alias.load_aliases() == {}


@pytest.mark.parametrize("extra", [
    "other: [1, 2]\n",
    "notes:\n  owner:\n    - me\n",
    "  g: {}\n",
    "  g:\n    description: a group\n    x:\n      command: echo x\n",
    # The .xts format takes these out as metadata before yaml_runner sees them.
    "  bad:\n    - a\n",
    "  note: text\n",
    "  g:\n    x: null\n",
    "  g:\n    params: {passthrough: true}\n    x:\n      command: echo x\n",
    "  safety: destructive\n",
    "  credentials:\n    TOKEN: {from: env, required: false}\n",
])
def test_shapes_the_runner_accepts_are_added(run, tmp_path, extra):
    (tmp_path / "a.xts").write_text(GOOD % "a" + extra, encoding="utf-8")
    assert run("alias", "add", tmp_path / "a.xts")[0] == 0
    assert run("a", "run", "hi", "--yes")[:2] == (0, "a\n")


def test_a_schema_file_with_group_metadata_is_added(run, tmp_path):
    """What xts validate passes, alias add accepts (xts_core #80 with #110)."""
    (tmp_path / "a.xts").write_text(
        "schema: xts/1\nrequires: {xts: '>=2.1.0'}\non_add: run hi\n"
        "run:\n  safety: destructive\n  owner: team-a\n"
        "  credentials:\n    TOKEN: {from: env, required: false}\n"
        "  hi:\n    command: echo hi\n", encoding="utf-8")
    assert run("validate", tmp_path / "a.xts")[0] == 0
    code, out, _ = run("alias", "add", tmp_path / "a.xts", "--yes")
    assert code == 0 and out.endswith("\nhi\n")  # added, then on_add ran
    assert "a" in xts_alias.load_aliases()


def test_a_section_xts_ignores_does_not_stop_an_add(run, tmp_path):
    (tmp_path / "a.xts").write_text(GOOD % "a" + "notes:\n  - one\n", encoding="utf-8")
    assert run("alias", "add", tmp_path / "a.xts")[0] == 0


def test_refresh_keeps_the_last_working_copy_of_a_file(run, tmp_path):
    source = tmp_path / "a.xts"
    source.write_text(GOOD % "works", encoding="utf-8")
    run("alias", "add", source)
    source.write_text("broken: [", encoding="utf-8")
    code, out, _ = run("alias", "refresh", "a")
    assert code != 0 and "is not valid YAML" in out
    assert run("a", "run", "hi")[:2] == (0, "works\n")


def test_refresh_keeps_the_last_working_copy_of_a_url(run, monkeypatch):
    replies = iter([GOOD % "works", "broken: ["])
    monkeypatch.setattr(xts_alias.requests, "get", lambda url, **kw: Reply(next(replies)))
    assert run("alias", "add", "http://host/a.xts")[0] == 0
    assert run("alias", "refresh", "a")[0] != 0
    assert run("a", "run", "hi")[:2] == (0, "works\n")


@pytest.mark.parametrize("content", [b"broken: [", b"run: \xff\xfe", b"when: 2026-13-45\n"])
def test_an_alias_that_is_already_broken_gives_an_error_not_a_traceback(run, tmp_path, content):
    (tmp_path / "old.xts").write_bytes(content)
    xts_alias.add_alias("old", str(tmp_path / "old.xts"), "http://host/old.xts")
    code, out, err = run("old", "run", "hi")
    assert code == 1 and err == ""
    assert "incorrectly formatted" in out and "Traceback" not in out


# --- yaml_runner 2.4 (xts_core #130) ---------------------------------------

@pytest.mark.parametrize("settings", [
    "  env: {GREETING: from-group}\n",
    "  env_file: [group.env]\n",
])
def test_a_group_environment_is_added_refreshed_and_applied(run, tmp_path, settings):
    (tmp_path / "group.env").write_text("GREETING=from-group\n", encoding="utf-8")
    (tmp_path / "e.xts").write_text(
        "run:\n" + settings + "  hi:\n    command: echo \"$GREETING\"\n", encoding="utf-8")
    assert run("alias", "add", tmp_path / "e.xts")[0] == 0
    assert run("alias", "refresh", "e")[0] == 0
    assert run("e", "run", "hi")[:2] == (0, "from-group\n")


def test_a_command_named_env_in_a_group_is_still_a_command(run, tmp_path):
    (tmp_path / "e.xts").write_text(
        "run:\n  env:\n    command: echo own-env\n", encoding="utf-8")
    assert run("alias", "add", tmp_path / "e.xts")[0] == 0
    assert run("e", "run", "env")[:2] == (0, "own-env\n")


@pytest.mark.parametrize("section", [
    "functions:\n  command: echo hi\n",
    "functions:\n  greet:\n    run:\n      command: echo hi\n",
    "functions: [echo hi]\n",
])
def test_a_functions_section_that_is_not_snippets_is_refused(run, tmp_path, section):
    (tmp_path / "f.xts").write_text(GOOD % "a" + section, encoding="utf-8")
    code, _, err = run("alias", "add", tmp_path / "f.xts")
    assert code == 2
    assert "reusable snippets" in err
    assert xts_alias.load_aliases() == {}
    assert run("validate", tmp_path / "f.xts")[0] != 0


def test_functions_are_snippets_used_by_commands_not_commands(run, tmp_path):
    (tmp_path / "f.xts").write_text(
        "functions:\n  shout:\n    description: upper case\n    command: tr a-z A-Z\n"
        "run:\n  hi:\n    command: echo hi | {{shout}}\n", encoding="utf-8")
    assert run("validate", tmp_path / "f.xts")[0] == 0
    assert run("alias", "add", tmp_path / "f.xts")[0] == 0
    assert run("f", "run", "hi")[:2] == (0, "HI\n")
    code, out, _ = run("f", "functions", "shout")
    assert code != 0
    for menu in (run("f")[1], run("f", "--tree")[1]):
        assert "functions" not in menu and "shout" not in menu
        assert "run" in menu


def test_a_functions_group_below_the_top_shows_in_the_menu(run, tmp_path):
    (tmp_path / "f.xts").write_text(
        "run:\n  functions:\n    greet:\n      command: echo greet\n", encoding="utf-8")
    assert run("alias", "add", tmp_path / "f.xts")[0] == 0
    assert "functions" in run("f", "run")[1]
    assert "greet" in run("f", "--tree")[1]


def test_a_functions_group_below_the_top_still_runs(run, tmp_path):
    (tmp_path / "f.xts").write_text(
        "run:\n  functions:\n    greet:\n      command: echo greet\n", encoding="utf-8")
    assert run("alias", "add", tmp_path / "f.xts")[0] == 0
    assert run("f", "run", "functions", "greet")[:2] == (0, "greet\n")


def test_on_add_reads_env_file_beside_the_source_file(run, tmp_path):
    (tmp_path / "setup.env").write_text("WHERE=beside-source\n", encoding="utf-8")
    (tmp_path / "s.xts").write_text(
        "on_add: setup run\nsetup:\n  run:\n    env_file: setup.env\n"
        "    command: echo \"$WHERE\"\n", encoding="utf-8")
    code, out, _ = run("alias", "add", tmp_path / "s.xts", "--yes")
    assert code == 0 and out.endswith("\nbeside-source\n")
    code, out, _ = run("alias", "refresh", "s", "--yes")
    assert code == 0 and out.endswith("\nbeside-source\n")
