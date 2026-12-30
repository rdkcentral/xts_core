#!/usr/bin/env python3
#** *****************************************************************************
# *
# * If not stated otherwise in this file or this component's LICENSE file the
# * following copyright and licenses apply:
# *
# * Copyright 2024 RDK Management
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

"""XTS command-line tool for executing commands from YAML configuration files.

This script provides a command-line interface (CLI) for running commands
defined within an XTS configuration file (`.xts` extension). It allows for:

* Parsing arguments from the command line.
* Processing the XTS configuration file, ensuring it's a valid YAML file.
* Executing the defined commands based on the configuration.

The script utilizes the `yaml_runner` module to handle configuration
parsing and command execution.
"""
import argparse
import contextlib
import os
import json
import re
import shlex
import signal
import sys

from dataclasses import dataclass

import yaml
try:
    from yaml import CSafeLoader as SafeLoader
except ImportError:
    from yaml import SafeLoader

import yaml.scanner
from rich.markup import escape
from yaml_runner import YamlRunner
import argparse_completion

try:
    from .plugins import XTSAllocatorClient
except ImportError:
    from xts_core.plugins import XTSAllocatorClient

try:
    from .utils import error, info, warning
except ImportError:
    from xts_core.utils import error, info, warning

try:
    from . import xts_alias, xts_menu, xts_platform
    from .demo import run_demo
    from .create import run_create
except ImportError:
    from xts_core import xts_alias, xts_menu, xts_platform
    from xts_core.demo import run_demo
    from xts_core.create import run_create

try:
    from .xts_arg_parser import XTSArgumentParser
except ImportError:
    from xts_core.xts_arg_parser import XTSArgumentParser

try:
    from . import xts_format
    from .xts_credentials import (CredentialError, inject_credentials, mask,
                                  masked_output, resolve_credentials)
    from .xts_migrate import run_migrate
except ImportError:
    from xts_core import xts_format
    from xts_core.xts_credentials import (CredentialError, inject_credentials, mask,
                                          masked_output, resolve_credentials)
    from xts_core.xts_migrate import run_migrate


#: Options that go before the alias name and take a value.
GLOBAL_VALUE_OPTIONS = ('--timeout', '--hang-after')
#: Options that go before the alias name and take none.
GLOBAL_FLAGS = ('--yes', '--json', '--dry-run')


@dataclass
class RunOptions:
    """How xts runs an alias command: the options given before the alias."""
    json: bool = False
    dry_run: bool = False
    timeout: float | None = None
    hang_after: float | None = None


def _seconds(text: str) -> float:
    """An argparse type: a number of seconds above 0."""
    try:
        value = float(text)
    except ValueError:
        value = 0
    if not value > 0 or value == float('inf'):
        raise argparse.ArgumentTypeError(f'expected a number of seconds above 0, got "{text}"')
    return value


def _alias_word(argv: list[str]) -> list[str]:
    """The arguments from the alias name on: global options before it are skipped.

    ``--yes`` is dropped wherever it is, as xts takes it itself.
    """
    words = [arg for arg in argv if arg != '--yes']
    index = 0
    while index < len(words):
        word = words[index]
        if word in GLOBAL_FLAGS or word.split('=', 1)[0] in GLOBAL_VALUE_OPTIONS and '=' in word:
            index += 1
        elif word in GLOBAL_VALUE_OPTIONS:
            index += 2
        else:
            break
    return words[index:]


def _mask_strings(value, secrets):
    """Mask every string in a JSON-ready value, before it is encoded."""
    if isinstance(value, str):
        return mask(value, secrets)
    if isinstance(value, list):
        return [_mask_strings(item, secrets) for item in value]
    if isinstance(value, dict):
        return {key: _mask_strings(item, secrets) for key, item in value.items()}
    return value


