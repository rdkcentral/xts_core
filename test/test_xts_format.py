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
"""Tests for the .xts format (xts_core #80).

Schema versioning with legacy support, structured metadata, safety,
credentials, env/env_file/exports and the required xts version.

Golden legacy files: examples/*.xts and test/golden/allocator.xts, copied
unchanged from rdkcentral/xts_allocator_server (branch
feature/28-task-bish-bash-bosh, commit a309f76) with its command_groups.
"""
import os
import sys
from pathlib import Path

import pytest
import yaml

sys.path.append(os.path.join(os.path.dirname(__file__), '../src'))

from xts_core import xts_alias, xts_format
from xts_core.xts import XTS
from xts_core.xts_alias import add_alias
from xts_core.xts_credentials import CredentialError, resolve_credentials
from xts_core.xts_migrate import migrate_text, run_migrate

REPO = Path(__file__).resolve().parent.parent
GOLDEN = sorted(REPO.glob('examples/*.xts')) + [REPO / 'test' / 'golden' / 'allocator.xts']
LEGACY_GOLDEN = [REPO / 'examples' / 'hello_world.xts', REPO / 'test' / 'golden' / 'allocator.xts']


@pytest.fixture
def aliases(monkeypatch, tmp_path):
    """Isolated alias store, as in test_xts_all_cases.py."""
    config_dir = tmp_path / 'home' / '.xts'
    config_dir.mkdir(parents=True)
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setattr(xts_alias, 'CACHE_DIR', str(config_dir))
    monkeypatch.setattr(xts_alias, 'ALIAS_FILE', str(config_dir / 'aliases.json'))
    return config_dir


@pytest.fixture
def version(monkeypatch):
    """Pin the running xts version."""
    def _set(value):
        monkeypatch.setattr(xts_format, 'xts_version', lambda: value)
    _set('2.1.0')
    return _set


def write(tmp_path, text, name='t.xts'):
    path = tmp_path / name
    path.write_text(text)
    return path


def run_xts(monkeypatch, argv):
    monkeypatch.setattr(sys, 'argv', ['xts'] + argv)
    with pytest.raises(SystemExit) as exc:
        XTS().run()
    return exc.value.code


def run_alias(monkeypatch, aliases, path, argv, name='t'):
    add_alias(name, str(path), str(path))
    return run_xts(monkeypatch, [name] + argv)


def validate(path):
    with pytest.raises(SystemExit) as exc:
        XTS()._run_validate_command([str(path)])
    return exc.value.code


# --- Golden legacy files -------------------------------------------------

@pytest.mark.parametrize('path', GOLDEN, ids=lambda p: p.name)
def test_golden_files_validate(path, capsys, version):
    assert validate(path) == 0
    assert 'Validation passed' in capsys.readouterr().out


@pytest.mark.parametrize('path', GOLDEN, ids=lambda p: p.name)
def test_golden_files_match_published_json_schema(path):
    data = yaml.safe_load(path.read_text())
    assert xts_format.json_schema_errors(data, 1) == []


@pytest.mark.parametrize('path', LEGACY_GOLDEN, ids=lambda p: p.name)
def test_legacy_golden_files_load_as_xts1(path):
    doc = xts_format.load_document(yaml.safe_load(path.read_text()), str(path))
    assert doc.schema == 'xts/1' and doc.is_legacy and doc.commands


def test_legacy_runner_view_is_unchanged_for_hello_world():
    """yaml_runner gets exactly what 2.0.0 gave it for an old file."""
    path = REPO / 'examples' / 'hello_world.xts'
    xts = XTS()
    xts._xts_config = yaml.safe_load(path.read_text())
    old = xts._get_command_sections()
    new = xts_format.load_document(xts._xts_config).runner_config()
    assert new == old


def test_hello_world_golden_runs(monkeypatch, aliases, capfd):
    path = REPO / 'examples' / 'hello_world.xts'
    assert run_alias(monkeypatch, aliases, path, ['run', 'example', 'list']) == 0
    out = capfd.readouterr().out
    assert 'These' in out and 'echoes' in out


def test_hello_world_passthrough_golden_runs(monkeypatch, aliases, capfd):
    path = REPO / 'examples' / 'hello_world.xts'
    assert run_alias(monkeypatch, aliases, path, ['run', 'echo_passthrough', 'a', '--yes']) == 0
    assert 'a --yes' in capfd.readouterr().out


