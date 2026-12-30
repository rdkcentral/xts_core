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

"""The .xts file format: schema versions, validation and the internal model.

Every .xts file may declare ``schema: xts/<major>``. A file without it is a
legacy file and is read as ``xts/1``, today's format, so existing files keep
running unchanged.

Each supported major has a loader in ``LOADERS``. A loader validates the
file and turns it into the same internal model, an ``XtsDocument``, so
files of different majors run side by side. A file that declares a newer
major than this xts supports is refused with an "upgrade xts" message.

Within a major, changes only add: new optional keys and new commands.
Renaming or removing a key, or changing what it means, needs a new major,
a new loader and a migration step in ``xts_migrate``.

The keys xts owns are listed in ``COMMAND_KEYS`` and ``GROUP_KEYS``. Every
other key is metadata: it may hold a scalar, list or map, is kept on the
model for tools that want it, and is ignored at run time.
"""

import json
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from importlib import metadata as importlib_metadata
from pathlib import Path

import yaml
try:
    from yaml import CSafeLoader as SafeLoader
except ImportError:
    from yaml import SafeLoader

try:
    from . import xts_platform
except ImportError:
    from xts_core import xts_platform

SCHEMA_PREFIX = 'xts/'
LEGACY_MAJOR = 1
SUPPORTED_MAJORS = (1,)
LATEST_MAJOR = max(SUPPORTED_MAJORS)

#: Where the JSON Schema for each major is published.
SCHEMA_DIR = Path(__file__).resolve().parent / 'schema'

#: How to upgrade xts, quoted in refusal messages.
UPGRADE_HINT = ('pip install --upgrade git+https://github.com/rdkcentral/xts_core.git@master '
                '&& xts-install')

#: The xts release that first understands the keys added to xts/1 in #80.
#: Files using them should declare ``requires: {xts: ">=<this>"}``.
XTS1_EXTENSIONS_SINCE = '2.1.0'

#: Keys added to xts/1 after 2.0.0, with the xts release that added them.
KEYS_SINCE = {
    'safety': XTS1_EXTENSIONS_SINCE,
    'credentials': XTS1_EXTENSIONS_SINCE,
    'env': XTS1_EXTENSIONS_SINCE,
    'env_file': XTS1_EXTENSIONS_SINCE,
    'exports': XTS1_EXTENSIONS_SINCE,
    'inputs': XTS1_EXTENSIONS_SINCE,
    'timeout': XTS1_EXTENSIONS_SINCE,
}

#: Keys only meaningful at the top of a file.
ROOT_KEYS = ('schema', 'requires')
#: The top-level section yaml_runner (2.4) reads as reusable snippets.
FUNCTIONS_KEY = 'functions'
FUNCTION_NAME = re.compile(r'^\w+$')
#: Keys xts owns on a group (and on the file itself, the root group).
GROUP_KEYS = ('description', 'safety', 'credentials', 'env', 'env_file')
#: Keys xts owns on a command.
COMMAND_KEYS = ('command', 'description', 'params', 'safety', 'inputs', 'timeout',
                'env', 'env_file', 'exports', 'credentials')

SAFETY_VALUES = ('safe', 'destructive')
CREDENTIAL_SOURCES = ('env', 'file', 'keyring')
CREDENTIAL_KEYS = ('from', 'required', 'path', 'var', 'service', 'username', 'description')
INPUT_TYPES = ('string', 'integer', 'number', 'boolean', 'array', 'object', 'path')
ENV_NAME = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
INPUT_NAME = re.compile(r'^[A-Za-z_][A-Za-z0-9_-]*$')
#: Options yaml_runner answers with help, running nothing.
HELP_OPTIONS = ('-h', '--help')


def is_help_option(arg: str) -> bool:
    """True for -h, --help, or --help shortened as argparse accepts it (--h, --he, --hel)."""
    return arg == '-h' or (len(arg) >= 3 and '--help'.startswith(arg))
SCHEMA_VALUE = re.compile(r'^xts/([1-9][0-9]*)$')


class XtsFormatError(ValueError):
    """The file breaks the .xts format."""


class FatalFormatError(XtsFormatError):
    """A mistake that stops the file, even a legacy one that runs as before."""


