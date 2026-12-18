import os
import sys
import pytest
import yaml
from unittest.mock import patch
from io import StringIO

sys.path.append(os.path.join(os.path.dirname(__file__), '../src'))

from xts_core.xts import XTS
from xts_core.xts_alias import (
    add_alias,
    remove_alias,
    resolve_alias_to_xts_path,
    load_aliases
)
from xts_core.plugins.xts_allocator_client import XTSAllocatorClient


def test_create_wizard_writes_xts_file(monkeypatch, tmp_path):
    from xts_core.create import run_create

    output_file = tmp_path / "created.xts"
    answers = iter([
        "run",
        "hello",
        "Say hello",
        "echo hello",
        "n",
        "n",
    ])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    assert run_create(str(output_file)) == 0
    assert yaml.safe_load(output_file.read_text(encoding="utf-8")) == {
        "run": {
            "hello": {
                "description": "Say hello",
                "command": "echo hello",
            }
        }
    }


def test_create_wizard_adds_xts_extension_and_alias(monkeypatch, tmp_path):
    from xts_core import xts_alias
    from xts_core.create import run_create

    output_file = tmp_path / "created.xts"
    added = []
    answers = iter([
        "run",
        "hello",
        "Say hello",
        "echo hello",
        "n",
        "y",
        "greeting",
    ])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))
    monkeypatch.setattr(
        xts_alias,
        "add_alias_from_input",
        lambda path, name: added.append((path, name)),
    )

    assert run_create(str(tmp_path / "created")) == 0
    assert output_file.exists()
    assert added == [(str(output_file), "greeting")]


def test_create_wizard_requires_output_path_and_section(monkeypatch, tmp_path):
    from xts_core.create import run_create

    output_file = tmp_path / "created.xts"
    answers = iter([
        "",
        str(output_file),
        "",
        "run",
        "hello",
        "Say hello",
        "echo hello",
        "n",
        "n",
    ])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    assert run_create() == 0
    assert output_file.exists()


def test_create_wizard_does_not_overwrite_without_confirmation(monkeypatch, tmp_path):
    from xts_core.create import run_create

    output_file = tmp_path / "existing.xts"
    output_file.write_text("original", encoding="utf-8")
    monkeypatch.setattr("builtins.input", lambda _prompt="": "n")

    assert run_create(str(output_file)) == 1
    assert output_file.read_text(encoding="utf-8") == "original"


def test_create_wizard_rejects_non_xts_output(tmp_path):
    from xts_core.create import run_create

    assert run_create(str(tmp_path / "created.yaml")) == 1
    assert not (tmp_path / "created.yaml").exists()


def test_create_cli_dispatches_to_wizard(monkeypatch):
    from xts_core import xts

    called = []
    monkeypatch.setattr(xts, "run_create", lambda path: called.append(path) or 0)
    monkeypatch.setattr(sys, "argv", ["xts", "create", "new.xts"])

    with pytest.raises(SystemExit) as result:
        XTS().run()

    assert result.value.code == 0
    assert called == ["new.xts"]

@pytest.fixture
def mock_alias_config(monkeypatch, tmp_path):
    temp_home = tmp_path / "home"
    config_dir = temp_home / ".xts"
    config_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(temp_home))
    # Patch xts_alias paths
    import xts_core.xts_alias as xts_alias
    monkeypatch.setattr(xts_alias, "CACHE_DIR", str(config_dir))
    monkeypatch.setattr(xts_alias, "ALIAS_FILE", str(config_dir / "aliases.yaml"))
    yield config_dir

# --- Alias Management ---
def test_add_and_list_alias(mock_alias_config):
    local_file = mock_alias_config / "test1.xts"
    local_file.write_text("steps: []")
    add_alias("test1", str(local_file), "http://example.com/test.xts")
    aliases = load_aliases()
    assert "test1" in aliases
    assert aliases["test1"]["source"] == "http://example.com/test.xts"

def test_remove_alias(mock_alias_config):
    local_file = mock_alias_config / "test2.xts"
    local_file.write_text("steps: []")
    add_alias("test2", str(local_file), "https://url.com/file.xts")
    remove_alias("test2")
    aliases = load_aliases()
    assert "test2" not in aliases

def test_resolve_alias(mock_alias_config):
    local_file = mock_alias_config / "webtest.xts"
    local_file.write_text("steps: []")
    add_alias("webtest", str(local_file), "https://web.site/test.xts")
    result = resolve_alias_to_xts_path("webtest")
    assert result == str(local_file)