def test_allocator_golden_with_command_groups_runs(monkeypatch, aliases, capfd):
    path = REPO / 'test' / 'golden' / 'allocator.xts'
    assert run_alias(monkeypatch, aliases, path, ['guide_search'], name='allocator') == 0
    assert 'Search Tips' in capfd.readouterr().out


# --- Structured metadata ---------------------------------------------------

def test_list_and_map_metadata_pass(tmp_path, capsys):
    path = write(tmp_path, (
        'covers: [a, b]\n'
        'run:\n'
        '  tags: [x, y]\n'
        '  owner: {team: t}\n'
        '  hi:\n'
        '    command: echo hi\n'
        '    level: [L1, L2]\n'
        '    extra: {nested: {deep: [1, 2]}}\n'))
    assert validate(path) == 0
    doc = xts_format.load_file(str(path))
    assert doc.commands[('run', 'hi')].metadata['level'] == ['L1', 'L2']
    assert doc.groups[('run',)].metadata['tags'] == ['x', 'y']


def test_group_metadata_is_hidden_from_yaml_runner(tmp_path, monkeypatch, aliases, capfd):
    path = write(tmp_path, 'run:\n  tags: [x]\n  owner: {team: t}\n  safety: safe\n'
                           '  hi:\n    command: echo hi there\n')
    assert run_alias(monkeypatch, aliases, path, ['run', 'hi']) == 0
    assert 'hi there' in capfd.readouterr().out


@pytest.mark.parametrize('text, message', [
    ('run:\n  hi:\n    command: 5\n', 'expected a string or list'),
    ('run:\n  hi:\n    command: [echo a, 3]\n', 'all entries must be strings'),
    ('run:\n  hi:\n    command: echo "a\n', 'unbalanced quotes'),
    ('run:\n  - name: hello\n    command: echo hi\n', 'lists are not supported'),
])
def test_bad_command_still_fails(tmp_path, capsys, text, message):
    assert validate(write(tmp_path, text)) == 1
    assert message in capsys.readouterr().out


def test_multiline_script_is_checked_with_bash(tmp_path, capsys):
    good = write(tmp_path, "run:\n  hi:\n    command: |\n      cat <<'EOF'\n      don't\n      EOF\n", 'g.xts')
    bad = write(tmp_path, 'run:\n  hi:\n    command: |\n      if true; then\n      echo x\n', 'b.xts')
    assert validate(good) == 0
    assert validate(bad) == 1


@pytest.mark.parametrize('inputs', [
    '{name: x}',
    '[{type: string}]',
    '[{name: x, type: colour}]',
    '[{name: x, required: "yes"}]',
    '[{name: x, help: 3}]',
    '[plain]',
])
def test_malformed_inputs_fail(tmp_path, capsys, inputs):
    path = write(tmp_path, f'run:\n  hi:\n    command: echo hi\n    inputs: {inputs}\n')
    assert validate(path) == 1
    assert 'inputs' in capsys.readouterr().out.lower()


def test_good_inputs_pass(tmp_path):
    path = write(tmp_path, 'run:\n  hi:\n    command: echo hi\n    inputs:\n'
                           '      - {name: image, type: path, required: true, help: Image, default: a}\n')
    assert validate(path) == 0
    assert xts_format.load_file(str(path)).commands[('run', 'hi')].inputs[0]['name'] == 'image'


def test_reserved_name_used_as_command_stays_a_command(tmp_path, capsys):
    path = write(tmp_path, 'setup:\n  env:\n    command: echo env\n')
    assert validate(path) == 0
    assert 'kept as a command' in capsys.readouterr().out
    assert ('setup', 'env') in xts_format.load_file(str(path)).commands


# --- Schema versions -------------------------------------------------------

def test_declared_xts1_loads(tmp_path):
    doc = xts_format.load_file(str(write(tmp_path, 'schema: xts/1\nrun:\n  hi:\n    command: echo\n')))
    assert doc.schema == 'xts/1' and not doc.is_legacy


@pytest.mark.parametrize('value', ['xts/one', '1', 'xts/0', 'yts/1'])
def test_malformed_schema_fails(tmp_path, capsys, value):
    path = write(tmp_path, f'schema: "{value}"\nrun:\n  hi:\n    command: echo\n')
    assert validate(path) == 1
    assert 'Invalid schema' in capsys.readouterr().out


