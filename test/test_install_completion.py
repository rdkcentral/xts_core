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
"""Tab completion is installed with xts, not turned on by a command."""

import subprocess
from pathlib import Path

import pytest

from xts_core import install

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "src/xts_core/data/bash-completion/xts"


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    return tmp_path


def test_the_package_puts_the_file_where_bash_completion_looks():
    line = f'"share/bash-completion/completions" = ["{SCRIPT.relative_to(ROOT)}"]'
    assert line in (ROOT / "pyproject.toml").read_text().splitlines()
    assert SCRIPT.name == "xts"


def test_the_script_registers_completion_for_xts():
    loaded = subprocess.run(["bash", "-c", f"source {SCRIPT} && complete -p xts"],
                            capture_output=True, text=True, check=True)
    assert loaded.stdout.strip().endswith(" xts")


def test_install_writes_the_users_completion_file(home):
    target = install.install_completion(home)
    assert target == home / ".local/share/bash-completion/completions/xts"
    assert target.read_text() == SCRIPT.read_text()


def test_install_uses_the_xdg_data_folder_when_set(home, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(home / "data"))
    assert install.install_completion(home) == home / "data/bash-completion/completions/xts"


def test_install_replaces_an_older_file_and_the_copy_bashrc_sources(home):
    old_copy = home / ".bash_completion.d/xts_bash_completion.sh"
    old_copy.parent.mkdir()
    old_copy.write_text("old")
    target = install.install_completion(home)
    target.write_text("older")
    install.install_completion(home)
    assert target.read_text() == old_copy.read_text() == SCRIPT.read_text()


def test_install_does_not_create_the_old_copy(home):
    install.install_completion(home)
    assert not (home / ".bash_completion.d").exists()


def test_xts_install_sets_up_completion_even_if_the_build_fails(home, monkeypatch, capsys):
    monkeypatch.setattr(install.Path, "home", lambda *_: home)
    monkeypatch.setenv("SHELL", "/usr/bin/bash")
    monkeypatch.setattr(install.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 1, stdout="failed"))
    with pytest.raises(SystemExit) as result:
        install._linux_install()
    assert result.value.code == 1
    assert "Please check the log for more info" in capsys.readouterr().out
    assert (home / ".local/share/bash-completion/completions/xts").exists()


def test_candidates_are_not_expanded_as_filenames(tmp_path):
    fake = tmp_path / "bin/xts"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\nprintf 'a*\\nb c\\n'\n")
    fake.chmod(0o755)
    (tmp_path / "abc").touch()
    script = (f"cd {tmp_path} && source {SCRIPT} && COMP_WORDS=(xts '') COMP_CWORD=1 "
              f"&& _xts_runner_completion {fake} && printf '%s|' \"${{COMPREPLY[@]}}\"")
    shown = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)
    assert shown.stdout == "a*|b c|"


def test_no_candidates_leave_bash_to_complete_file_names(tmp_path):
    fake = tmp_path / "bin/xts"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\necho\n")
    fake.chmod(0o755)
    script = (f"source {SCRIPT} && COMP_WORDS=(xts validate ver) COMP_CWORD=2 "
              f"&& _xts_runner_completion {fake} && echo ${{#COMPREPLY[@]}}")
    shown = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)
    assert shown.stdout == "0\n"