class EmptyCommandError(FatalFormatError):
    """A command runs nothing.

    Always fatal, even for a legacy file: a command that runs nothing is
    a mistake in the file, and running it would report success.
    """


class ReservedNameError(FatalFormatError):
    """The top-level ``functions`` section is not yaml_runner's snippets.

    Always fatal: yaml_runner reads that section as reusable snippets,
    ``name: {command: text}``, so a command or group of that name would
    stop every command in the file.
    """


def _check_functions(value, where: str) -> dict:
    """Check yaml_runner's ``functions`` section and return it.

    Each entry is ``name: {command: text}`` (a description may sit beside
    it); commands use it as ``{{name}}``.

    Raises:
        ReservedNameError: The section is shaped as a command or a group.
    """
    shape = ('"functions" at the top of a file holds reusable snippets for '
             'yaml_runner, each "name: {command: text}" and used as {{name}}; '
             'rename a command or group of that name')
    if not isinstance(value, dict) or 'command' in value:
        raise ReservedNameError(f'"{where}": {shape}')
    for name, function in value.items():
        body = function.get('command') if isinstance(function, dict) else None
        if (not isinstance(name, str) or not FUNCTION_NAME.match(name)
                or not isinstance(body, str) or not body.strip()):
            raise ReservedNameError(f'"{where}/{name}": {shape}')
    return dict(value)


class SchemaTooNewError(XtsFormatError):
    """The file declares a schema major this xts does not support."""


class RequiresError(XtsFormatError):
    """The file needs a newer xts than this one."""


@dataclass
class XtsCommand:
    """One runnable command, with the keys xts owns pulled out."""
    path: tuple
    command: object
    description: str = ''
    params: dict = field(default_factory=dict)
    safety: str | None = None
    inputs: list = field(default_factory=list)
    timeout: float | None = None
    env: dict = field(default_factory=dict)
    env_file: list = field(default_factory=list)
    exports: list = field(default_factory=list)
    credentials: dict = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)
    refusal: str = ''


@dataclass
class XtsGroup:
    """A group of commands (the file itself is the root group, path ())."""
    path: tuple
    description: str = ''
    safety: str | None = None
    credentials: dict = field(default_factory=dict)
    env: dict = field(default_factory=dict)
    env_file: list = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    children: list = field(default_factory=list)
    refusal: str = ''


