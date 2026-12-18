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
"""Adding a repo folder as one alias, and XTS_FILE_DIR for its commands."""

import json
import os
import sys

import pytest

from xts_core import create, xts_alias
from xts_core.xts import XTS

PRINT_DIR = 'run:\n  where:\n    command: echo "dir=$XTS_FILE_DIR"\n'


@pytest.fixture
def aliases(monkeypatch, tmp_path):
    config_dir = tmp_path / 'home' / '.xts'
    config_dir.mkdir(parents=True)
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setattr(xts_alias, 'CACHE_DIR', str(config_dir))
    monkeypatch.setattr(xts_alias, 'ALIAS_FILE', str(config_dir / 'aliases.json'))
    monkeypatch.delenv('XTS_FILE_DIR', raising=False)
    return config_dir


def run_xts(monkeypatch, argv):
    monkeypatch.setattr(sys, 'argv', ['xts'] + argv)
    with pytest.raises(SystemExit) as exc:
        XTS().run()
    return exc.value.code


def repo(tmp_path, files):
    folder = tmp_path / 'ut-core'
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)
    return folder


def test_a_folder_with_one_xts_file_is_added_under_the_given_name(tmp_path, aliases):
    folder = repo(tmp_path, {'ut.xts': PRINT_DIR})
    added = xts_alias.add_alias_from_input(str(folder), 'ut')
    assert [name for name, _ in added] == ['ut']
    assert xts_alias._get_source(xts_alias.load_aliases()['ut']) == str(folder / 'ut.xts')


def test_name_then_folder_is_accepted_as_in_xts_2_0(tmp_path, monkeypatch, aliases):
    folder = repo(tmp_path, {'ut.xts': PRINT_DIR})
    monkeypatch.chdir(folder)
    assert run_xts(monkeypatch, ['alias', 'add', 'ut', '.']) == 0
    assert list(xts_alias.load_aliases()) == ['ut']


def test_the_file_can_live_in_an_xts_folder(tmp_path, aliases):
    folder = repo(tmp_path, {'xts/ut.xts': PRINT_DIR, 'README.md': 'x'})
    assert [name for name, _ in xts_alias.add_alias_from_input(str(folder), 'ut')] == ['ut']


def test_the_named_file_is_chosen_from_several(tmp_path, aliases):
    folder = repo(tmp_path, {'ut.xts': PRINT_DIR, 'test.xts': PRINT_DIR})
    added = xts_alias.add_alias_from_input(str(folder), 'ut')
    assert added[0][0] == 'ut'
    assert xts_alias._get_source(xts_alias.load_aliases()['ut']) == str(folder / 'ut.xts')


def test_several_unrelated_files_are_still_added_one_each(tmp_path, aliases):
    folder = repo(tmp_path, {'a.xts': PRINT_DIR, 'b.xts': PRINT_DIR})
    assert sorted(name for name, _ in xts_alias.add_alias_from_input(str(folder), 'm')) == ['m/a', 'm/b']


def test_dot_takes_the_prefix_from_the_folder_name(tmp_path, monkeypatch, aliases):
    folder = repo(tmp_path, {'a.xts': PRINT_DIR, 'b.xts': PRINT_DIR})
    monkeypatch.chdir(folder)
    assert sorted(name for name, _ in xts_alias.add_alias_from_input('.', None)) == ['ut-core/a', 'ut-core/b']


def test_a_folder_with_no_xts_file_is_an_error(tmp_path, aliases):
    folder = repo(tmp_path, {'README.md': 'x'})
    with pytest.raises(FileNotFoundError, match='No .xts files'):
        xts_alias.add_alias_from_input(str(folder), 'ut')


def test_giving_the_name_twice_is_refused(tmp_path, monkeypatch, aliases):
    folder = repo(tmp_path, {'ut.xts': PRINT_DIR})
    assert run_xts(monkeypatch, ['alias', 'add', 'ut', str(folder), '--name', 'x']) == 2
    assert xts_alias.load_aliases() == {}