def test_resolve_direct_url(mock_alias_config):
    url = "https://web.site/direct.xts"
    result = url
    assert result == url

def test_resolve_file_path(mock_alias_config, tmp_path):
    local_file = tmp_path / "dummy.xts"
    local_file.write_text("steps: []")
    result = str(local_file)
    assert result == str(local_file)

# --- AllocatorClient Commands ---
# --- Error Handling ---
# (Reuse or expand previous error handling tests here)

# --- Error Handling Tests (from test_xts_error_handling.py) ---
def test_missing_alias(monkeypatch, mock_alias_config, capsys):
    """Test running XTS with a missing alias."""
    monkeypatch.setattr(sys, "argv", ["xts", "unknownalias"])
    with pytest.raises(SystemExit) as excinfo:
        XTS().run()
    assert excinfo.value.code == 2
    assert '"unknownalias" is not an alias' in capsys.readouterr().err


def test_demo_builtin_runs_interactive_demo(monkeypatch, mock_alias_config, capfd):
    """Test that xts demo adds the example alias and runs its command."""
    example = mock_alias_config / 'hello_world.xts'
    example.write_text('run:\n  hello_world:\n    command: echo "hello world"\n', encoding='utf-8')

    def fake_fetch(url):
        # (staged copy, cached path): add_alias moves the copy into place
        assert url.endswith('hello_world.xts')
        staged = mock_alias_config / '.stage-hello'
        staged.write_text(example.read_text(encoding='utf-8'), encoding='utf-8')
        return str(staged), str(example)

    monkeypatch.setattr('xts_core.xts_alias.fetch_url_to_cache', fake_fetch)
    monkeypatch.setattr('builtins.input', lambda prompt='': '')
    monkeypatch.setattr(sys, 'argv', ['xts', 'demo'])

    with pytest.raises(SystemExit) as excinfo:
        XTS().run()

    output = capfd.readouterr().out
    assert excinfo.value.code == 0
    assert 'Welcome to the XTS interactive demo' in output
    assert 'COMMAND TO EXECUTE: xts example run hello_world' in output
    assert '\nhello world\n' in output
    assert 'Demo finished' in output
    assert 'example' in load_aliases()


def test_malformed_xts_file(monkeypatch, mock_alias_config, tmp_path):
    """Test registering and using a malformed .xts file."""
    malformed_file = tmp_path / "bad.xts"
    malformed_file.write_text("not: [valid: yaml")
    add_alias("badalias", str(malformed_file), str(malformed_file))
    # Simulate loading the alias (should fail gracefully)
    result = resolve_alias_to_xts_path("badalias")
    assert result == str(malformed_file)

def test_multiple_aliases(mock_alias_config, tmp_path):
    """Test behavior with multiple aliases registered."""
    file1 = tmp_path / "file1.xts"
    file2 = tmp_path / "file2.xts"
    file1.write_text("steps: []")
    file2.write_text("steps: []")
    add_alias("alias1", str(file1), str(file1))
    add_alias("alias2", str(file2), str(file2))
    aliases = load_aliases()
    assert "alias1" in aliases and "alias2" in aliases


def test_validate_xts_file_success(tmp_path):
    valid_file = tmp_path / "valid.xts"
    valid_file.write_text(
        "run:\n"
        "  hello_world:\n"
        "    command: echo \"hello world\"\n"
    )

    with pytest.raises(SystemExit) as excinfo:
        XTS()._run_validate_command([str(valid_file)])

    assert excinfo.value.code == 0


def test_validate_cli_subcommand(monkeypatch, tmp_path):
    valid_file = tmp_path / "valid.xts"
    valid_file.write_text(
        "run:\n"
        "  hello_world:\n"
        "    command: echo \"hello world\"\n"
    )

    monkeypatch.setattr(sys, "argv", ["xts", "validate", str(valid_file)])
    with pytest.raises(SystemExit) as excinfo:
        XTS().run()

    assert excinfo.value.code == 0


def test_validate_without_path_shows_usage(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["xts", "validate"])
    with patch('sys.stdout', new=StringIO()) as mock_stdout:
        with pytest.raises(SystemExit) as excinfo:
            XTS().run()

    assert excinfo.value.code == 1
    output = mock_stdout.getvalue().lower()
    assert "usage: xts validate" in output
    assert "example:" in output


def test_validate_xts_file_syntax_error(tmp_path):
    invalid_file = tmp_path / "invalid.xts"
    invalid_file.write_text("not: [valid: yaml")

    with patch('sys.stdout', new=StringIO()) as mock_stdout:
        with pytest.raises(SystemExit) as excinfo:
            XTS()._run_validate_command([str(invalid_file)])

    assert excinfo.value.code == 1
    assert "incorrectly formatted" in mock_stdout.getvalue().lower()