def test_newer_schema_is_refused_by_validate(tmp_path, capsys):
    path = write(tmp_path, 'schema: xts/2\nrun:\n  hi:\n    command: echo\n')
    assert validate(path) == 1
    out = capsys.readouterr().out
    assert 'schema xts/2' in out and 'Upgrade xts' in out


def test_newer_schema_is_refused_at_run(tmp_path, monkeypatch, aliases, capfd):
    path = write(tmp_path, 'schema: xts/2\nrequires: {xts: ">=9.0"}\nrun:\n  hi:\n    command: touch ran\n')
    monkeypatch.chdir(tmp_path)
    assert run_alias(monkeypatch, aliases, path, ['run', 'hi']) == 1
    out = capfd.readouterr().out
    assert 'Upgrade xts' in out and '>=9.0' in out
    assert not (tmp_path / 'ran').exists()


def test_loaders_for_several_majors_give_one_model(monkeypatch):
    """A second major's loader feeds the same model; old files still load."""
    def load_v2(data, source, declared, check_shell=True):
        legacy = {k: v for k, v in data['commands'].items()}
        doc = xts_format._load_v1(legacy, source, True, check_shell)
        doc.schema_major = 2
        return doc
    monkeypatch.setitem(xts_format.LOADERS, 2, load_v2)
    monkeypatch.setattr(xts_format, 'SUPPORTED_MAJORS', (1, 2))
    monkeypatch.setattr(xts_format, 'LATEST_MAJOR', 2)
    v1 = xts_format.load_document({'run': {'hi': {'command': 'echo'}}})
    v2 = xts_format.load_document({'schema': 'xts/2', 'commands': {'run': {'hi': {'command': 'echo'}}}})
    assert v1.runner_config() == v2.runner_config()
    assert (v1.schema, v2.schema) == ('xts/1', 'xts/2')


# --- Required xts version ----------------------------------------------------

def test_requires_newer_xts_is_refused_at_run(tmp_path, monkeypatch, aliases, capfd, version):
    version('2.0.0')
    path = write(tmp_path, 'requires: {xts: ">=2.1"}\nrun:\n  hi:\n    command: touch ran\n')
    monkeypatch.chdir(tmp_path)
    assert run_alias(monkeypatch, aliases, path, ['run', 'hi']) == 1
    out = capfd.readouterr().out
    assert 'needs xts >=2.1' in out and 'this is xts 2.0.0' in out and 'Upgrade xts' in out
    assert not (tmp_path / 'ran').exists()


def test_requires_met_runs(tmp_path, monkeypatch, aliases, capfd, version):
    version('2.1.0')
    path = write(tmp_path, 'requires: {xts: ">=2.1, <3"}\nrun:\n  hi:\n    command: echo ran ok\n')
    assert run_alias(monkeypatch, aliases, path, ['run', 'hi']) == 0
    assert 'ran ok' in capfd.readouterr().out


def test_requires_checked_on_alias_add(tmp_path, monkeypatch, aliases, version):
    version('2.0.0')
    path = write(tmp_path, 'requires: {xts: ">=3"}\nrun:\n  hi:\n    command: echo\n')
    assert run_xts(monkeypatch, ['alias', 'add', str(path), '--name', 'new']) == 2
    assert 'new' not in xts_alias.load_aliases()


def test_newer_schema_checked_on_alias_add_for_a_directory(tmp_path, monkeypatch, aliases):
    folder = tmp_path / 'mods'
    folder.mkdir()
    write(folder, 'run:\n  hi:\n    command: echo\n', 'a.xts')
    write(folder, 'schema: xts/7\nrun:\n  hi:\n    command: echo\n', 'b.xts')
    with pytest.raises(xts_format.SchemaTooNewError):
        xts_alias.add_alias_from_input(str(folder), None)
    assert xts_alias.load_aliases() == {}


def test_requires_checked_on_refresh_keeps_old_copy(tmp_path, monkeypatch, aliases, version):
    version('2.1.0')
    path = write(tmp_path, 'run:\n  hi:\n    command: echo old\n')
    (name, cached), = xts_alias.add_alias_from_input(str(path), 'r')
    path.write_text('requires: {xts: ">=5"}\nrun:\n  hi:\n    command: echo new\n')
    with pytest.raises(xts_format.RequiresError):
        xts_alias.refresh_alias('r')
    assert 'echo old' in Path(cached).read_text()