def test_commands_get_the_folder_of_their_xts_file(tmp_path, monkeypatch, aliases, capfd):
    folder = repo(tmp_path, {'ut.xts': PRINT_DIR})
    xts_alias.add_alias_from_input(str(folder), 'ut')
    monkeypatch.chdir(tmp_path)
    assert run_xts(monkeypatch, ['ut', 'run', 'where']) == 0
    assert f'dir={folder}' in capfd.readouterr().out


def test_a_url_alias_gets_no_file_dir(tmp_path, monkeypatch, aliases):
    cached = tmp_path / 'cached.xts'
    cached.write_text(PRINT_DIR)
    xts_alias.add_alias('remote', str(cached), 'http://example.invalid/ut.xts')
    assert xts_alias.resolve_alias_source_dir('remote') is None
    monkeypatch.setenv('XTS_FILE_DIR', '/stale')
    run_xts(monkeypatch, ['remote', 'run', 'where'])
    assert 'XTS_FILE_DIR' not in os.environ


BUILTINS = ['alias', 'alias_name', 'create', 'demo', 'migrate', 'validate']


@pytest.mark.parametrize('name', BUILTINS)
def test_an_alias_named_after_a_builtin_is_refused(tmp_path, monkeypatch, aliases, capsys, name):
    folder = repo(tmp_path, {f'{name}.xts': PRINT_DIR})
    source = str(folder / f'{name}.xts')
    for argv in ([source], [str(folder)], [source, '--name', name], [name, source]):
        assert run_xts(monkeypatch, ['alias', 'add'] + argv) == 2
        assert f'"{name}"' in capsys.readouterr().err
    assert xts_alias.load_aliases() == {}
    assert list(aliases.glob('*.xts')) == []


def test_a_builtin_name_is_refused_for_a_url_before_fetching(monkeypatch, aliases):
    monkeypatch.setattr(xts_alias.requests, 'get', lambda url: pytest.fail('fetched'))
    with pytest.raises(ValueError, match='"demo"'):
        xts_alias.add_alias_from_input('http://example.invalid/demo.xts', None)


def test_builtin_names_match_the_parser(monkeypatch, aliases):
    parser = XTS()._setup_first_parser()
    subparsers, = (a for a in parser._actions if a.dest == 'alias_name')
    assert set(subparsers.choices) | {'alias_name'} == set(xts_alias.BUILTIN_NAMES)


@pytest.mark.parametrize('name', BUILTINS)
def test_a_stored_alias_named_after_a_builtin_is_skipped_and_removable(tmp_path, monkeypatch, aliases, capfd, name):
    folder = repo(tmp_path, {'ut.xts': PRINT_DIR})
    xts_alias.add_alias_from_input(str(folder), 'ut')
    stored = xts_alias.load_aliases()
    stored[name] = stored['ut']
    (aliases / 'aliases.json').write_text(json.dumps(stored))
    assert run_xts(monkeypatch, ['ut', 'run', 'where']) == 0
    out, err = capfd.readouterr()
    assert f'dir={folder}' in out
    assert f'"{name}"' in err and f'xts alias remove {name}' in ' '.join(err.split())
    assert run_xts(monkeypatch, ['alias', 'remove', name]) == 0
    assert list(xts_alias.load_aliases()) == ['ut']


def test_create_wizard_reports_a_refused_alias_name(tmp_path, monkeypatch, aliases, capsys):
    answers = iter(['run', 'hello', 'Say hello', 'echo hello', 'demo'])
    confirms = iter([False, True])
    monkeypatch.setattr(create.Prompt, 'ask', lambda *args, **kwargs: next(answers))
    monkeypatch.setattr(create.Confirm, 'ask', lambda *args, **kwargs: next(confirms))
    assert create.run_create(str(tmp_path / 'demo.xts')) == 1
    assert 'Alias not added' in capsys.readouterr().out
    assert (tmp_path / 'demo.xts').exists() and xts_alias.load_aliases() == {}
