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
import re
import textwrap
from importlib import metadata
from typing import NamedTuple

import yaml
try:
    from yaml import CSafeLoader as SafeLoader
except ImportError:
    from yaml import SafeLoader
from rich.console import Console
from rich.cells import cell_len
from rich.text import Text

from xts_core import xts_alias

BUILT_INS = {
    'alias': 'Add, list, refresh and remove aliases',
    'create': 'Create an .xts file step by step',
    'demo': 'Take a guided tour of xts',
    'migrate': 'Move an .xts file to the newest schema',
    'validate': 'Check an .xts file for mistakes',
}

#: Options that go before an alias name, as `xts --help` lists them.
RUN_OPTIONS = {
    '--dry-run': 'Show the commands without running them',
    '--json': 'Print the result as JSON',
    '--timeout SECONDS': 'Stop a command that runs too long',
    '--hang-after SECONDS': 'Stop a command that prints nothing',
    '--yes': 'Run destructive commands without asking',
}


def _console(stderr: bool = False) -> Console:
    """Return a console that writes plain text when piped or NO_COLOR is set."""
    plain = {'color_system': None} if os.getenv('NO_COLOR') else {}
    return Console(stderr=stderr, highlight=False, markup=False, emoji=False,
                   legacy_windows=False, **plain)


_LEVEL = re.compile(r'L\d(?:-L\d)?(?=:)')
_COUNT = re.compile(r'\(\d+ commands?\)$')
_MIN_ROOM = 20  # the fewest columns a description is wrapped beside its name


class _Marks(NamedTuple):
    group: str
    branch: str
    last: str
    pipe: str


def _marks(console) -> _Marks:
    """Return the group marker and tree lines the console can show."""
    if (console.encoding or '').lower().replace('-', '').startswith('utf'):
        return _Marks('\u25b8', '\u251c\u2500\u2500 ', '\u2514\u2500\u2500 ', '\u2502   ')
    return _Marks('>', '|-- ', '`-- ', '|   ')


def _one_line(description: str) -> str:
    """Return a description with every run of whitespace, newlines too, as one space."""
    return ' '.join(description.split())


def _describe(description: str, dim: bool = False) -> Text:
    """Return a description with its leading level, such as L1-L2, coloured.

    A multi-line YAML description becomes one line, so _print_rows() wraps
    the same text that it slices.
    """
    description = _one_line(description)
    text = Text(description, style='dim' if dim else '')
    level = _LEVEL.match(description)
    if level:
        text.stylize('magenta', 0, level.end())
    return text


def _print_rows(console: Console, rows: list[tuple[Text, Text]], width: int,
                indent: str = '  ', wrap_indent: str | None = None) -> None:
    """Print names in one column and descriptions wrapped in the next.

    When the names leave less than _MIN_ROOM columns for the descriptions,
    each description goes on the lines below its name instead, so no line
    is wider than the terminal. Lines carry no trailing spaces, so the menu
    can be copied or diffed.
    """
    wrap_indent = indent if wrap_indent is None else wrap_indent
    column = cell_len(indent) + width + 3
    stacked = console.width - column < _MIN_ROOM
    if stacked:
        column = max(cell_len(indent) + 2, cell_len(wrap_indent) + 1)
    room = max(console.width - column, 1)
    for name, description in rows:
        # Keep a group's count, such as "(3 commands)", on one line.
        if description.plain.isascii():
            kept = _COUNT.sub(lambda count: count[0].replace(' ', '\0'), description.plain)
            pieces = [piece.replace('\0', ' ') for piece in
                      textwrap.wrap(kept, room, break_on_hyphens=False)]
            lines, offset = [], 0
            for piece in pieces:
                offset = description.plain.index(piece, offset)
                lines.append(description[offset:offset + len(piece)])
                offset += len(piece)
        else:
            placeholder = next(chr(code) for code in range(0xe000, 0xf900)
                               if chr(code) not in description.plain)
            kept = description.copy()
            kept.plain = _COUNT.sub(lambda count: count[0].replace(' ', placeholder), kept.plain)
            lines = kept.wrap(console, room)
            for wrapped in lines:
                wrapped.plain = wrapped.plain.replace(placeholder, ' ')
                wrapped.rstrip()
            lines = [wrapped for wrapped in lines if wrapped.plain]
        line = Text(indent) + name
        if lines and not stacked:
            line.append(' ' * (column - line.cell_len))
            line.append_text(lines.pop(0))
        console.print(line, soft_wrap=True)
        for more in lines:
            padding = wrap_indent + ' ' * max(0, column - cell_len(wrap_indent))
            console.print(Text(padding) + more, soft_wrap=True)


def _hint(console: Console, message: str) -> None:
    console.print(Text(message, style='dim'), soft_wrap=True)


def _version() -> str:
    try:
        return metadata.version('xts')
    except metadata.PackageNotFoundError:
        return ''