def test_requires_checked_on_url_add(monkeypatch, aliases, version):
    version('2.1.0')

    class Response:
        text = 'requires: {xts: ">=9"}\nrun:\n  hi:\n    command: echo\n'

        def raise_for_status(self):
            pass
    monkeypatch.setattr(xts_alias.requests, 'get', lambda url: Response())
    with pytest.raises(xts_format.RequiresError):
        xts_alias.add_alias_from_input('http://server:5000/allocator.xts', None)
    assert not (aliases / 'allocator.xts').exists()


def test_validator_warns_about_undeclared_newer_keys(tmp_path, capsys, version):
    path = write(tmp_path, 'run:\n  hi:\n    command: echo\n    safety: safe\n')
    assert validate(path) == 0
    assert '"safety"' in capsys.readouterr().out


def test_validator_quiet_when_requires_declared(tmp_path, capsys, version):
    path = write(tmp_path, 'requires: {xts: ">=2.1.0"}\nrun:\n  hi:\n    command: echo\n    safety: safe\n')
    assert validate(path) == 0
    assert 'needs xts' not in capsys.readouterr().out


def test_validator_warns_when_this_xts_is_too_old(tmp_path, capsys, version):
    version('2.0.0')
    path = write(tmp_path, 'requires: {xts: ">=2.1.0"}\nrun:\n  hi:\n    command: echo\n')
    assert validate(path) == 0
    assert 'Warning:' in capsys.readouterr().out


@pytest.mark.parametrize('spec, current, ok', [
    ('>=2.1', '2.1.0', True), ('>=2.1', '2.0.9', False), ('2.1', '2.2', True),
    ('>=2,<3', '3.0', False), ('==2.1.0', '2.1', True), ('!=2.1', '2.1.0', False),
    ('>2.1', '2.1.1', True), ('<=2.1', '2.1.1', False),
])
def test_version_specs(spec, current, ok):
    assert xts_format.version_satisfies(current, spec) is ok


@pytest.mark.parametrize('value', ['"lots"', '2.1', '{python: dspy}'])
def test_malformed_requires_fails(tmp_path, value):
    text = f'requires: {{xts: {value}}}\n' if value != '{python: dspy}' else f'requires: {value}\n'
    assert validate(write(tmp_path, text + 'run:\n  hi:\n    command: echo\n')) == 1


# --- xts migrate -----------------------------------------------------------

LEGACY = '# licence header\n# more\n\nrun:\n  hi:\n    command: echo hi  # keep me\n'


def test_migrate_adds_schema_after_header():
    new, major, declared, target = migrate_text(LEGACY)
    assert (major, declared, target) == (1, False, 1)
    assert new == '# licence header\n# more\n\nschema: xts/1\n\nrun:\n  hi:\n    command: echo hi  # keep me\n'


@pytest.mark.parametrize('path', GOLDEN, ids=lambda p: p.name)
def test_migrated_golden_files_run_the_same(path):
    text = path.read_text()
    new, _, _, _ = migrate_text(text)
    before = xts_format.load_document(yaml.safe_load(text), check_shell=False, check_requires=False)
    after = xts_format.load_document(yaml.safe_load(new), check_shell=False, check_requires=False)
    assert after.runner_config() == before.runner_config()
    assert not after.is_legacy


def test_migrate_dry_run_shows_diff_and_writes_nothing(tmp_path, capsys):
    path = write(tmp_path, LEGACY)
    assert run_migrate([str(path), '--dry-run']) == 0
    out = capsys.readouterr().out
    assert '+schema: xts/1' in out and 'nothing written' in out
    assert path.read_text() == LEGACY


def test_migrate_yes_writes(tmp_path, capsys):
    path = write(tmp_path, LEGACY)
    assert run_migrate([str(path), '--yes']) == 0
    assert '+schema: xts/1' in capsys.readouterr().out
    assert 'schema: xts/1' in path.read_text()
    assert run_migrate([str(path)]) == 0
    assert 'already at the newest schema' in capsys.readouterr().out


def test_migrate_without_tty_or_yes_does_not_write(tmp_path, capsys):
    path = write(tmp_path, LEGACY)
    assert run_migrate([str(path)]) == 1
    assert path.read_text() == LEGACY