@dataclass
class XtsDocument:
    """The internal model every loader produces, whatever the file's major."""
    source: str
    schema_major: int
    schema_declared: bool
    requires: dict
    root: XtsGroup
    groups: dict
    commands: dict
    raw: dict
    warnings: list = field(default_factory=list)
    #: yaml_runner's reusable snippets, {name: {command: text}}, used in
    #: commands as {{name}}; not commands themselves.
    functions: dict = field(default_factory=dict)

    @property
    def schema(self) -> str:
        """The schema the file is read as, e.g. ``xts/1``."""
        return f'{SCHEMA_PREFIX}{self.schema_major}'

    @property
    def is_legacy(self) -> bool:
        """True when the file declares no schema (read as xts/1)."""
        return not self.schema_declared

    def _chain(self, path: tuple) -> list:
        """The root, each group down the path, then the command (if any)."""
        chain = [self.root]
        for depth in range(1, len(path)):
            group = self.groups.get(path[:depth])
            if group is not None:
                chain.append(group)
        if tuple(path) in self.commands:
            chain.append(self.commands[tuple(path)])
        return chain

    def effective_safety(self, path: tuple) -> str | None:
        """The command's own safety, else the nearest group's, else None."""
        for node in reversed(self._chain(path)):
            if node.safety:
                return node.safety
        return None

    def refusal(self, path: tuple) -> str:
        """Why a command must not run, or '' when it may.

        Set on a legacy file whose ``credentials`` cannot be read: they
        could be neither checked nor masked.
        """
        return next((node.refusal for node in self._chain(path) if node.refusal), '')

    def effective_credentials(self, path: tuple) -> dict:
        """Credentials declared on the file, its groups and the command."""
        merged = {}
        for node in self._chain(path):
            merged.update(node.credentials)
        return merged

    def effective_env(self, path: tuple) -> dict:
        """The env map for a command, inner levels overriding outer ones.

        Values are returned as written; yaml_runner expands ``${VAR}`` when
        the command runs.
        """
        merged = {}
        for node in self._chain(path):
            merged.update(node.env)
        return merged

    def effective_env_files(self, path: tuple) -> list:
        """Every env_file for a command, outermost first."""
        files = []
        for node in self._chain(path):
            files.extend(node.env_file)
        return files

    def find_command(self, args: list[str]) -> tuple[tuple, bool]:
        """Walk the command-line arguments down the groups to a command.

        Args:
            args (list[str]): Arguments after the alias name.

        Returns:
            tuple: (path, wants_help). The path is a command's, or a
            group's when the arguments name no command, which runs nothing.
            wants_help is True when yaml_runner would print help for the
            path. After a passthrough command only an immediate ``--help``
            counts; a later one may be data for the command.

        Raises:
            XtsFormatError: An option comes before the command. yaml_runner
                would still run the command, so it must be refused.
        """
        path = ()
        for index, arg in enumerate(args):
            if arg == '--yes':
                continue
            if is_help_option(arg):
                return path, True
            if arg.startswith('-'):
                option = arg.split('=', 1)[0]
                raise XtsFormatError(f'Option "{option}" comes before the command, so the command was '
                                     'not run. Put options after the command name.')
            candidate = path + (arg,)
            if candidate in self.commands:
                return candidate, self._wants_help(candidate, args[index + 1:])
            if candidate not in self.groups:
                return path, False
            path = candidate
        return path, False

    def _wants_help(self, path: tuple, args: list[str]) -> bool:
        """True when the arguments after a command ask for its help."""
        args = [arg for arg in args if arg != '--yes']
        if self.commands[path].params.get('passthrough'):
            return bool(args) and is_help_option(args[0])
        if '--' in args:
            args = args[:args.index('--')]
        return any(is_help_option(arg) for arg in args)

    def runner_config(self, text_commands: bool = False) -> dict:
        """The commands as plain yaml_runner input, metadata removed.

        yaml_runner reads a key whose value is a mapping as a sub-command
        (``credentials``, for one), so only the keys it applies are passed
        on: ``env`` and ``env_file`` at every level, a command's
        ``timeout``, and the file's ``functions`` snippets. A destructive command is tagged ``(destructive)`` in its
        help text.

        Args:
            text_commands (bool): Turn a legacy command that is a number or
                a boolean into text, so the rest of the file still runs.
                Off when checking a file, which refuses such a command.
        """
        def add_env(out: dict, node) -> None:
            if node.env:
                out['env'] = dict(node.env)
            if node.env_file:
                out['env_file'] = list(node.env_file)

        def build(group: XtsGroup) -> dict:
            out = {}
            if group.path and group.description:
                out['description'] = group.description
            add_env(out, group)
            for child in group.children:
                if child in self.commands:
                    out[child[-1]] = build_command(self.commands[child])
                else:
                    out[child[-1]] = build(self.groups[child])
            return out

        def build_command(command: XtsCommand) -> dict:
            out = {'command': _command_text(command.command) if text_commands
                   else command.command}
            description = command.description
            if self.effective_safety(command.path) == 'destructive':
                description = f'{description} (destructive)'.strip()
            if description:
                out['description'] = description
            if command.params:
                out['params'] = command.params
            if command.timeout:
                out['timeout'] = command.timeout
            add_env(out, command)
            return out

        config = build(self.root)
        if self.functions:
            config[FUNCTIONS_KEY] = {name: dict(function)
                                     for name, function in self.functions.items()}
        return config


def _command_text(command):
    """A command as yaml_runner takes it: a string, or a list of strings.

    A legacy file may give a number or a boolean (``command: 5``); it is
    run as text, as before, so one bad command does not stop the others.
    """
    if isinstance(command, list):
        return [item if isinstance(item, str) else str(item) for item in command]
    return command if isinstance(command, str) else str(command)


def xts_version() -> str | None:
    """The installed xts version, or None when it cannot be found."""
    for dist in ('xts', 'xts_core'):
        try:
            return importlib_metadata.version(dist)
        except importlib_metadata.PackageNotFoundError:
            continue
    return None


