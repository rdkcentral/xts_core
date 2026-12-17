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
import os
import re
import shlex
import sys

import yaml
try:
    from yaml import CSafeLoader as SafeLoader
except ImportError:
    from yaml import SafeLoader

import yaml.scanner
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
    from . import xts_alias, xts_menu
    from .demo import run_demo
    from .create import run_create
except ImportError:
    from xts_core import xts_alias, xts_menu
    from xts_core.demo import run_demo
    from xts_core.create import run_create

try:
    from .xts_arg_parser import XTSArgumentParser
except ImportError:
    from xts_core.xts_arg_parser import XTSArgumentParser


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
        self._plugins = [XTSAllocatorClient]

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
        function with `SafeLoader` for security. 

        Args:
            config (str): Path to the XTS configuration file.

        Raises:
            SystemExit: If file does not exist, cannot be read, or YAML parsing fails.
        """
        if os.path.exists(config) and re.search(r'.xts$',config):
            try:
                with open(config, 'r', encoding='utf-8') as config_stream:
                    self._xts_config = yaml.load(config_stream,SafeLoader)
                    self._command_sections = self._get_command_sections()
            except PermissionError:
                error(f'Could not read xts config: {config}')
            except (yaml.YAMLError, UnicodeDecodeError, ValueError):
                error(f'The xts file is incorrectly formatted: {config}')
        else:
            error('xts config specified does not exist')    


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
        - a built-in option ("alias", "validate", "create", or "demo")
        - an alias name (resolved via ~/.xts/aliases.json to an .xts file path)

        Returns:
            list[str]: Remaining args starting with the command name, e.g. ["run", ...].
        """
        first_arg_parser = XTSArgumentParser(prog='xts', add_help=False)
        first_arg_subparsers = first_arg_parser.add_subparsers(dest='alias_name',
                                                               metavar='')
        known_aliases = sorted(list(xts_alias.load_aliases()))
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

    def _validate_command_value(self, value, path: str):
        """Validate that a command entry is a string or a list of strings."""
        def _validate_shell_command(command: str, command_path: str):
            try:
                shlex.split(command, posix=True)
            except ValueError as exc:
                message = str(exc)
                if 'closing quotation' in message.lower() or 'unmatched' in message.lower():
                    raise ValueError(f'Invalid shell command at "{command_path}": unbalanced quotes') from exc
                raise ValueError(f'Invalid shell command at "{command_path}": {message}') from exc

        if isinstance(value, str):
            _validate_shell_command(value, path)
        elif isinstance(value, list):
            if not all(isinstance(item, str) for item in value):
                raise ValueError(f'Invalid command list at "{path}": all entries must be strings')
            for item in value:
                _validate_shell_command(item, path)
        else:
            raise ValueError(f'Invalid command definition at "{path}": expected a string or list of strings')

    def _validate_xts_structure(self, node, path: str = 'root'):
        """Validate the expected .xts structure recursively."""
        if isinstance(node, dict):
            for key, value in node.items():
                node_path = f'{path}/{key}'
                if key == 'command':
                    self._validate_command_value(value, node_path)
                elif isinstance(value, list):
                    raise ValueError(
                        f'Invalid .xts structure at "{node_path}": lists are not supported '
                        'in xts command sections'
                    )
                elif isinstance(value, dict):
                    self._validate_xts_structure(value, node_path)
        elif isinstance(node, list):
            raise ValueError(
                f'Invalid .xts structure at "{path}": root-level lists are not supported '
                'in xts configuration')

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
            if not isinstance(data, dict):
                raise ValueError('Invalid xts structure: root must be a mapping')
            self._xts_config = data
            self._command_sections = self._get_command_sections()
            self._find_on_add()
            self._validate_xts_structure(data)
            if self._ignored_sections:
                for ignored in self._ignored_sections:
                    print(f'Warning: section "{ignored}" will be ignored because it contains no command key')
            if not self._command_sections:
                print(f'No command sections found in xts file: {path}')
                raise SystemExit(1)
            print(f'Validation passed for: {path}')
            raise SystemExit(0)
        except ValueError as exc:
            print(str(exc))
            raise SystemExit(1) from exc
    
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
            if word in ('-h', '--help'):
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

    def _run_alias_command(self, alias: str, arguments: list[str]) -> int:
        """Run a command from the loaded file and return its highest exit code."""
        yaml_runner = YamlRunner(
            self._command_sections,
            program=f'xts {alias}',
            hierarchical=True,
            fail_fast=True,
            parser_class=XTSArgumentParser
        )
        _, _, exit_code = yaml_runner.run(arguments)
        return sorted(exit_code)[-1]

    def _run_on_add(self, alias: str, cached_path: str, yes: bool) -> int:
        """
        Run the on_add command of a file just added or refreshed as an alias.

        Asks first unless yes is set. With no terminal to ask on, prints the
        command instead of running it.

        Returns:
            int: The command's exit code, 0 if it was not run, 1 if on_add is invalid.
        """
        self.xts_config = cached_path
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
        return self._run_alias_command(alias, words)

    def _run_yaml_runner(self, alias:str, arguments:list[str]):
        resolved_xts_path = xts_alias.resolve_alias_to_xts_path(alias)
        # load xts config remove alias name from argv before parsing
        self.xts_config = resolved_xts_path
        if self._command_sections and not os.getenv('_XTS_COMPLETE'):
            self._show_menu_if_not_a_command(alias, arguments)
        try:
            raise SystemExit(self._run_alias_command(alias, arguments))
        except Exception as e:
            error(
                'An unrecognised command caused an error\n\n'
                f'Command Args: [{" ".join(arguments)}]\n\n'
                f'{str(e)}')
    
    def _run_completion(self, arg_parser:XTSArgumentParser):
        os.environ['_ARGPARSE_COMPLETE'] = os.getenv('_XTS_COMPLETE')
        completion = argparse_completion.get_completion(arg_parser)
        if 'alias_name' in completion:
            completion.remove('alias_name')
        if len(completion) == 0 and (comp_words:=(os.getenv('COMP_WORDS').split()))[1] in xts_alias.load_aliases().keys():
            os.environ['_YAML_RUNNER_COMPLETE'] = os.getenv('_XTS_COMPLETE')
            alias = comp_words[1]
            comp_words.remove('xts')
            comp_words.remove(alias)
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
        if len(sys.argv) <= 1 or sys.argv[1] in ('-h', '--help'):
            xts_menu.print_main_menu()
            raise SystemExit(0)
        known = [*sorted(xts_alias.load_aliases()), *xts_menu.BUILT_INS]
        if sys.argv[1] not in known:
            xts_menu.print_unknown([], sys.argv[1], known)
            raise SystemExit(2)
        args, remaining_args = parser.parse_known_args()
        args = vars(args)
        alias_name = args.get('alias_name')
        match alias_name:
            case 'alias':
                alias_name_subparser = list(filter(lambda x: x.dest == 'alias_name',parser._actions))[0]
                alias_subparser = alias_name_subparser.choices.get('alias')
                raise SystemExit(xts_alias.run_alias_builtin(alias_subparser, self._run_on_add))
            case 'validate':
                self._run_validate_command(remaining_args if remaining_args else [args.get('path', '')])
            case 'demo':
                run_demo(self)
                raise SystemExit(0)
            case 'create':
                raise SystemExit(run_create(args.get('path')))
            case _:
                self._run_yaml_runner(alias_name, remaining_args)



def main():
    XTS().run()

if __name__ == "__main__":
    main()
    