def test_migrate_asks_on_a_tty(tmp_path, capsys):
    class Tty:
        def isatty(self):
            return True

        def readline(self):
            return 'y\n'
    path = write(tmp_path, LEGACY)
    assert run_migrate([str(path)], stdin=Tty()) == 0
    assert 'schema: xts/1' in path.read_text()


def test_migrate_refuses_newer_schema(tmp_path, capsys):
    path = write(tmp_path, 'schema: xts/4\nrun:\n  hi:\n    command: echo\n')
    assert run_migrate([str(path), '--yes']) == 1
    assert 'Upgrade xts' in capsys.readouterr().out


def test_migrate_via_cli(tmp_path, monkeypatch, aliases, capsys):
    path = write(tmp_path, LEGACY)
    assert run_xts(monkeypatch, ['migrate', str(path), '--yes']) == 0
    assert path.read_text().count('schema: xts/1') == 1


# --- Safety --------------------------------------------------------------

SAFETY = ('dev:\n'
          '  safety: destructive\n'
          '  flash:\n'
          '    description: Flash it\n'
          '    command: touch flashed\n'
          '  wipe:\n'
          '    command: touch wiped $@\n'
          '    params: {passthrough: true}\n'
          '  status:\n'
          '    safety: safe\n'
          '    command: echo status ok\n')


def test_destructive_refused_without_yes(tmp_path, monkeypatch, aliases, capfd):
    monkeypatch.chdir(tmp_path)
    path = write(tmp_path, SAFETY)
    assert run_alias(monkeypatch, aliases, path, ['dev', 'flash']) == 1
    assert 'marked destructive' in capfd.readouterr().out
    assert not (tmp_path / 'flashed').exists()


def test_destructive_runs_with_yes_after_command(tmp_path, monkeypatch, aliases):
    monkeypatch.chdir(tmp_path)
    path = write(tmp_path, SAFETY)
    assert run_alias(monkeypatch, aliases, path, ['dev', 'wipe', 'extra', '--yes']) == 0
    assert (tmp_path / 'wiped').exists() and (tmp_path / 'extra').exists()
    assert not (tmp_path / '--yes').exists()


def test_destructive_runs_with_global_yes(tmp_path, monkeypatch, aliases):
    monkeypatch.chdir(tmp_path)
    path = write(tmp_path, SAFETY)
    add_alias('t', str(path), str(path))
    assert run_xts(monkeypatch, ['--yes', 't', 'dev', 'flash']) == 0
    assert (tmp_path / 'flashed').exists()


def test_destructive_prompt_on_tty(tmp_path, monkeypatch, aliases):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: True, raising=False)
    answers = iter(['n', 'y'])
    monkeypatch.setattr('builtins.input', lambda prompt: next(answers))
    path = write(tmp_path, SAFETY)
    assert run_alias(monkeypatch, aliases, path, ['dev', 'flash']) == 1
    assert not (tmp_path / 'flashed').exists()
    assert run_xts(monkeypatch, ['t', 'dev', 'flash']) == 0
    assert (tmp_path / 'flashed').exists()


def test_safe_command_in_destructive_group_runs(tmp_path, monkeypatch, aliases, capfd):
    path = write(tmp_path, SAFETY)
    assert run_alias(monkeypatch, aliases, path, ['dev', 'status']) == 0
    assert 'status ok' in capfd.readouterr().out


def test_destructive_marked_in_help(tmp_path, monkeypatch, aliases, capfd):
    path = write(tmp_path, SAFETY)
    assert run_alias(monkeypatch, aliases, path, ['dev', '--help']) == 0
    out = capfd.readouterr().out
    assert 'Flash it (destructive)' in out


def test_bad_safety_fails(tmp_path, capsys):
    assert validate(write(tmp_path, 'run:\n  hi:\n    command: echo\n    safety: risky\n')) == 1
    assert 'safety' in capsys.readouterr().out


def test_safety_follows_the_command_yaml_runner_runs(tmp_path, monkeypatch, aliases, capfd):
    """yaml_runner 2.2 runs the first command with a name; check that one."""
    monkeypatch.chdir(tmp_path)
    path = write(tmp_path, 'a:\n  go:\n    command: touch a_ran\n    safety: destructive\n'
                           'b:\n  go:\n    command: touch b_ran\n')
    assert run_alias(monkeypatch, aliases, path, ['b', 'go']) == 1
    assert not (tmp_path / 'a_ran').exists()