def parse_version(text: str) -> tuple:
    """Turn ``2.4`` or ``2.4.1`` into a comparable tuple of three ints."""
    parts = str(text).strip().split('.')
    if not parts or not all(part.isdigit() for part in parts) or len(parts) > 3:
        raise XtsFormatError(f'Invalid version "{text}": expected numbers like 2.4 or 2.4.1')
    numbers = [int(part) for part in parts]
    while len(numbers) < 3:
        numbers.append(0)
    return tuple(numbers)


_SPEC = re.compile(r'^\s*(>=|<=|==|!=|>|<)?\s*([0-9][0-9.]*)\s*$')


def parse_version_spec(spec: str) -> list[tuple]:
    """Parse ``">=2.4,<3"`` into ``[('>=', (2,4,0)), ('<', (3,0,0))]``.

    A bare version means ``>=``.
    """
    if not isinstance(spec, str) or not spec.strip():
        raise XtsFormatError(f'Invalid version requirement "{spec}": expected e.g. ">=2.1"')
    clauses = []
    for part in spec.split(','):
        match = _SPEC.match(part)
        if not match:
            raise XtsFormatError(f'Invalid version requirement "{spec}": expected e.g. ">=2.1"')
        clauses.append((match.group(1) or '>=', parse_version(match.group(2))))
    return clauses


def version_satisfies(version: str, spec: str) -> bool:
    """True when ``version`` meets every clause of ``spec``."""
    current = parse_version(version)
    checks = {
        '>=': lambda a, b: a >= b, '<=': lambda a, b: a <= b,
        '>': lambda a, b: a > b, '<': lambda a, b: a < b,
        '==': lambda a, b: a == b, '!=': lambda a, b: a != b,
    }
    return all(checks[op](current, wanted) for op, wanted in parse_version_spec(spec))


def spec_lower_bound(spec: str) -> tuple | None:
    """The lowest version a spec allows, or None when it sets no floor."""
    bounds = [wanted for op, wanted in parse_version_spec(spec) if op in ('>=', '>', '==')]
    return max(bounds) if bounds else None


def parse_schema_field(value) -> int:
    """Return the major from ``xts/<major>``; raise on anything else."""
    if not isinstance(value, str) or not SCHEMA_VALUE.match(value.strip()):
        raise XtsFormatError(f'Invalid schema "{value}": expected "xts/<major>", e.g. "xts/1"')
    return int(SCHEMA_VALUE.match(value.strip()).group(1))


def declared_major(data: dict) -> tuple[int, bool]:
    """The file's schema major and whether it was declared.

    A command, or a group of commands, named ``schema`` declares nothing.
    """
    if isinstance(data, dict) and 'schema' in data and not contains_command(data['schema']):
        return parse_schema_field(data['schema']), True
    return LEGACY_MAJOR, False


def _upgrade_message(source: str, needs: str) -> str:
    current = xts_version() or 'unknown'
    return (f'{source} needs {needs}, but this is xts {current}. '
            f'Upgrade xts: {UPGRADE_HINT}')


def check_compatible(data, source: str = '<file>', current: str | None = None) -> None:
    """Refuse a file this xts cannot run: a newer schema or ``requires``.

    Only the header is checked, so a legacy file that is otherwise
    malformed is left for ``xts validate`` to report.

    Raises:
        SchemaTooNewError: The file's schema major is newer than supported.
        RequiresError: The file's ``requires.xts`` is not met.
        XtsFormatError: The schema or requires field itself is malformed.
    """
    if not isinstance(data, dict):
        return
    major, _ = declared_major(data)
    requires = data.get('requires')
    if not isinstance(requires, dict) or contains_command(requires):
        requires = {}
    if major not in SUPPORTED_MAJORS:
        if major > LATEST_MAJOR:
            needs = f'schema xts/{major}'
            if isinstance(requires.get('xts'), str):
                needs += f' (xts {requires["xts"]})'
            raise SchemaTooNewError(
                _upgrade_message(source, needs)
                + f' This xts reads schemas up to xts/{LATEST_MAJOR}.')
        raise XtsFormatError(f'{source}: schema xts/{major} is no longer supported')
    wanted = requires.get('xts')
    if wanted is None:
        return
    if not isinstance(wanted, str):
        raise XtsFormatError(f'{source}: requires.xts must be a version string such as ">=2.1"')
    parse_version_spec(wanted)
    current = current or xts_version()
    if current is None:
        return
    if not version_satisfies(current, wanted):
        raise RequiresError(_upgrade_message(source, f'xts {wanted}'))


