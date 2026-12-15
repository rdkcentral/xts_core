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

import subprocess
import sys

import pytest

from xts_core import xts_alias, xts_completion
from xts_core.xts import XTS


@pytest.fixture
def home(monkeypatch, tmp_path):
    """Give xts an empty home, bash, and a bash-completion to load from."""
    marker = tmp_path / "bash_completion"
    marker.touch()
    monkeypatch.setattr(xts_completion, "BASH_COMPLETION", marker)
    monkeypatch.setattr(xts_alias, "CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(xts_alias, "ALIAS_FILE", str(tmp_path / "aliases.json"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    (tmp_path / "a.xts").write_text("run:\n  hi:\n    command: echo hi\n", encoding="utf-8")
    return tmp_path


@pytest.fixture
def target(home):
    return home / ".local/share/bash-completion/completions/xts"


def alias(monkeypatch, capfd, *args):
    monkeypatch.setattr(sys, "argv", ["xts", "alias", *map(str, args)])
    with pytest.raises(SystemExit) as result:
        XTS().run()
    assert result.value.code == 0
    return capfd.readouterr().out


def test_adding_an_alias_turns_completion_on_once(home, target, monkeypatch, capfd):
    assert "Tab completion is on" in alias(monkeypatch, capfd, "add", home / "a.xts")
    loaded = subprocess.run(["bash", "-c", f"source {target} && complete -p xts"],
                            capture_output=True, text=True, check=True)
    assert loaded.stdout.strip().endswith(" xts")
    assert "Tab completion" not in alias(monkeypatch, capfd, "add", home / "a.xts")


def test_refreshing_an_alias_turns_completion_on(home, target, monkeypatch, capfd):
    alias(monkeypatch, capfd, "add", home / "a.xts")
    target.unlink()
    assert "Tab completion is on" in alias(monkeypatch, capfd, "refresh", "a")
    assert target.exists()


def test_listing_aliases_does_not_install_anything(target, monkeypatch, capfd):
    alias(monkeypatch, capfd, "list")
    assert not target.exists()


def test_an_existing_file_is_left_alone(target):
    target.parent.mkdir(parents=True)
    target.touch()
    assert not xts_completion.enable_completion()
    assert target.read_text() == ""


def test_the_xdg_data_folder_is_used_when_set(home, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(home / "data"))
    assert xts_completion.enable_completion()
    assert (home / "data/bash-completion/completions/xts").exists()


def test_other_shells_are_left_alone(target, monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/zsh")
    assert not xts_completion.enable_completion()
    assert not target.exists()


def test_nothing_is_installed_without_bash_completion(home, target):
    (home / "bash_completion").unlink()
    assert not xts_completion.enable_completion()
    assert not target.exists()


def test_a_folder_that_cannot_be_written_does_not_stop_an_add(home, monkeypatch, capfd):
    (home / ".local").write_text("a file, not a folder", encoding="utf-8")
    assert "Tab completion" not in alias(monkeypatch, capfd, "add", home / "a.xts")