def _alias_description(alias_info) -> tuple[str, bool]:
    """Return the description in an alias's file, or where the file came from.

    The second value is True when what is returned is the file's path.
    """
    source = xts_alias._get_source(alias_info)
    try:
        with open(xts_alias._get_cached_path(alias_info), encoding='utf-8') as stream:
            config = yaml.load(stream, SafeLoader)
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return f'Cannot be read: {source}', False
    description = config.get('description') if isinstance(config, dict) else None
    if isinstance(description, str) and description.strip():
        return description.strip(), False
    home = os.path.expanduser('~')
    return (f'~{source[len(home):]}' if source.startswith(f'{home}{os.sep}') else source), True


def print_main_menu() -> None:
    """Print the built-in commands, the aliases and how to get started."""
    console = _console()
    aliases = sorted(xts_alias.load_aliases().items())
    rows = [(name, *_alias_description(alias_info)) for name, alias_info in aliases]
    width = max(cell_len(name) for name in [*BUILT_INS, *(row[0] for row in rows)])

    console.print(Text(f'xts {_version()}'.strip(), style='bold'))
    console.print('Run the commands in your .xts files.\n')
    if rows:
        console.print(Text('Aliases', style='bold'))
        _print_rows(console, [(Text(name, style='cyan'), _describe(text, dim=is_path))
                              for name, text, is_path in rows], width)
        console.print()
    console.print(Text('Built-in commands', style='bold'))
    _print_rows(console, [(Text(name, style='cyan'), Text(text))
                          for name, text in BUILT_INS.items()], width)
    console.print()
    console.print(Text('Options (before alias)', style='bold'))
    _print_rows(console, [(Text(name, style='cyan'), Text(text))
                          for name, text in RUN_OPTIONS.items()],
                max(cell_len(name) for name in RUN_OPTIONS))
    console.print()
    if rows:
        _hint(console, f'See what an alias can do: xts {rows[0][0]}')
    else:
        _hint(console, 'Add your first alias: xts alias add <file.xts> --name <name>')


def is_group(node) -> bool:
    """Return True if a node holds commands but is not a command itself."""
    return isinstance(node, dict) and 'command' not in node and bool(choices(node))


def choices(node: dict) -> dict:
    """Return the commands and groups directly below a node."""
    return {str(name): child for name, child in node.items()
            if isinstance(child, dict) and ('command' in child or is_group(child))}


def _print_heading(console: Console, path: list[str], node: dict) -> None:
    """Print the command path in bold, then the node's description.

    Rich keeps the space before a line break when it wraps after a double
    space, so each wrapped line is stripped before it is printed.
    """
    heading = Text(' '.join(['xts', *path]), style='bold')
    description = node.get('description')
    if isinstance(description, str) and description.strip():
        heading.append(f'  {_one_line(description)}', style='not bold')
    for line in heading.wrap(console, console.width):
        line.rstrip()
        console.print(line, soft_wrap=True)


def _name_and_description(name: str, child: dict, marks: _Marks) -> tuple[Text, Text]:
    """Return a command's name and description; a group is marked and counted."""
    description = str(child.get('description') or '').strip()
    if not is_group(child):
        return Text(name, style='cyan'), _describe(description)
    count = len(choices(child))
    held = f'({count} command{"" if count == 1 else "s"})'
    return (Text(f'{name} {marks.group}', style='yellow'),
            _describe(f'{description} {held}' if description else held))


def print_group_menu(path: list[str], node: dict) -> None:
    """Print the commands below an alias or group."""
    console = _console()
    marks = _marks(console)
    prog = ' '.join(['xts', *path])
    _print_heading(console, path, node)
    console.print()
    rows = [_name_and_description(name, child, marks) for name, child in choices(node).items()]
    _print_rows(console, rows, max(name.cell_len for name, _ in rows))
    console.print()
    _hint(console, f'Run one with: {prog} <name>')
    if any(is_group(child) for child in choices(node).values()):
        _hint(console, f'See every command: {prog} --tree')


def print_tree(path: list[str], node: dict) -> None:
    """Print every command and group below an alias or group, as a tree."""
    console = _console()
    marks = _marks(console)
    _print_heading(console, path, node)

    def walk(node: dict, prefix: str) -> None:
        below = list(choices(node).items())
        rows = [_name_and_description(name, child, marks) for name, child in below]
        width = max(name.cell_len for name, _ in rows)
        for index, ((name, description), (_, child)) in enumerate(zip(rows, below)):
            last = index == len(below) - 1
            under = prefix + ('    ' if last else marks.pipe)
            wrap = under + (marks.pipe if is_group(child) else '    ')
            _print_rows(console, [(name, description)], width,
                        indent=prefix + (marks.last if last else marks.branch),
                        wrap_indent=wrap.rstrip())
            if is_group(child):
                walk(child, under)

    walk(node, '')


def print_unknown(path: list[str], word: str, valid: list[str]) -> None:
    """Say which word was wrong and what could have been typed instead."""
    console = _console(stderr=True)
    prog = ' '.join(['xts', *path])
    console.print(Text(f'"{word}" is not a command of "{prog}".' if path
                       else f'"{word}" is not an alias or a built-in command.', style='red'))
    close = difflib.get_close_matches(word, valid, n=1)
    if close:
        console.print(f'Did you mean: {prog} {close[0]}', soft_wrap=True)
    _hint(console, f'Choose from: {", ".join(valid)}')