def check_compatible_text(text: str, source: str) -> None:
    """``check_compatible`` for unparsed text; unparsable text is skipped."""
    try:
        data = yaml.load(text, SafeLoader)
    except (yaml.YAMLError, ValueError):  # ValueError: a date that does not exist
        return
    check_compatible(data, source)


def is_credentials_map(value) -> bool:
    """True for a ``credentials`` map that has a credential named ``command``.

    Such a map has a ``command`` key without being a command: its value is
    a credential (a map or nothing), where a command's is a string or list.
    """
    if not isinstance(value, dict) or 'command' not in value:
        return False
    spec = value['command']
    return spec is None or (isinstance(spec, dict) and not contains_command(spec))


def contains_command(value, key=None) -> bool:
    """True for a map that is, or holds somewhere below it, a command.

    Args:
        value: The value to look in.
        key: The key the value sits under, when known. A ``credentials``
            map with a credential named ``command`` is not a command.
    """
    if not isinstance(value, dict):
        return False
    if key == 'credentials' and is_credentials_map(value):
        return False
    if 'command' in value:
        return True
    return any(contains_command(child, name) for name, child in value.items())


def _where(path: tuple) -> str:
    return '/'.join(('root',) + tuple(str(part) for part in path))


def _validate_shell_command(command: str, where: str) -> None:
    """Check a shell line's quoting.

    A one-line command is checked with shlex, as in 2.0.0. A multi-line
    script (here-documents, apostrophes inside them) is checked with
    ``bash -n`` when bash is present, since shlex cannot read scripts.
    """
    if '\n' in command.strip():
        bash = xts_platform.find_bash()
        if bash is None:
            return
        result = subprocess.run([bash, '-n'], input=command, capture_output=True,
                                encoding='utf-8', errors='replace', check=False)
        if result.returncode != 0:
            detail = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else 'syntax error'
            raise XtsFormatError(f'Invalid shell command at "{where}": {detail}')
        return
    try:
        shlex.split(command, posix=True)
    except ValueError as exc:
        message = str(exc)
        if 'closing quotation' in message.lower() or 'unmatched' in message.lower():
            raise XtsFormatError(f'Invalid shell command at "{where}": unbalanced quotes') from exc
        raise XtsFormatError(f'Invalid shell command at "{where}": {message}') from exc


def validate_command_value(value, where: str, check_shell: bool = True) -> None:
    """A command is a string or a list of strings, each a valid shell line.

    An empty command (``""``, ``[]`` or a list of only blank strings) runs
    nothing and is refused.
    """
    if isinstance(value, (str, list)) and all(
            isinstance(item, str) and not item.strip()
            for item in ([value] if isinstance(value, str) else value)):
        raise EmptyCommandError(f'Empty command at "{where}": a command must run something')
    if isinstance(value, str):
        if check_shell:
            _validate_shell_command(value, where)
    elif isinstance(value, list):
        if not all(isinstance(item, str) for item in value):
            raise XtsFormatError(f'Invalid command list at "{where}": all entries must be strings')
        for item in value:
            if check_shell:
                _validate_shell_command(item, where)
    else:
        raise XtsFormatError(
            f'Invalid command definition at "{where}": expected a string or list of strings')


def _check_description(value, where: str) -> str:
    if not isinstance(value, str):
        raise XtsFormatError(f'Invalid description at "{where}": expected a string')
    return value


def _check_safety(value, where: str) -> str:
    if value not in SAFETY_VALUES:
        raise XtsFormatError(
            f'Invalid safety at "{where}": expected one of {", ".join(SAFETY_VALUES)}')
    return value


def _check_env_name(name, where: str) -> None:
    if not isinstance(name, str) or not ENV_NAME.match(name):
        raise XtsFormatError(f'Invalid variable name "{name}" at "{where}"')


def _check_env(value, where: str) -> dict:
    if not isinstance(value, dict):
        raise XtsFormatError(f'Invalid env at "{where}": expected a map of NAME: value')
    for name, item in value.items():
        _check_env_name(name, where)
        if isinstance(item, (dict, list)) or item is None:
            raise XtsFormatError(
                f'Invalid env value for "{name}" at "{where}": expected a string, number or boolean')
    return {name: str(item) if not isinstance(item, bool) else str(item).lower()
            for name, item in value.items()}