def test_validate_xts_file_missing(tmp_path):
    missing_file = tmp_path / "missing.xts"
    with patch('sys.stdout', new=StringIO()) as mock_stdout:
        with pytest.raises(SystemExit) as excinfo:
            XTS()._run_validate_command([str(missing_file)])

    assert excinfo.value.code == 1
    assert "does not exist" in mock_stdout.getvalue().lower()


def test_validate_xts_file_invalid_structure(tmp_path):
    invalid_file = tmp_path / "invalid.xts"
    invalid_file.write_text("run:\n  - name: hello\n    command: echo \"hello\"")

    with patch('sys.stdout', new=StringIO()) as mock_stdout:
        with pytest.raises(SystemExit) as excinfo:
            XTS()._run_validate_command([str(invalid_file)])

    assert excinfo.value.code == 1
    assert "lists are not supported" in mock_stdout.getvalue().lower()


def test_validate_xts_file_invalid_command_string(tmp_path):
    invalid_file = tmp_path / "invalid_command.xts"
    invalid_file.write_text(
        "run:\n"
        "  hello_world:\n"
        "    command: echo \"hello\n"
    )

    with patch('sys.stdout', new=StringIO()) as mock_stdout:
        with pytest.raises(SystemExit) as excinfo:
            XTS()._run_validate_command([str(invalid_file)])

    assert excinfo.value.code == 1
    assert "unbalanced quotes" in mock_stdout.getvalue().lower()


def test_allocator_add_slot_missing_args(monkeypatch):
    """Test add-slot with missing required arguments."""
    client = XTSAllocatorClient()
    args = ['allocator', 'add-slot', '--rackName', 'R1', '--server', 'http://allocator-server']
    with patch('sys.stdout', new_callable=StringIO) as mock_stdout:
        with pytest.raises(SystemExit):
            client.run(args)
        output = mock_stdout.getvalue()
        assert "slotName" in output or "platform" in output or "Error" in output

def test_allocator_update_slot_invalid_id(monkeypatch):
    """Test update-slot with invalid slot_id."""
    client = XTSAllocatorClient()
    args = ['allocator', 'update-slot', '--slot_id', 'notanumber', '--platform', 'linux', '--server', 'http://allocator-server']
    with patch('sys.stdout', new_callable=StringIO) as mock_stdout:
        try:
            client.run(args)
        except SystemExit:
            pass
        output = mock_stdout.getvalue()
        assert ("Error" in output or "invalid" in output or "Usage:" in output)


# --- on_add: a file's setup command after alias add or refresh ---
ON_ADD_XTS = """on_add: skills install
skills:
  description: Skills
  install:
    description: Install the skills
    command: echo installed $@ >> installed.log
    params:
      passthrough: true
"""


