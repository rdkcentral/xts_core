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

"""Menus shown for `xts`, `xts <alias>` and `xts <alias> <group>`."""

import difflib
import os
from importlib import metadata

import yaml
try:
    from yaml import CSafeLoader as SafeLoader
except ImportError:
    from yaml import SafeLoader
from rich.console import Console
from rich.table import Table
from rich.text import Text

from xts_core import xts_alias

BUILT_INS = {
    'alias': 'Add, list, refresh and remove aliases',
    'create': 'Create an .xts file step by step',
    'demo': 'Take a guided tour of xts',
    'validate': 'Check an .xts file for mistakes',
}


def _console(stderr: bool = False) -> Console:
    """Return a console that writes plain text when piped or NO_COLOR is set."""
    plain = {'color_system': None} if os.getenv('NO_COLOR') else {}
    return Console(stderr=stderr, highlight=False, markup=False, emoji=False, **plain)


def _print_rows(console: Console, rows: list[tuple[str, str]], width: int) -> None:
    table = Table.grid(padding=(0, 3, 0, 0))
    table.add_column(no_wrap=True, min_width=width)
    table.add_column(overflow='fold')
    for name, description in rows:
        table.add_row(Text(f'  {name}', style='cyan'), Text(description))
    console.print(table)


def _version() -> str:
    try:
        return metadata.version('xts')
    except metadata.PackageNotFoundError:
        return ''


def _alias_description(alias_info) -> str:
    """Return the description in an alias's file, or where the file came from."""
    source = xts_alias._get_source(alias_info)
    try:
        with open(xts_alias._get_cached_path(alias_info), encoding='utf-8') as stream:
            config = yaml.load(stream, SafeLoader)
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return f'Cannot be read: {source}'
    description = config.get('description') if isinstance(config, dict) else None
    if isinstance(description, str) and description.strip():
        return description.strip()
    home = os.path.expanduser('~')
    return f'~{source[len(home):]}' if source.startswith(f'{home}{os.sep}') else source


def print_main_menu() -> None:
    """Print the built-in commands, the aliases and how to get started."""
    console = _console()
    aliases = sorted(xts_alias.load_aliases().items())
    rows = [(name, _alias_description(alias_info)) for name, alias_info in aliases]
    width = max(len(name) for name in [*BUILT_INS, *dict(rows)]) + 2

    console.print(Text(f'xts {_version()}'.strip(), style='bold'))
    console.print('Run the commands in your .xts files.\n')
    if rows:
        console.print(Text('Aliases', style='bold'))
        _print_rows(console, rows, width)
        console.print()
    console.print(Text('Built-in commands', style='bold'))
    _print_rows(console, list(BUILT_INS.items()), width)
    console.print()
    if rows:
        console.print(f'See what an alias can do: xts {rows[0][0]}')
    else:
        console.print('Add your first alias: xts alias add <file.xts> --name <name>')


def is_group(node) -> bool:
    """Return True if a node holds commands but is not a command itself."""
    return isinstance(node, dict) and not node.get('command') and bool(choices(node))


def choices(node: dict) -> dict:
    """Return the commands and groups directly below a node."""
    return {str(name): child for name, child in node.items()
            if isinstance(child, dict) and (child.get('command') or is_group(child))}


def print_group_menu(path: list[str], node: dict) -> None:
    """Print the commands below an alias or group."""
    console = _console()
    prog = ' '.join(['xts', *path])
    heading = Text(prog, style='bold')
    description = node.get('description')
    if isinstance(description, str) and description.strip():
        heading.append(f'  {description.strip()}', style='not bold')
    console.print(heading)
    console.print()
    rows = [(name, str(child.get('description') or ''))
            for name, child in choices(node).items()]
    _print_rows(console, rows, max(len(name) for name, _ in rows) + 2)
    console.print()
    console.print(f'Run one with: {prog} <name>')


def print_unknown(path: list[str], word: str, valid: list[str]) -> None:
    """Say which word was wrong and what could have been typed instead."""
    console = _console(stderr=True)
    prog = ' '.join(['xts', *path])
    console.print(Text(f'"{word}" is not a command of "{prog}".' if path
                       else f'"{word}" is not an alias or a built-in command.', style='red'))
    close = difflib.get_close_matches(word, valid, n=1)
    if close:
        console.print(f'Did you mean: {prog} {close[0]}')
    console.print(f'Choose from: {", ".join(valid)}')