def _check_env_file(value, where: str) -> list:
    files = [value] if isinstance(value, str) else value
    if not isinstance(files, list) or not files or not all(isinstance(f, str) and f for f in files):
        raise XtsFormatError(f'Invalid env_file at "{where}": expected a path or a list of paths')
    return list(files)


def _check_exports(value, where: str) -> list:
    if not isinstance(value, list):
        raise XtsFormatError(f'Invalid exports at "{where}": expected a list of variable names')
    for name in value:
        _check_env_name(name, where)
    return list(value)


def _check_credentials(value, where: str) -> dict:
    if not isinstance(value, dict):
        raise XtsFormatError(f'Invalid credentials at "{where}": expected a map of NAME: {{from: ...}}')
    out = {}
    for name, spec in value.items():
        _check_env_name(name, where)
        spec = {} if spec is None else spec
        if not isinstance(spec, dict):
            raise XtsFormatError(
                f'Invalid credential "{name}" at "{where}": expected a map such as {{from: env}}')
        unknown = sorted(str(key) for key in set(spec) - set(CREDENTIAL_KEYS))
        if unknown:
            raise XtsFormatError(
                f'Invalid credential "{name}" at "{where}": unknown key(s) {", ".join(unknown)}')
        source = spec.get('from', 'env')
        if source not in CREDENTIAL_SOURCES:
            raise XtsFormatError(
                f'Invalid credential "{name}" at "{where}": from must be one of '
                f'{", ".join(CREDENTIAL_SOURCES)}')
        if 'required' in spec and not isinstance(spec['required'], bool):
            raise XtsFormatError(f'Invalid credential "{name}" at "{where}": required must be true or false')
        for key in ('path', 'service', 'username', 'description'):
            if key in spec and not isinstance(spec[key], str):
                raise XtsFormatError(f'Invalid credential "{name}" at "{where}": {key} must be a string')
        if 'var' in spec:
            _check_env_name(spec['var'], where)
        if source == 'file' and not spec.get('path'):
            raise XtsFormatError(f'Invalid credential "{name}" at "{where}": from: file needs a path')
        out[name] = dict(spec, **{'from': source, 'required': spec.get('required', True)})
    return out


def _check_inputs(value, where: str) -> list:
    if not isinstance(value, list):
        raise XtsFormatError(f'Invalid inputs at "{where}": expected a list of {{name, type, required, help}}')
    for index, item in enumerate(value):
        item_where = f'{where}[{index}]'
        if not isinstance(item, dict):
            raise XtsFormatError(f'Invalid input at "{item_where}": expected a map')
        name = item.get('name')
        if not isinstance(name, str) or not INPUT_NAME.match(name):
            raise XtsFormatError(f'Invalid input at "{item_where}": name is required and must be a word')
        if 'type' in item and item['type'] not in INPUT_TYPES:
            raise XtsFormatError(
                f'Invalid input at "{item_where}": type must be one of {", ".join(INPUT_TYPES)}')
        if 'required' in item and not isinstance(item['required'], bool):
            raise XtsFormatError(f'Invalid input at "{item_where}": required must be true or false')
        if 'help' in item and not isinstance(item['help'], str):
            raise XtsFormatError(f'Invalid input at "{item_where}": help must be a string')
    return list(value)