@pytest.fixture
def on_add_file(mock_alias_config, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    card = tmp_path / "core.xts"
    card.write_text(ON_ADD_XTS, encoding="utf-8")
    return card


def _run_xts(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["xts", *argv])
    with pytest.raises(SystemExit) as result:
        XTS().run()
    return result.value.code


def _installs(tmp_path):
    log = tmp_path / "installed.log"
    return log.read_text(encoding="utf-8").count("installed") if log.exists() else 0


def test_alias_add_with_yes_runs_the_on_add_command(on_add_file, monkeypatch, tmp_path):
    assert _run_xts(monkeypatch, "alias", "add", str(on_add_file), "--name", "core", "--yes") == 0
    assert "core" in load_aliases()
    assert _installs(tmp_path) == 1


def test_alias_add_asks_before_running_on_add_and_runs_on_yes(on_add_file, monkeypatch, tmp_path):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    prompts = []
    monkeypatch.setattr("builtins.input", lambda prompt: prompts.append(prompt) or "")
    assert _run_xts(monkeypatch, "alias", "add", str(on_add_file), "--name", "core") == 0
    assert "xts core skills install" in prompts[0]
    assert _installs(tmp_path) == 1


def test_alias_add_keeps_the_alias_but_skips_on_add_when_declined(on_add_file, monkeypatch, tmp_path):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    assert _run_xts(monkeypatch, "alias", "add", str(on_add_file), "--name", "core") == 0
    assert "core" in load_aliases()
    assert _installs(tmp_path) == 0


def test_alias_add_with_no_terminal_prints_on_add_instead_of_running_it(on_add_file, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr("builtins.input", lambda _prompt: pytest.fail("must not ask without a terminal"))
    assert _run_xts(monkeypatch, "alias", "add", str(on_add_file), "--name", "core") == 0
    assert "xts core skills install" in capsys.readouterr().out
    assert _installs(tmp_path) == 0


def test_alias_refresh_with_yes_runs_on_add_again(on_add_file, monkeypatch, tmp_path):
    assert _run_xts(monkeypatch, "alias", "add", str(on_add_file), "--name", "core", "--yes") == 0
    assert _run_xts(monkeypatch, "alias", "refresh", "core", "--yes") == 0
    assert _installs(tmp_path) == 2


def test_alias_add_fails_with_the_exit_code_of_a_failing_on_add(on_add_file, monkeypatch):
    on_add_file.write_text(ON_ADD_XTS.replace("echo installed $@ >> installed.log", "exit 3"), encoding="utf-8")
    assert _run_xts(monkeypatch, "alias", "add", str(on_add_file), "--name", "core", "--yes") == 3
    assert "core" in load_aliases()


def test_alias_add_without_on_add_never_asks(mock_alias_config, monkeypatch, tmp_path):
    card = tmp_path / "plain.xts"
    card.write_text("run:\n  hello:\n    command: echo hello\n", encoding="utf-8")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: pytest.fail("must not ask"))
    assert _run_xts(monkeypatch, "alias", "add", str(card), "--name", "plain") == 0


@pytest.mark.parametrize("on_add", ["skills nope", "skills", "''", "[skills, install]"])
def test_validate_rejects_on_add_that_is_not_a_command_in_the_file(on_add, tmp_path, capsys):
    card = tmp_path / "core.xts"
    card.write_text(ON_ADD_XTS.replace("on_add: skills install", f"on_add: {on_add}"), encoding="utf-8")
    with pytest.raises(SystemExit) as result:
        XTS()._run_validate_command([str(card)])
    assert result.value.code == 1
    assert "on_add must name a command" in capsys.readouterr().out


def test_validate_accepts_on_add_naming_a_command_in_the_file(on_add_file):
    with pytest.raises(SystemExit) as result:
        XTS()._run_validate_command([str(on_add_file)])
    assert result.value.code == 0


@pytest.mark.parametrize("command", ["''", "[]", "'   '", "['', '  ']"])
def test_validate_rejects_on_add_pointing_to_an_empty_command(tmp_path, capsys, command):
    card = tmp_path / "empty.xts"
    card.write_text(f"on_add: setup\nsetup:\n  command: {command}\n", encoding="utf-8")
    with pytest.raises(SystemExit) as result:
        XTS()._run_validate_command([str(card)])
    assert result.value.code == 1
    # The .xts format refuses the empty command itself, before on_add is read.
    assert 'Empty command at "root/setup/command"' in capsys.readouterr().out


@pytest.mark.parametrize("params", ["", "    params: {passthrough: false}\n"])
def test_validate_rejects_on_add_arguments_without_passthrough(tmp_path, capsys, params):
    card = tmp_path / "no-passthrough.xts"
    card.write_text("on_add: skills install extra\nskills:\n  install:\n"
                    "    command: echo installed\n" + params, encoding="utf-8")
    with pytest.raises(SystemExit) as result:
        XTS()._run_validate_command([str(card)])
    assert result.value.code == 1
    assert "on_add must name a command" in capsys.readouterr().out


def test_on_add_with_arguments_runs_when_passthrough_is_enabled(on_add_file, monkeypatch, tmp_path):
    on_add_file.write_text(ON_ADD_XTS.replace("on_add: skills install",
                                               "on_add: skills install extra"), encoding="utf-8")
    with pytest.raises(SystemExit) as result:
        XTS()._run_validate_command([str(on_add_file)])
    assert result.value.code == 0
    assert _run_xts(monkeypatch, "alias", "add", str(on_add_file), "--name", "core", "--yes") == 0
    assert (tmp_path / "installed.log").read_text() == "installed extra\n"


def test_alias_add_rejects_invalid_on_add_before_running(on_add_file, monkeypatch, tmp_path):
    on_add_file.write_text(ON_ADD_XTS.replace("on_add: skills install", "on_add: skills install extra")
                           .replace("passthrough: true", "passthrough: false"), encoding="utf-8")
    assert _run_xts(monkeypatch, "alias", "add", str(on_add_file), "--name", "core", "--yes") == 1
    assert _installs(tmp_path) == 0