# --- Credentials -----------------------------------------------------------

CREDS = ('credentials:\n'
         '  XTS_TEST_TOKEN: {from: env, required: true}\n'
         'run:\n'
         '  show:\n'
         '    command: [echo "token=$XTS_TEST_TOKEN", printf %s "$XTS_TEST_TOKEN" > seen]\n')


def test_missing_credential_fails_before_running(tmp_path, monkeypatch, aliases, capfd):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv('XTS_TEST_TOKEN', raising=False)
    path = write(tmp_path, CREDS)
    assert run_alias(monkeypatch, aliases, path, ['run', 'show']) == 1
    assert 'XTS_TEST_TOKEN' in capfd.readouterr().out
    assert not (tmp_path / 'seen').exists()


def test_credential_reaches_command_and_is_masked(tmp_path, monkeypatch, aliases, capfd):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('XTS_TEST_TOKEN', 's3cr3t-value')
    path = write(tmp_path, CREDS)
    assert run_alias(monkeypatch, aliases, path, ['run', 'show']) == 0
    out, err = capfd.readouterr()
    assert (tmp_path / 'seen').read_text() == 's3cr3t-value'
    assert 's3cr3t-value' not in out + err
    assert 'token=***' in out


def test_credential_from_file_is_injected(tmp_path, monkeypatch, aliases, capfd):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv('XTS_FILE_TOKEN', raising=False)
    (tmp_path / 'key').write_text('filesecret\n')
    path = write(tmp_path, f'run:\n  credentials:\n    XTS_FILE_TOKEN: {{from: file, path: {tmp_path}/key}}\n'
                           '  show:\n    command: echo "got $XTS_FILE_TOKEN"\n')
    assert run_alias(monkeypatch, aliases, path, ['run', 'show']) == 0
    out = capfd.readouterr().out
    assert 'got ***' in out and 'filesecret' not in out


def test_credential_secret_masked_in_xts_errors(tmp_path, monkeypatch, aliases, capfd):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('XTS_TEST_TOKEN', 'zzsecretzz')
    path = write(tmp_path, CREDS.replace('show:', 'show:\n    params: {passthrough: true}'))
    run_alias(monkeypatch, aliases, path, ['run', 'show', 'zzsecretzz'])
    out, err = capfd.readouterr()
    assert 'zzsecretzz' not in out + err


def test_optional_credential_may_be_missing():
    assert resolve_credentials({'A': {'from': 'env', 'required': False}}, environ={}) == {}


def test_missing_credential_message_names_source_not_value():
    with pytest.raises(CredentialError) as exc:
        resolve_credentials({'A': {'from': 'env', 'var': 'B'}, 'C': {}}, environ={'C': 'value'})
    assert 'A (from environment variable B)' in str(exc.value) and 'value' not in str(exc.value)


def test_keyring_without_package_gives_clear_error(monkeypatch):
    monkeypatch.setitem(sys.modules, 'keyring', None)
    with pytest.raises(CredentialError) as exc:
        resolve_credentials({'A': {'from': 'keyring'}}, environ={})
    assert 'pip install keyring' in str(exc.value)


def test_keyring_credential(monkeypatch):
    class FakeKeyring:
        @staticmethod
        def get_password(service, user):
            return f'{service}:{user}'
    monkeypatch.setitem(sys.modules, 'keyring', FakeKeyring)
    assert resolve_credentials({'A': {'from': 'keyring', 'service': 'lab'}}, environ={}) == {'A': 'lab:A'}


@pytest.mark.parametrize('creds', [
    '{bad-name: {from: env}}', '{A: {from: vault}}', '{A: {from: file}}',
    '{A: {from: env, required: maybe}}', '{A: {from: env, typo: 1}}', '{A: env}', '[A]',
])
def test_malformed_credentials_fail(tmp_path, creds):
    assert validate(write(tmp_path, f'credentials: {creds}\nrun:\n  hi:\n    command: echo\n')) == 1


# --- env, env_file and exports --------------------------------------------

ENV = ('env: {A: outer, B: "1"}\n'
       'env_file: .env\n'
       'run:\n'
       '  env: {A: group}\n'
       '  hi:\n'
       '    command: echo hi\n'
       '    env: {C: "${A:-x}", D: 2, E: true}\n'
       '    env_file: [cmd.env]\n'
       '    exports: [BUILD_ID]\n')