def _check_timeout(value, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise XtsFormatError(f'Invalid timeout at "{where}": expected a number of seconds above 0')
    return value


def _check_params(value, where: str) -> dict:
    if not isinstance(value, dict):
        raise XtsFormatError(f'Invalid params at "{where}": expected a map')
    if 'passthrough' in value and not isinstance(value['passthrough'], bool):
        raise XtsFormatError(f'Invalid params at "{where}": passthrough must be true or false')
    return value


def _check_requires(value, where: str) -> dict:
    if not isinstance(value, dict):
        raise XtsFormatError(f'Invalid requires at "{where}": expected a map such as {{xts: ">=2.1"}}')
    if 'xts' in value:
        if not isinstance(value['xts'], str):
            raise XtsFormatError(f'Invalid requires at "{where}": xts must be a version string such as ">=2.1"')
        parse_version_spec(value['xts'])
    if 'python' in value:
        packages = value['python']
        if not isinstance(packages, list) or not all(isinstance(p, str) for p in packages):
            raise XtsFormatError(f'Invalid requires at "{where}": python must be a list of package specs')
    return value


def _check_list_value(value, where: str) -> None:
    """Commands cannot be defined inside a list (unchanged from 2.0.0)."""
    if any(isinstance(item, dict) and 'command' in item for item in value):
        raise XtsFormatError(
            f'Invalid .xts structure at "{where}": lists are not supported '
            'in xts command sections')


_GROUP_CHECKS = {
    'description': _check_description,
    'safety': _check_safety,
    'credentials': _check_credentials,
    'env': _check_env,
    'env_file': _check_env_file,
}

_COMMAND_CHECKS = {
    'description': _check_description,
    'params': _check_params,
    'safety': _check_safety,
    'inputs': _check_inputs,
    'timeout': _check_timeout,
    'env': _check_env,
    'env_file': _check_env_file,
    'exports': _check_exports,
    'credentials': _check_credentials,
}


def _load_v1(data: dict, source: str, declared: bool, check_shell: bool = True,
             strict: bool = True) -> XtsDocument:
    """Loader for schema xts/1 (and legacy files that declare no schema).

    With ``strict=False`` a malformed key becomes a warning and the rest of
    the file still loads, so one mistake cannot switch off the ``safety``
    and ``credentials`` declared elsewhere.
    """
    groups = {}
    commands = {}
    warnings = []
    requires = {}
    functions = {}

    def check(checker, *args, default=None):
        """Run one check; when not strict, warn and use the default."""
        try:
            return checker(*args)
        except XtsFormatError as exc:
            if strict or isinstance(exc, FatalFormatError):
                raise
            warnings.append(str(exc))
            return default

    def set_key(node, key: str, value, checker, where: str) -> None:
        """Check a key xts owns and put it on its command or group."""
        try:
            setattr(node, key, checker(value, where))
        except XtsFormatError as exc:
            if strict:
                raise
            warnings.append(str(exc))
            if key == 'credentials':
                node.refusal = str(exc)
            elif key == 'safety' and 'destructive' in str(value).lower():
                node.safety = 'destructive'
            elif key == 'description':
                node.description = str(value)
            elif key == 'params' and isinstance(value, dict):
                node.params = value

    def load_command(path: tuple, node: dict) -> XtsCommand:
        where = _where(path)
        check(validate_command_value, node['command'], f'{where}/command', check_shell)
        command = XtsCommand(path=path, command=node['command'])
        for key, value in node.items():
            if key == 'command':
                continue
            if key in _COMMAND_CHECKS:
                set_key(command, key, value, _COMMAND_CHECKS[key], f'{where}/{key}')
            else:
                command.metadata[key] = value
        return command

    def load_group(path: tuple, node: dict, is_root: bool) -> XtsGroup:
        group = XtsGroup(path=path)
        where = _where(path)
        for key, value in node.items():
            child_path = path + (key,)
            child_where = f'{where}/{key}'
            if is_root and key == FUNCTIONS_KEY:
                functions.update(_check_functions(value, child_where))
                continue
            if contains_command(value, key):
                if key in GROUP_KEYS or key in COMMAND_KEYS or key in ROOT_KEYS:
                    warnings.append(
                        f'"{child_where}" is a command but "{key}" is also an xts key; '
                        'it is kept as a command. Rename it before moving to a newer schema.')
                if 'command' in value:
                    commands[child_path] = load_command(child_path, value)
                else:
                    groups[child_path] = load_group(child_path, value, False)
                group.children.append(child_path)
            elif is_root and key == 'schema':
                check(parse_schema_field, value)
            elif is_root and key == 'requires':
                requires.update(check(_check_requires, value, child_where, default={}))
            elif is_root and key == 'command':
                # 2.0.0 checked a top-level command too, though it never runs.
                check(validate_command_value, value, child_where, check_shell)
                group.metadata[key] = value
            elif key in _GROUP_CHECKS:
                set_key(group, key, value, _GROUP_CHECKS[key], child_where)
            else:
                if isinstance(value, list):
                    check(_check_list_value, value, child_where)
                group.metadata[key] = value
        return group

    root = load_group((), data, True)
    return XtsDocument(source=source, schema_major=1, schema_declared=declared,
                       requires=requires, root=root, groups=groups,
                       commands=commands, raw=data, warnings=warnings,
                       functions=functions)


#: One loader per supported major. Each returns an ``XtsDocument``.
LOADERS = {
    1: _load_v1,
}


def load_document(data, source: str = '<file>', current: str | None = None,
                  check_requires: bool = True, check_shell: bool = True) -> XtsDocument:
    """Validate parsed .xts data and load it into the internal model.

    Args:
        data: The parsed YAML.
        source (str): Name used in messages.
        current (str, optional): xts version to check ``requires`` against.
        check_requires (bool): Refuse the file when ``requires.xts`` is unmet.
        check_shell (bool): Check each command's shell quoting. ``xts
            validate`` does; a run does not, as in 2.0.0.

    Raises:
        XtsFormatError: The file is malformed, too new, or needs a newer xts.
    """
    if not isinstance(data, dict):
        raise XtsFormatError('Invalid xts structure: root must be a mapping')
    if check_requires:
        check_compatible(data, source, current)
    major, declared = declared_major(data)
    loader = LOADERS.get(major)
    if loader is None:
        check_compatible({'schema': data['schema']}, source, current)
        raise XtsFormatError(f'{source}: no loader for schema xts/{major}')
    return loader(data, source, declared, check_shell)


def load_legacy(data, source: str = '<file>') -> XtsDocument:
    """Load a legacy file that breaks the format, keeping what is valid.

    Used to run such a file as before, with its valid protections. What is
    malformed is in the document's ``warnings``.
    """
    return _load_v1(data if isinstance(data, dict) else {}, source, False,
                    check_shell=False, strict=False)


def load_file(path: str, **kwargs) -> XtsDocument:
    """Read, parse and load an .xts file.

    Raises:
        XtsFormatError: The file is malformed, too new, or needs a newer xts.
        OSError: The file cannot be read.
    """
    with open(path, 'r', encoding='utf-8') as stream:
        try:
            data = yaml.load(stream, SafeLoader)
        except yaml.YAMLError as exc:
            raise XtsFormatError(f'The xts file is incorrectly formatted: {path}') from exc
    return load_document(data, source=str(path), **kwargs)


def newer_key_warnings(document: XtsDocument) -> list[str]:
    """Warn about keys that are newer than the file's declared ``requires``.

    An older xts ignores keys it does not know, so a file using them
    should say which xts it needs.
    """
    used = {}
    nodes = [document.root] + list(document.groups.values()) + list(document.commands.values())
    for node in nodes:
        for key in KEYS_SINCE:
            value = getattr(node, key, None)
            if value not in (None, {}, [], ''):
                used.setdefault(key, _where(node.path))
    if not used:
        return []
    spec = document.requires.get('xts')
    floor = spec_lower_bound(spec) if spec else None
    warnings = []
    for key, where in used.items():
        since = KEYS_SINCE[key]
        if floor is None or floor < parse_version(since):
            warnings.append(
                f'"{key}" (at "{where}") needs xts {since} or newer, but the file does not '
                f'declare requires: {{xts: ">={since}"}}; an older xts would ignore it.')
    return warnings


def schema_path(major: int) -> Path:
    """Where the JSON Schema for a major is published."""
    return SCHEMA_DIR / f'xts-{major}.json'


def load_json_schema(major: int) -> dict:
    """Read the published JSON Schema for a major."""
    with open(schema_path(major), 'r', encoding='utf-8') as stream:
        return json.load(stream)


def json_schema_errors(data, major: int) -> list[str] | None:
    """Check data against the published JSON Schema.

    Returns:
        list[str] | None: Error messages, or None when the optional
        ``jsonschema`` package is not installed.
    """
    try:
        import jsonschema
    except ImportError:
        return None
    validator = jsonschema.Draft202012Validator(load_json_schema(major))
    errors = []
    for err in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path)):
        where = _where(tuple(err.absolute_path))
        errors.append(f'Schema check failed at "{where}": {err.message}')
    return errors