class XTS():
    """
    XTS class for managing XTS configuration and running commands.

    Attributes:
        _xts_config (dict, optional): Parsed XTS configuration data. Defaults to None.
        _command_sections (dict): Dictionary of command sections extracted from configuration.
        _plugins (list): List of plugin classes providing additional commands.
    """

    def __init__(self):
        """
        Initializes an XTS object.
        """
        self._xts_config = None
        self._command_sections = {}
        self._runner_sections = {}
        self._document = None
        self._plugins = [XTSAllocatorClient]
        self._options = RunOptions()
        self._config_path = None
        self._command_path = ()

    @property
    def xts_config(self):
        """
        Returns a copy of the currently loaded XTS configuration.

        Returns:
            dict or None: Copy of the XTS configuration dictionary if loaded, else None.
        """
        if isinstance(self._xts_config,dict):
            return self._xts_config.copy()
        else:
            return self._xts_config

    @xts_config.setter
    def xts_config(self, config:str):
        """
        Sets the XTS configuration based on the provided file path.

        Validates the existence and extension of the provided configuration
        file. If valid, attempts to load the YAML data using the `yaml.load`
        function with `SafeLoader` for security, then loads it into the
        internal model (`xts_format`).

        A file that declares a newer schema, or a `requires.xts` this xts
        does not meet, is refused. A legacy file (no `schema:`) that breaks
        the format still runs as it did before, with a warning; the
        protections it declares correctly still apply.

        Args:
            config (str): Path to the XTS configuration file.

        Raises:
            SystemExit: If file does not exist, cannot be read, YAML parsing
                fails, or the file needs a newer xts.
        """
        if os.path.exists(config) and re.search(r'.xts$',config):
            try:
                with xts_alias._open_regular(config) as config_stream:
                    self._xts_config = yaml.load(config_stream,SafeLoader)
            except OSError:  # unreadable, or not a regular file (a named pipe)
                error(f'Could not read xts config: {config}')
            except (yaml.YAMLError, UnicodeDecodeError, ValueError):
                error(f'The xts file is incorrectly formatted: {config}')
            self._config_path = config
            self._load_document(config)
        else:
            error('xts config specified does not exist')    

    def _load_document(self, config: str):
        """Load the parsed config into the internal model and runner view."""
        self._document = None
        try:
            xts_format.check_compatible(self._xts_config, source=config)
        except xts_format.XtsFormatError as exc:
            error(escape(str(exc)))
        try:
            self._document = xts_format.load_document(self._xts_config, source=config,
                                                      check_requires=False, check_shell=False)
        except xts_format.XtsFormatError as exc:
            _, declared = xts_format.declared_major(self._xts_config)
            if declared or isinstance(exc, xts_format.FatalFormatError):
                error(escape(f'{exc}\nCheck the file with: xts validate {config}'))
            warning(escape(f'{config}: {exc}. Running it as before; '
                           f'check it with: xts validate {config}'), stderr=True)
            try:
                self._document = xts_format.load_legacy(self._xts_config, source=config)
            except xts_format.FatalFormatError as legacy_exc:
                error(escape(f'{legacy_exc}\nCheck the file with: xts validate {config}'))
        self._set_sections(self._document, text_commands=True)


    def _set_sections(self, document, text_commands: bool = False):
        """Set what yaml_runner runs, and the commands the menus show.

        yaml_runner gets the file's ``functions`` snippets too; the menus,
        help and the tree show only commands, so they leave them out.
        """
        self._runner_sections = document.runner_config(text_commands=text_commands)
        self._command_sections = {name: section
                                  for name, section in self._runner_sections.items()
                                  if name != xts_format.FUNCTIONS_KEY}

    def _get_yaml_command_choices(self) -> list[tuple]:
        """
        Return only YAML-defined commands from the loaded xts config.
        (No plugin commands here.)
        """
        choices_with_desc = []
        if self._xts_config:
            for command, details in self._command_sections.items():
                description = details.get('description', '')
                choices_with_desc.append((command, description))
        return choices_with_desc

    def _get_command_sections(self) -> dict:
        """Extract command sections from loaded XTS configuration."""
        command_sections = {}
        self._ignored_sections = []

        def _is_command_section(subdict: dict) -> bool:
            for key, value in subdict.items():
                if key == 'command':
                    return True
                elif isinstance(value, dict) and _is_command_section(value):
                    return True
            return False

        if not isinstance(self._xts_config, dict):
            return command_sections

        for key, value in self._xts_config.items():
            if isinstance(value, dict):
                if _is_command_section(value):
                    command_sections[key] = value
                else:
                    self._ignored_sections.append(key)

        return command_sections
    

    def _setup_first_parser(self):
        """
        Parse CLI arguments and set up argparse for all commands.
        The first argument must be either:
        - a built-in option ("alias", "validate", "migrate", "create", or "demo")
        - an alias name (resolved via ~/.xts/aliases.json to an .xts file path)

        Returns:
            list[str]: Remaining args starting with the command name, e.g. ["run", ...].
        """
        first_arg_parser = XTSArgumentParser(prog='xts', add_help=False)
        first_arg_parser.add_argument(
            '--yes',
            action='store_true',
            help='Run commands marked destructive without asking.')
        first_arg_parser.add_argument(
            '--json',
            action='store_true',
            help='Print the result as JSON on stdout; the command\'s own output goes to stderr.')
        first_arg_parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Print the shell commands that would run, and run nothing.')
        first_arg_parser.add_argument(
            '--timeout',
            type=_seconds,
            metavar='SECONDS',
            help='Stop each shell line that runs longer than this (exit code 124).')
        first_arg_parser.add_argument(
            '--hang-after',
            type=_seconds,
            metavar='SECONDS',
            help='Stop each shell line that prints nothing for this long (exit code 124).')
        first_arg_subparsers = first_arg_parser.add_subparsers(dest='alias_name',
                                                               metavar='')
        known_aliases = []
        for name in sorted(xts_alias.load_aliases()):
            if name not in xts_alias.BUILTIN_NAMES:
                known_aliases.append(name)
            elif not os.getenv('_XTS_COMPLETE'):
                warning(f'Alias "{name}" has the name of an xts built-in and is ignored. '
                        f'Remove it with: xts alias remove {name}', stderr=True)
        if len(known_aliases) >= 1:
            first_arg_subparsers.add_parser('alias_name',
                                            aliases=known_aliases,
                                            help='Alias to run commands from.',
                                            add_help=False)

        alias_parser = first_arg_subparsers.add_parser('alias',
                                                        help='Manage aliases (add, list, remove)')
        xts_alias.setup_alias_parser(alias_parser)

        validate_parser = first_arg_subparsers.add_parser(
            'validate',
            help='Validate an .xts file and report syntax issues',
            add_help=False,
        )
        validate_parser.add_argument('path', nargs='?', help='Path to the .xts file to validate')

        first_arg_subparsers.add_parser(
            'migrate',
            help='Rewrite an .xts file to the newest schema, showing a diff first',
            add_help=False,
        )
        first_arg_subparsers.add_parser(
            'demo',
            help='Run the interactive XTS demo',
            add_help=False,
        )
        create_parser = first_arg_subparsers.add_parser(
            'create',
            help='Interactively create an .xts file',
            add_help=False,
        )
        create_parser.add_argument(
            'path',
            nargs='?',
            help='Output path for the new .xts file',
        )
        return first_arg_parser

    def _run_validate_command(self, argv: list[str]):
        """
        Validate an .xts file path provided in argv. Exits with code 0 on success
        and 1 on any error. Prints brief messages to stdout.
        """
        validate_help_parser = XTSArgumentParser(
            prog='xts validate',
            description='Validate an .xts file and report syntax issues',
        )
        validate_help_parser.add_argument(
            'path',
            nargs='?',
            help='Path to the .xts file to validate',
        )

        args = validate_help_parser.parse_args(argv)
        if not args.path:
            validate_help_parser.print_help()
            print('Example: xts validate examples/example.xts')
            raise SystemExit(1)

        path = args.path
        if not os.path.exists(path):
            print('xts config specified does not exist')
            raise SystemExit(1)
        try:
            with open(path, 'r', encoding='utf-8') as stream:
                data = yaml.load(stream, SafeLoader)
        except (yaml.scanner.ScannerError, yaml.parser.ParserError, yaml.YAMLError):
            print('The xts file is incorrectly formatted: {}'.format(path))
            raise SystemExit(1)

        try:
            document = xts_format.load_document(data, source=path, check_requires=False)
        except xts_format.XtsFormatError as exc:
            print(str(exc))
            raise SystemExit(1) from exc

        sources = data.get('sources') if isinstance(data, dict) else None
        if sources is not None and not (
                isinstance(sources, list)
                and all(isinstance(url, str) and xts_alias._is_source_url(url) for url in sources)):
            print('Invalid sources at "root/sources": expected a list of URLs')
            raise SystemExit(1)

        schema_errors = xts_format.json_schema_errors(data, document.schema_major)
        if schema_errors:
            for message in schema_errors:
                print(message)
            raise SystemExit(1)

        self._xts_config = data
        self._document = document
        self._set_sections(document)
        try:
            self._find_on_add()
        except ValueError as exc:
            print(str(exc))
            raise SystemExit(1) from exc
        self._get_command_sections()
        for ignored in self._ignored_sections:
            if ignored in xts_format.ROOT_KEYS or ignored in xts_format.GROUP_KEYS:
                continue
            print(f'Warning: section "{ignored}" will be ignored because it contains no command key')
        for message in document.warnings + xts_format.newer_key_warnings(document):
            print(f'Warning: {message}')
        try:
            xts_format.check_compatible(data, source=path)
        except xts_format.XtsFormatError as exc:
            print(f'Warning: {exc}')
        if not document.commands:
            print(f'No command sections found in xts file: {path}')
            raise SystemExit(1)
        print(f'Validation passed for: {path}')
        if document.is_legacy:
            print(f'Schema: {document.schema} (legacy: no schema declared; '
                  f'add it with: xts migrate {path})')
        else:
            print(f'Schema: {document.schema}')
        raise SystemExit(0)
    
    def _show_menu_if_not_a_command(self, alias:str, arguments:list[str]):
        """Show a menu when the arguments name a group rather than a command.

        Raises:
            SystemExit: 0 for --help or --tree, 2 when no command or an unknown
                one is given.
        """
        path = [alias]
        node = {**self._command_sections,
                'description': (self._xts_config or {}).get('description')}
        for word in arguments:
            if xts_format.is_help_option(word):
                xts_menu.print_group_menu(path, node)
                raise SystemExit(0)
            if word == '--tree':
                xts_menu.print_tree(path, node)
                raise SystemExit(0)
            if word.startswith('-'):
                return
            below = xts_menu.choices(node)
            if word not in below:
                xts_menu.print_unknown(path, word, list(below))
                raise SystemExit(2)
            path.append(word)
            node = below[word]
            if not xts_menu.is_group(node):
                return
        xts_menu.print_group_menu(path, node)
        raise SystemExit(2)

    def _find_on_add(self) -> list[str] | None:
        """
        Return the loaded file's on_add command as arguments, or None if it has none.

        Raises:
            ValueError: If on_add does not name a command in the file.
        """
        if not isinstance(self._xts_config, dict) or 'on_add' not in self._xts_config:
            return None
        on_add = self._xts_config['on_add']
        not_a_command = ValueError(
            f'on_add must name a command in this file, such as "skills install"; got: {on_add!r}')
        if not isinstance(on_add, str):
            raise not_a_command
        try:
            words = shlex.split(on_add)
        except ValueError as exc:
            raise not_a_command from exc
        node = self._command_sections
        for index, word in enumerate(words):
            if not isinstance(node.get(word), dict):
                raise not_a_command
            node = node[word]
            if 'command' in node:
                command = node['command']
                commands = [command] if isinstance(command, str) else command
                if (not isinstance(commands, list)
                        or not all(isinstance(item, str) for item in commands)
                        or not any(item.strip() for item in commands)):
                    raise not_a_command
                params = node.get('params')
                if index + 1 < len(words) and not (isinstance(params, dict) and params.get('passthrough')):
                    raise not_a_command
                return words
        raise not_a_command

    def _run_alias_command(self, alias: str, arguments: list[str],
                           assume_yes: bool = False) -> int:
        """Run a command from the loaded file and return its highest exit code.

        The file's safety and credential checks are applied first, and the
        credential values are masked in everything the command prints. With
        --dry-run the commands are printed instead, and with --json the
        result is printed as JSON.
        """
        options = self._options
        secrets = {}
        self._command_path = ()
        # With --json, stdout carries only the JSON: everything else, a prompt
        # included, goes to stderr. The switch comes before the masking, so
        # stdout and stderr each keep a masker of their own.
        quiet = contextlib.redirect_stdout(sys.stderr) if options.json else contextlib.nullcontext()
        with quiet:
            if not os.getenv('_YAML_RUNNER_COMPLETE'):
                arguments, secrets = self._prepare_command(alias, arguments, assume_yes,
                                                           dry_run=options.dry_run)
            masked = [value for value in secrets.values() if value]
            with masked_output(masked):
                try:
                    yaml_runner = YamlRunner(
                        self._runner_sections,
                        program=f'xts {alias}',
                        hierarchical=True,
                        fail_fast=True,
                        parser_class=XTSArgumentParser,
                        env_dir=self._env_dir(),
                    )
                    if options.dry_run:
                        commands = yaml_runner.plan(arguments)
                    else:
                        results = yaml_runner.execute(arguments, timeout=options.timeout,
                                                      hang_after=options.hang_after,
                                                      secrets=secrets)
                except Exception as e:
                    error(escape(mask(
                        'An unrecognised command caused an error\n\n'
                        f'Command Args: [{" ".join(arguments)}]\n\n'
                        f'{str(e)}', masked)))
        if options.dry_run:
            self._print_dry_run(alias, arguments, commands, masked)
            return 0
        exit_code = max((result.exit_code for result in results), default=0)
        if options.json:
            self._print_json(alias, arguments, results, exit_code, masked)
        return exit_code

    @staticmethod
    def _set_file_dir(alias: str):
        """Set XTS_FILE_DIR to the folder of the alias's own .xts file.

        Commands, and relative env_file paths, use files beside the .xts
        file, not beside the cached copy xts runs.
        """
        source_dir = xts_alias.resolve_alias_source_dir(alias)
        if source_dir:
            os.environ['XTS_FILE_DIR'] = source_dir
        else:
            os.environ.pop('XTS_FILE_DIR', None)

    def _env_dir(self) -> str | None:
        """Where relative env_file paths are read from: beside the .xts file.

        That is the folder the alias was added from (XTS_FILE_DIR), else the
        folder of the file xts loaded.
        """
        if os.environ.get('XTS_FILE_DIR'):
            return os.environ['XTS_FILE_DIR']
        if self._config_path:
            return os.path.dirname(os.path.abspath(self._config_path))
        return None

    def _print_dry_run(self, alias: str, arguments: list[str], commands: list[str], masked: list):
        """Print the commands a dry run found, as text or as JSON."""
        if self._options.json:
            print(json.dumps(_mask_strings({
                'alias': alias,
                'command': list(self._command_path),
                'arguments': arguments,
                'dry_run': True,
                'commands': commands,
            }, masked), indent=2))
            return
        for command in commands:
            print(mask(command, masked))

    def _print_json(self, alias: str, arguments: list[str], results: list, exit_code: int,
                    masked: list):
        """Print the result of a run as JSON."""
        print(json.dumps(_mask_strings({
            'alias': alias,
            'command': list(self._command_path),
            'arguments': arguments,
            'exit_code': exit_code,
            'duration_s': sum(result.duration_s for result in results),
            'timed_out': any(result.timed_out for result in results),
            'results': [result.to_dict() for result in results],
        }, masked), indent=2))

    def _run_on_add(self, alias: str, cached_path: str, yes: bool) -> int:
        """
        Run the on_add command of a file just added or refreshed as an alias.

        Asks first unless yes is set. With no terminal to ask on, prints the
        command instead of running it.

        Returns:
            int: The command's exit code, 0 if it was not run, 1 if on_add is invalid.
        """
        self.xts_config = cached_path
        self._set_file_dir(alias)
        try:
            words = self._find_on_add()
        except ValueError as exc:
            warning(f'{alias}: {exc}')
            return 1
        if words is None:
            return 0
        command = shlex.join(['xts', alias, *words])
        if not yes:
            if not sys.stdin.isatty():
                info(f'{alias} has a setup command. Run it with: {command}')
                return 0
            try:
                answer = input(f'{alias} asks to run: {command}\nRun it? [Y/n] ').strip().lower()
            except EOFError:
                answer = 'n'
            if answer not in ('', 'y', 'yes'):
                info(f'Not run. Run it later with: {command}')
                return 0
        return self._run_alias_command(alias, words, assume_yes=yes)

    def _confirm_destructive(self, alias: str, path: tuple, assume_yes: bool):
        """Ask before a destructive command runs, unless --yes was given."""
        if assume_yes:
            return
        name = f'xts {alias} {" ".join(path)}'
        if not sys.stdin.isatty():
            error(escape(f'"{name}" is marked destructive. Run it again with --yes to confirm.'))
        answer = input(f'"{name}" is marked destructive. Run it? [y/N] ').strip().lower()
        if answer not in ('y', 'yes'):
            error('Cancelled: destructive command not run.')

    @staticmethod
    def _take_yes(document, path: tuple, arguments: list[str],
                  destructive: bool) -> tuple[list[str], bool]:
        """Take xts's own --yes out of the arguments before yaml_runner sees them.

        A destructive command loses every --yes. Any other command loses a
        --yes before or straight after its name, and, unless it passes its
        arguments through, one among them: a passthrough command's
        arguments belong to the command it runs (apt install --yes).

        Returns:
            tuple: (arguments without xts's --yes, whether one was taken)
        """
        command = document.commands.get(path)
        passthrough = bool(command and command.params.get('passthrough'))
        kept, taken, names = [], False, 0
        for index, arg in enumerate(arguments):
            if not destructive and passthrough and names >= len(path) and arg != '--yes':
                kept.extend(arguments[index:])  # the rest is the command's own
                break
            if arg == '--yes':
                taken = True
                continue
            kept.append(arg)
            names += 1
        return kept, taken

    @staticmethod
    def _credentials_to_mask(credentials: dict) -> dict:
        """The declared credentials that can be read now, for masking only.

        A dry run needs none of them and puts none in the environment, but
        its output can still show one, passed as an argument. Those from the
        environment or a file are read; a keyring one is not, as that could
        ask to unlock the keyring. Each is read on its own, so one that
        cannot be read leaves the others masked.
        """
        values = {}
        for name, spec in credentials.items():
            spec = {**(spec or {}), 'required': False}
            if spec.get('from', 'env') == 'keyring':
                continue
            try:
                values.update(resolve_credentials({name: spec}))
            except CredentialError:
                continue
        return values

    def _prepare_command(self, alias: str, arguments: list[str],
                         assume_yes: bool, dry_run: bool = False) -> tuple[list[str], dict]:
        """Apply the checks xts enforces before a command runs.

        Destructive commands need confirmation (or --yes), and the declared
        credentials must be present; they are put in the environment. Help
        and a dry run, which run nothing, need neither. When the command
        cannot be worked out, nothing runs.

        Returns:
            tuple: (arguments for yaml_runner, credential values by name,
                None for a declared one that did not resolve)
        """
        document = self._document
        if document is None:
            error('The xts file is not loaded, so its safety checks cannot be made. Command not run.')
        try:
            path, wants_help = document.find_command(arguments)
        except xts_format.XtsFormatError as exc:
            error(escape(str(exc)))
        if wants_help:
            # Only the path and --help go on, so nothing can run unchecked.
            return [*path, '--help'], {}
        if path not in document.commands:
            return arguments, {}
        self._command_path = path
        refusal = document.refusal(path)
        if refusal:
            error(escape(f'{refusal}\nIts credentials cannot be checked or masked, '
                         'so the command was not run.'))
        destructive = document.effective_safety(path) == 'destructive'
        arguments, yes = self._take_yes(document, path, arguments, destructive)
        if dry_run:
            return arguments, self._credentials_to_mask(document.effective_credentials(path))
        if destructive:
            self._confirm_destructive(alias, path, assume_yes or yes)
        credentials = document.effective_credentials(path)
        try:
            values = resolve_credentials(credentials)
        except CredentialError as exc:
            error(escape(str(exc)))
        inject_credentials(values, declared=credentials)
        # A declared credential with no value goes to yaml_runner as None,
        # which keeps it out of the command even if env or env_file sets it.
        return arguments, {**{name: None for name in credentials}, **values}

    def _run_yaml_runner(self, alias:str, arguments:list[str], assume_yes:bool=False,
                         config_path=None):
        # one read of the registry, so the path and the warning see the same entry
        if config_path is None:
            with xts_alias.alias_lock():
                aliases = xts_alias.load_aliases()
                resolved_xts_path = xts_alias.resolve_alias_to_xts_path(alias, aliases)
                self.xts_config = resolved_xts_path
        else:
            aliases = {}
            self.xts_config = config_path
        self._set_file_dir(alias)
        # with stderr closed, print(file=None) would write to stdout
        if (not os.getenv('_XTS_COMPLETE') and sys.stderr is not None and alias in aliases
                and xts_alias.alias_state(aliases[alias]) == 'changed'):
            xts_alias.utils.stderr_notice(f'warning: the file for "{alias}" has changed. '
                                          f'To use the new version: xts alias refresh {alias}')
        if self._command_sections and not os.getenv('_XTS_COMPLETE'):
            self._show_menu_if_not_a_command(alias, arguments)
        raise SystemExit(self._run_alias_command(alias, arguments, assume_yes))
    
    def _run_completion(self, arg_parser:XTSArgumentParser):
        os.environ['_ARGPARSE_COMPLETE'] = os.getenv('_XTS_COMPLETE')
        completion = argparse_completion.get_completion(arg_parser)
        if 'alias_name' in completion:
            completion.remove('alias_name')
        # the options that go before the alias are skipped to find it
        words = _alias_word((os.getenv('COMP_WORDS') or '').split()[1:])
        if not completion and words and words[0] in xts_alias.load_aliases():
            os.environ['_YAML_RUNNER_COMPLETE'] = os.getenv('_XTS_COMPLETE')
            alias, comp_words = words[0], words[1:]
            os.environ['COMP_WORDS'] = " ".join(comp_words)
            self._run_yaml_runner(alias, comp_words)
        else:
            print('\n'.join(completion))
        
    def run(self):
        """Run the XTS app.

        Raises:
            SystemExit: Raised when unrecogised arguments are given.
        """
        parser = self._setup_first_parser()
        if os.getenv('_XTS_COMPLETE'):
            self._run_completion(parser)
            raise SystemExit(0)
        # --yes, --json, --dry-run, --timeout and --hang-after may come
        # before the alias: xts --json <alias> <command>
        words = _alias_word(sys.argv[1:])
        if not words or xts_format.is_help_option(words[0]):
            xts_menu.print_main_menu()
            raise SystemExit(0)
        known = [*sorted(xts_alias.load_aliases()), *xts_menu.BUILT_INS]
        if words[0] not in known:
            xts_menu.print_unknown([], words[0], known)
            raise SystemExit(2)
        args, remaining_args = parser.parse_known_args()
        args = vars(args)
        alias_name = args.get('alias_name')
        # `alias list` reports on the aliases itself, so it never waits on the daily scan
        if not (alias_name == 'alias' and sys.argv[2:3] == ['list']):
            xts_alias.update_notice()
        match alias_name:
            case 'alias':
                alias_name_subparser = list(filter(lambda x: x.dest == 'alias_name',parser._actions))[0]
                alias_subparser = alias_name_subparser.choices.get('alias')
                raise SystemExit(xts_alias.run_alias_builtin(alias_subparser, self._run_on_add))
            case 'validate':
                self._run_validate_command(remaining_args if remaining_args else [args.get('path', '')])
            case 'migrate':
                raise SystemExit(run_migrate(remaining_args))
            case 'demo':
                run_demo(self)
                raise SystemExit(0)
            case 'create':
                raise SystemExit(run_create(args.get('path')))
            case _:
                self._options = RunOptions(json=bool(args.get('json')),
                                           dry_run=bool(args.get('dry_run')),
                                           timeout=args.get('timeout'),
                                           hang_after=args.get('hang_after'))
                self._run_yaml_runner(alias_name, remaining_args,
                                      assume_yes=bool(args.get('yes')))



def main():
    xts_platform.use_utf8_output()
    if len(sys.argv) == 4 and sys.argv[1] == '--_xts-check-snapshot':
        # A shell starts a background job with interrupts ignored, and that is
        # inherited: take them again, since an interrupt is what stops a check.
        signal.signal(signal.SIGINT, signal.default_int_handler)
        XTS()._run_yaml_runner(sys.argv[2], ['check'], config_path=sys.argv[3])
        return
    if len(sys.argv) == 3 and sys.argv[1] == '--_xts-url-state':
        # the daily check: never follow a redirect to a host the user didn't choose
        print(xts_alias.alias_state(json.load(sys.stdin), check_url=True,
                                    timeout=float(sys.argv[2]), follow_redirects=False))
        return
    XTS().run()

if __name__ == "__main__":
    main()
    