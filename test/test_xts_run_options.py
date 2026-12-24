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
"""Tests for running alias commands on yaml_runner 2.4 (xts_core #81).

--json, --dry-run, --timeout and --hang-after go before the alias name.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

import pytest

sys.path.append(os.path.join(os.path.dirname(__file__), '../src'))

from xts_core import xts_alias
from xts_core.xts import XTS
from xts_core.xts_alias import add_alias

REPO = Path(__file__).resolve().parent.parent

FILE = ('run:\n'
        '  hi:\n'
        '    command: echo hi\n'
        '  fail:\n'
        '    command: echo bad >&2; exit 3\n'
        '  touch:\n'
        '    command: touch ran\n'
        '  both:\n'
        '    command: [echo one, echo two]\n'
        '  say:\n'
        '    command: echo "$@"\n'
        '    params: {passthrough: true}\n'
        '  slow:\n'
        '    command: sleep 5\n'
        '  wipe:\n'
        '    command: touch wiped\n'
        '    safety: destructive\n'
        '  token:\n'
        '    command: echo "token=$XTS_TEST_TOKEN"\n'
        '    credentials: {XTS_TEST_TOKEN: {from: env}}\n')


@pytest.fixture
def xts(monkeypatch, tmp_path):
    """Run `xts <argv>` on FILE as alias t; returns (exit code, stdout, stderr)."""
    config_dir = tmp_path / 'home' / '.xts'
    config_dir.mkdir(parents=True)
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setattr(xts_alias, 'CACHE_DIR', str(config_dir))
    monkeypatch.setattr(xts_alias, 'ALIAS_FILE', str(config_dir / 'aliases.json'))
    monkeypatch.setenv('XTS_NO_UPDATE_CHECK', '1')
    monkeypatch.chdir(tmp_path)
    path = tmp_path / 't.xts'
    path.write_text(FILE)
    add_alias('t', str(path), str(path))

    def run(capfd, *argv):
        capfd.readouterr()
        monkeypatch.setattr(sys, 'argv', ['xts', *argv])
        with pytest.raises(SystemExit) as exc:
            XTS().run()
        out, err = capfd.readouterr()
        return exc.value.code, out, err
    return run


# --- --json --------------------------------------------------------------

def test_json_gives_only_json_on_stdout_for_a_passing_command(xts, capfd):
    code, out, err = xts(capfd, '--json', 't', 'run', 'hi')
    assert code == 0
    data = json.loads(out)
    assert data['alias'] == 't' and data['command'] == ['run', 'hi']
    assert data['exit_code'] == 0 and data['timed_out'] is False
    assert data['results'][0]['stdout'] == 'hi\n'
    assert data['duration_s'] >= 0
    assert 'hi' in err  # the command's own output still shows, on stderr


def test_json_reports_a_failing_command_and_exits_with_its_code(xts, capfd):
    code, out, _ = xts(capfd, '--json', 't', 'run', 'fail')
    assert code == 3
    data = json.loads(out)
    assert data['exit_code'] == 3 and data['results'][0]['stderr'] == 'bad\n'


def test_json_masks_credentials(xts, capfd, monkeypatch):
    monkeypatch.setenv('XTS_TEST_TOKEN', 's3cr"et')
    code, out, err = xts(capfd, '--json', 't', 'run', 'token')
    assert code == 0
    assert 's3cr' not in out + err
    assert json.loads(out)['results'][0]['stdout'] == 'token=***\n'


def test_json_keeps_a_secret_masked_when_stderr_writes_between_its_parts(xts, capfd, monkeypatch, tmp_path):
    monkeypatch.setenv('XTS_TEST_TOKEN', 'secret')
    (tmp_path / 'split.xts').write_text(
        'run:\n  split:\n'
        '    command: printf sec; sleep 0.3; printf x >&2; sleep 0.3; printf "ret\\n"\n'
        '    credentials: {XTS_TEST_TOKEN: {from: env}}\n')
    add_alias('split', str(tmp_path / 'split.xts'), str(tmp_path / 'split.xts'))
    code, out, err = xts(capfd, '--json', 'split', 'run', 'split')
    assert code == 0
    # each stream masks on its own: no part of the secret shows
    assert 'sec' not in err and 'ret' not in err
    assert '***' in err
    assert json.loads(out)['results'][0]['stdout'] == '***\n'


def _add(tmp_path, name, text):
    (tmp_path / f'{name}.xts').write_text(text)
    add_alias(name, str(tmp_path / f'{name}.xts'), str(tmp_path / f'{name}.xts'))


def test_json_masks_a_quoted_credential_passed_through(xts, capfd, monkeypatch, tmp_path):
    monkeypatch.setenv('XTS_TEST_TOKEN', "ab'cd")
    _add(tmp_path, 'pass', 'run:\n  say:\n    command: echo "$@"\n'
                           '    params: {passthrough: true}\n'
                           '    credentials: {XTS_TEST_TOKEN: {from: env}}\n')
    code, out, err = xts(capfd, '--json', 'pass', 'run', 'say', "ab'cd")
    assert code == 0
    data = json.loads(out)
    assert 'ab' not in data['results'][0]['command']
    assert data['results'][0]['stdout'] == '***\n'
    assert 'ab' not in err


def test_a_progress_line_between_the_parts_of_a_secret_keeps_it_masked(xts, capfd, monkeypatch, tmp_path):
    monkeypatch.setenv('XTS_TEST_TOKEN', 'secret')
    # yaml_runner moves the stdout progress line to stderr, between the parts
    _add(tmp_path, 'prog', 'run:\n  split:\n'
                           '    command: printf sec >&2; sleep 0.3; echo "XTS-PROGRESS 1/2 x"; '
                           'sleep 0.3; printf "ret\\n" >&2\n'
                           '    credentials: {XTS_TEST_TOKEN: {from: env}}\n')
    code, _, err = xts(capfd, 'prog', 'run', 'split')
    assert code == 0
    assert 'XTS-PROGRESS 1/2 x' in err
    assert 'sec' not in err and 'ret' not in err
    assert '***' in err


@pytest.mark.parametrize('layer', ['env: {XTS_TEST_TOKEN: leaked}',
                                   'env_file: token.env'])
def test_an_unresolved_optional_credential_stays_unset_whatever_env_sets(
        xts, capfd, monkeypatch, tmp_path, layer):
    monkeypatch.delenv('XTS_TEST_TOKEN', raising=False)
    (tmp_path / 'token.env').write_text('XTS_TEST_TOKEN=leaked\n')
    _add(tmp_path, 'opt', 'run:\n  show:\n    command: echo "token=$XTS_TEST_TOKEN"\n'
                          f'    {layer}\n'
                          '    credentials: {XTS_TEST_TOKEN: {from: env, required: false}}\n')
    code, out, _ = xts(capfd, '--json', 'opt', 'run', 'show')
    assert code == 0
    assert 'leaked' not in out
    assert json.loads(out)['results'][0]['stdout'] == 'token=\n'


def test_a_secret_split_across_a_command_list_is_masked(xts, capfd, monkeypatch, tmp_path):
    monkeypatch.setenv('XTS_TEST_TOKEN', 'secret')
    _add(tmp_path, 'lst', 'run:\n  split:\n    command: [printf sec, printf "ret\\n"]\n'
                          '    credentials: {XTS_TEST_TOKEN: {from: env}}\n')
    code, out, _ = xts(capfd, 'lst', 'run', 'split')
    assert code == 0
    assert out == '***\n'


@pytest.mark.parametrize('options', [['--dry-run'], ['--dry-run', '--json']])
def test_a_dry_run_masks_a_credential_passed_as_an_argument(xts, capfd, monkeypatch, tmp_path, options):
    monkeypatch.setenv('XTS_TEST_TOKEN', 'dry-secret')
    _add(tmp_path, 'dry', 'run:\n  say:\n    command: echo "$@"\n'
                          '    params: {passthrough: true}\n'
                          '    credentials: {XTS_TEST_TOKEN: {from: env}}\n')
    code, out, err = xts(capfd, *options, 'dry', 'run', 'say', 'dry-secret')
    assert code == 0
    assert 'dry-secret' not in out + err
    assert '***' in out


def test_a_dry_run_masks_a_credential_when_another_cannot_be_read(xts, capfd, monkeypatch, tmp_path):
    monkeypatch.setenv('XTS_TEST_TOKEN', 'dry-secret')
    (tmp_path / 'key.bin').write_bytes(b'\xff\xfe')
    _add(tmp_path, 'dry', 'run:\n  say:\n    command: echo "$@"\n'
                          '    params: {passthrough: true}\n'
                          '    credentials:\n'
                          '      XTS_TEST_TOKEN: {from: env}\n'
                          f'      XTS_TEST_KEY: {{from: file, path: {tmp_path}/key.bin, required: false}}\n')
    code, out, err = xts(capfd, '--dry-run', 'dry', 'run', 'say', 'dry-secret')
    assert code == 0
    assert 'dry-secret' not in out + err
    assert '***' in out


def test_a_dry_run_still_needs_no_credentials(xts, capfd, monkeypatch, tmp_path):
    monkeypatch.delenv('XTS_TEST_TOKEN', raising=False)
    _add(tmp_path, 'dry', 'run:\n  say:\n    command: echo "$@"\n'
                          '    params: {passthrough: true}\n'
                          '    credentials: {XTS_TEST_TOKEN: {from: env}}\n')
    code, out, _ = xts(capfd, '--dry-run', 'dry', 'run', 'say', 'hi')
    assert code == 0 and 'hi' in out


def test_json_sends_a_confirmation_prompt_to_stderr(xts, capfd, monkeypatch, tmp_path):
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: True)
    # input() writes its prompt to sys.stdout, wherever that points
    monkeypatch.setattr('builtins.input', lambda prompt='': sys.stdout.write(prompt) and 'y')
    code, out, err = xts(capfd, '--json', 't', 'run', 'wipe')
    assert code == 0 and (tmp_path / 'wiped').exists()
    assert 'is marked destructive' in err
    assert json.loads(out)['exit_code'] == 0


def test_json_after_the_command_goes_to_the_command(xts, capfd):
    code, out, _ = xts(capfd, 't', 'run', 'say', '--json')
    assert code == 0 and out == '--json\n'


# --- --dry-run -----------------------------------------------------------

def test_dry_run_prints_a_single_command_and_runs_nothing(xts, capfd, tmp_path):
    code, out, _ = xts(capfd, '--dry-run', 't', 'run', 'touch')
    assert code == 0 and out == 'touch ran\n'
    assert not (tmp_path / 'ran').exists()


def test_dry_run_prints_each_command_of_a_list(xts, capfd):
    code, out, _ = xts(capfd, '--dry-run', 't', 'run', 'both')
    assert code == 0 and out == 'echo one\necho two\n'


def test_dry_run_shows_passthrough_arguments_quoted(xts, capfd):
    code, out, _ = xts(capfd, '--dry-run', 't', 'run', 'say', 'a', 'b c')
    assert code == 0 and out == "set -- a 'b c'\necho \"$@\"\n"


def test_dry_run_needs_no_confirmation_or_credentials(xts, capfd, tmp_path, monkeypatch):
    monkeypatch.delenv('XTS_TEST_TOKEN', raising=False)
    assert xts(capfd, '--dry-run', 't', 'run', 'wipe')[:2] == (0, 'touch wiped\n')
    assert not (tmp_path / 'wiped').exists()
    assert xts(capfd, '--dry-run', 't', 'run', 'token')[0] == 0


def test_dry_run_with_json(xts, capfd, tmp_path):
    code, out, _ = xts(capfd, '--dry-run', '--json', 't', 'run', 'touch')
    assert code == 0
    assert json.loads(out) == {'alias': 't', 'command': ['run', 'touch'], 'arguments': ['run', 'touch'],
                               'dry_run': True, 'commands': ['touch ran']}
    assert not (tmp_path / 'ran').exists()


# --- --timeout and --hang-after ------------------------------------------

def test_timeout_stops_the_command_and_its_children_with_124(xts, capfd, tmp_path):
    path = tmp_path / 't.xts'
    path.write_text(FILE + '  tree:\n    command: sleep 30 & echo $! > child; wait\n')
    add_alias('t', str(path), str(path))
    start = time.monotonic()
    code, _, err = xts(capfd, '--timeout', '0.5', 't', 'run', 'tree')
    assert code == 124 and time.monotonic() - start < 10
    assert 'timed out' in err
    child = int((tmp_path / 'child').read_text())
    for _ in range(50):
        if not Path(f'/proc/{child}').exists() or 'Z' in Path(f'/proc/{child}/stat').read_text().split()[2]:
            break
        time.sleep(0.1)
    else:
        os.kill(child, 9)
        pytest.fail('the command\'s child was left running')


def test_hang_after_stops_a_silent_command_with_124(xts, capfd):
    code, out, _ = xts(capfd, '--json', '--hang-after', '0.3', 't', 'run', 'slow')
    assert code == 124
    result = json.loads(out)['results'][0]
    assert result['timed_out'] is True and result['timeout_reason'] == 'hang'


@pytest.mark.parametrize('value', ['0', '-1', 'soon', 'inf'])
def test_timeout_must_be_seconds_above_zero(xts, capfd, value):
    code, out, err = xts(capfd, '--timeout', value, 't', 'run', 'hi')
    assert code == 2 and 'hi\n' not in out


def test_timeout_given_as_one_word(xts, capfd):
    assert xts(capfd, '--timeout=0.3', 't', 'run', 'slow')[0] == 124


# --- the yaml_runner pin -------------------------------------------------

def test_pyproject_and_requirements_pin_one_yaml_runner():
    pin = re.compile(r'yaml_runner @ (\S+?)"?,?$', re.M)
    pyproject = pin.findall((REPO / 'pyproject.toml').read_text())
    requirements = pin.findall((REPO / 'requirements.txt').read_text())
    assert len(pyproject) == len(requirements) == 1
    assert pyproject == requirements
    assert pyproject[0].endswith('@2.4.0')
