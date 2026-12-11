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
import sys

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
    from .utils import info, error, warning, is_url
except ImportError:
    from xts_core.utils import info, error, warning, is_url

try:
    from . import xts_alias
    from .demo import run_demo
    from .create import run_create
except ImportError:
    from xts_core import xts_alias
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

from xts_core.xts_rich_help_formatter import XTSRichHelpFormatter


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
        self._document = None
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
        function with `SafeLoader` for security, then loads it into the
        internal model (`xts_format`).

        A file that declares a newer schema, or a `requires.xts` this xts
        does not meet, is refused. A legacy file (no `schema:`) that breaks
        the format still runs as it did before, with a warning.

        Args:
            config (str): Path to the XTS configuration file.

        Raises:
            SystemExit: If file does not exist, cannot be read, YAML parsing
                fails, or the file needs a newer xts.
        """
        if os.path.exists(config) and re.search(r'.xts$',config):
            try:
                with open(config, 'r', encoding='utf-8') as config_stream:
                    self._xts_config = yaml.load(config_stream,SafeLoader)
            except PermissionError:
                error(f'Could not read xts config: {config}')
            except yaml.scanner.ScannerError as e:
                error(f'The xts file is incorrectly formatted: {config}')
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
            if declared:
                error(escape(f'{exc}\nCheck the file with: xts validate {config}'))
            warning(escape(f'{config}: {exc}. Running it as before; '
                           f'check it with: xts validate {config}'), stderr=True)
            self._command_sections = self._get_command_sections()
            return
        self._command_sections = self._document.runner_config()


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
        first_arg_parser = XTSArgumentParser(prog='xts',
                                             formatter_class=XTSRichHelpFormatter,
                                             add_help=False)
        first_arg_parser.add_argument(
            '--yes',
            action='store_true',
            help='Run commands marked destructive without asking.')
        first_arg_subparsers = first_arg_parser.add_subparsers(dest='alias_name',
                                                               metavar='')
        known_aliases = sorted(list(xts_alias.load_aliases()))
        if len(known_aliases) >= 1:
            first_arg_subparsers.add_parser('alias_name',
                                            aliases=known_aliases,
                                            help='Alias to run commands from.',
                                            add_help=False)

        alias_parser = first_arg_subparsers.add_parser('alias',
                                                        help='Add a module: xts alias <name> <.xts file, folder or .>; also list, remove, refresh')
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

        schema_errors = xts_format.json_schema_errors(data, document.schema_major)
        if schema_errors:
            for message in schema_errors:
                print(message)
            raise SystemExit(1)

        self._xts_config = data
        self._document = document
        self._command_sections = document.runner_config()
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

    def _prepare_command(self, alias: str, arguments: list[str],
                         assume_yes: bool) -> tuple[list[str], list[str]]:
        """Apply the checks xts enforces before a command runs.

        Destructive commands need confirmation (or --yes), and the declared
        credentials must be present; they are put in the environment.

        Returns:
            tuple: (arguments for yaml_runner, secret values to mask)
        """
        document = self._document
        if document is None:
            return arguments, []
        path = document.find_command(arguments)
        if path is None:
            return arguments, []
        run_path = document.runner_command_path(path)
        if run_path != path:
            warning(escape(f'yaml_runner 2.2 runs "{" ".join(run_path)}" for '
                           f'"{" ".join(path)}" because they share a name; '
                           'checks use the command that runs.'), stderr=True)
        destructive = 'destructive' in (document.effective_safety(path),
                                        document.effective_safety(run_path))
        if destructive:
            if '--yes' in arguments:
                assume_yes = True
                arguments = [arg for arg in arguments if arg != '--yes']
            self._confirm_destructive(alias, path, assume_yes)
        credentials = document.effective_credentials(run_path)
        try:
            values = resolve_credentials(credentials)
        except CredentialError as exc:
            error(escape(str(exc)))
        inject_credentials(values)
        if document.uses_env(run_path):
            warning('env, env_file and exports in this file are accepted but not applied yet; '
                    'they take effect when xts moves to yaml_runner 2.4 (xts_core #81).',
                    stderr=True)
        return arguments, list(values.values())

    def _run_yaml_runner(self, alias:str, arguments:list[str], assume_yes:bool=False):
        resolved_xts_path = xts_alias.resolve_alias_to_xts_path(alias)
        # Commands can use files beside their .xts file (not the cached copy).
        source_dir = xts_alias.resolve_alias_source_dir(alias)
        if source_dir:
            os.environ['XTS_FILE_DIR'] = source_dir
        else:
            os.environ.pop('XTS_FILE_DIR', None)
        # load xts config remove alias name from argv before parsing
        self.xts_config = resolved_xts_path
        secrets = []
        if not os.getenv('_YAML_RUNNER_COMPLETE'):
            arguments, secrets = self._prepare_command(alias, arguments, assume_yes)
        with masked_output(secrets):
            try:
                yaml_runner = YamlRunner(
                    self._command_sections,
                    program=f'xts {alias}',
                    hierarchical=True,
                    fail_fast=True,
                    parser_class=XTSArgumentParser
                )

                _, _, exit_code = yaml_runner.run(arguments)
                raise SystemExit(sorted(exit_code)[-1])
            except Exception as e:
                error(escape(mask(
                    'An unrecognised command caused an error\n\n'
                    f'Command Args: [{" ".join(arguments)}]\n\n'
                    f'{str(e)}', secrets)))
    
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
        if len(sys.argv) <= 1:
            parser.print_help()
            raise SystemExit(0)
        # xts alias <module name> <location> is short for xts alias add ...
        if (len(sys.argv) > 2 and sys.argv[1] == 'alias'
                and sys.argv[2] not in xts_alias.ALIAS_ACTIONS and not sys.argv[2].startswith('-')):
            sys.argv.insert(2, 'add')
        args, remaining_args = parser.parse_known_args()
        args = vars(args)
        alias_name = args.get('alias_name')
        match alias_name:
            case 'alias':
                alias_name_subparser = list(filter(lambda x: x.dest == 'alias_name',parser._actions))[0]
                alias_subparser = alias_name_subparser.choices.get('alias')
                raise SystemExit(xts_alias.run_alias_builtin(alias_subparser))
            case 'validate':
                self._run_validate_command(remaining_args if remaining_args else [args.get('path', '')])
            case 'migrate':
                raise SystemExit(run_migrate(remaining_args))
            case 'demo':
                run_demo(self)
                raise SystemExit(0)
            case 'create':
                raise SystemExit(run_create(args.get('path')))
            case None|'alias_name':
                parser.print_help()
                raise SystemExit(0)
            case _:
                self._run_yaml_runner(alias_name, remaining_args,
                                      assume_yes=bool(args.get('yes')))



def main():
    XTS().run()

if __name__ == "__main__":
    main()
    