def test_env_keys_accepted_and_layered(tmp_path):
    doc = xts_format.load_file(str(write(tmp_path, ENV)))
    path = ('run', 'hi')
    assert doc.effective_env(path) == {'A': 'group', 'B': '1', 'C': '${A:-x}', 'D': '2', 'E': 'true'}
    assert doc.effective_env_files(path) == ['.env', 'cmd.env']
    assert doc.commands[path].exports == ['BUILD_ID']


def test_env_declared_command_runs_with_notice(tmp_path, monkeypatch, aliases, capfd):
    path = write(tmp_path, ENV)
    assert run_alias(monkeypatch, aliases, path, ['run', 'hi']) == 0
    out, err = capfd.readouterr()
    assert 'hi' in out and 'not applied yet' in err


@pytest.mark.parametrize('text', [
    'env: {1A: x}\n', 'env: {A: [1]}\n', 'env: [A]\n', 'env: {A: null}\n',
    'env_file: []\n', 'env_file: {a: b}\n',
    'run:\n  x:\n    command: echo\n    exports: [bad-name]\n',
    'run:\n  x:\n    command: echo\n    exports: BUILD\n',
    'run:\n  x:\n    command: echo\n    timeout: 0\n',
    'run:\n  x:\n    command: echo\n    timeout: soon\n',
])
def test_malformed_env_keys_fail(tmp_path, text):
    if 'run:' not in text:
        text += 'run:\n  hi:\n    command: echo\n'
    assert validate(write(tmp_path, text)) == 1


# --- The published JSON Schema agrees with the loader ------------------------

AGREEMENT = [
    'run:\n  hi:\n    command: echo\n',
    'covers: [a]\nrun:\n  t: [x]\n  hi:\n    command: echo\n    m: {a: [1]}\n',
    'run:\n  hi:\n    command: 5\n',
    'run:\n  - command: echo\n',
    'run:\n  hi:\n    command: echo\n    inputs: [{type: string}]\n',
    'run:\n  hi:\n    command: echo\n    safety: risky\n',
    'credentials: {A: {from: file}}\nrun:\n  hi:\n    command: echo\n',
    'credentials: {A: {from: env, typo: 1}}\nrun:\n  hi:\n    command: echo\n',
    'env: {A: [1]}\nrun:\n  hi:\n    command: echo\n',
    'setup:\n  env:\n    command: echo\n',
    'requires: {xts: ">=2.1"}\nrun:\n  hi:\n    command: echo\n',
    'requires: {xts: 2.1}\nrun:\n  hi:\n    command: echo\n',
    'schema: xts/1\nrun:\n  hi:\n    command: echo\n',
    'meta: {env: [not, checked], safety: whatever}\nrun:\n  hi:\n    command: echo\n',
    'run:\n  hi:\n    command: echo\n    timeout: -1\n',
]


@pytest.mark.parametrize('text', AGREEMENT)
def test_json_schema_agrees_with_loader(text):
    data = yaml.safe_load(text)
    try:
        xts_format.load_document(data, check_requires=False)
        loader_ok = True
    except xts_format.XtsFormatError:
        loader_ok = False
    errors = xts_format.json_schema_errors(data, 1)
    assert errors is not None, 'jsonschema must be installed for this test'
    assert (errors == []) is loader_ok, errors


# --- Legacy files that break the format still run ----------------------------

def test_legacy_file_with_format_error_still_runs(tmp_path, monkeypatch, aliases, capfd):
    path = write(tmp_path, 'run:\n  hi:\n    command: echo still runs\n    safety: risky\n')
    assert run_alias(monkeypatch, aliases, path, ['run', 'hi']) == 0
    out, err = capfd.readouterr()
    assert 'still runs' in out and 'Running it as before' in err


def test_declared_file_with_format_error_is_refused(tmp_path, monkeypatch, aliases, capfd):
    path = write(tmp_path, 'schema: xts/1\nrun:\n  hi:\n    command: echo nope\n    safety: risky\n')
    assert run_alias(monkeypatch, aliases, path, ['run', 'hi']) == 1
    assert 'xts validate' in capfd.readouterr().out


def test_validate_works_without_optional_jsonschema(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, 'jsonschema', None)
    assert xts_format.json_schema_errors({}, 1) is None
    assert validate(REPO / 'examples' / 'hello_world.xts') == 0
