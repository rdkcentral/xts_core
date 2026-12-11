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

"""``xts migrate <file>``: rewrite an .xts file to the newest schema.

The diff is shown first. The file is only written after confirmation, or
with ``--yes``; ``--dry-run`` shows the diff and writes nothing.

A legacy file (no ``schema:``) is read as xts/1, so moving it to xts/1
only adds the ``schema: xts/1`` line. When a new major is added, add its
step to ``MIGRATIONS``: a function taking the text at major N and returning
the text at major N+1. Steps work on the text, so comments survive.
"""

import difflib
import sys

import yaml
try:
    from yaml import CSafeLoader as SafeLoader
except ImportError:
    from yaml import SafeLoader

try:
    from . import xts_format
    from .xts_arg_parser import XTSArgumentParser
except ImportError:
    from xts_core import xts_format
    from xts_core.xts_arg_parser import XTSArgumentParser


def _declare_schema(text: str, major: int) -> str:
    """Insert ``schema: xts/<major>`` after the file's header comment.

    The header is the comment block at the very top (the licence). Comments
    after it belong to the keys below them, so the line goes before those.
    """
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith('\n'):
        lines[-1] += '\n'
    index = 0
    while index < len(lines) and lines[index].lstrip().startswith('#'):
        index += 1
    while index < len(lines) and not lines[index].strip():
        index += 1
    insert = [f'schema: {xts_format.SCHEMA_PREFIX}{major}\n']
    if index > 0 and lines[index - 1].strip():
        insert.insert(0, '\n')
    if index < len(lines):
        insert.append('\n')
    return ''.join(lines[:index] + insert + lines[index:])


#: Steps from major N to N+1. Empty while xts/1 is the newest schema.
MIGRATIONS = {}


def migrate_text(text: str) -> tuple[str, int, bool, int]:
    """Return the text rewritten to the newest schema.

    Returns:
        tuple: (new_text, from_major, was_declared, to_major)

    Raises:
        xts_format.XtsFormatError: The file cannot be parsed, is malformed,
        or declares a schema newer than this xts supports.
    """
    try:
        data = yaml.load(text, SafeLoader)
    except yaml.YAMLError as exc:
        raise xts_format.XtsFormatError('The xts file is incorrectly formatted') from exc
    if not isinstance(data, dict):
        raise xts_format.XtsFormatError('Invalid xts structure: root must be a mapping')
    major, declared = xts_format.declared_major(data)
    if major > xts_format.LATEST_MAJOR:
        xts_format.check_compatible({'schema': data['schema']}, 'This file')
    # Load it first, so a malformed file is reported rather than rewritten.
    xts_format.load_document(data, check_requires=False)

    new_text = text
    current = major
    while current < xts_format.LATEST_MAJOR:
        new_text = MIGRATIONS[current](new_text)
        current += 1
    if not declared:
        new_text = _declare_schema(new_text, current)
    return new_text, major, declared, current


def unified_diff(path: str, old: str, new: str) -> str:
    """A unified diff of the change, as text."""
    return ''.join(difflib.unified_diff(
        old.splitlines(keepends=True), new.splitlines(keepends=True),
        fromfile=f'{path} (before)', tofile=f'{path} (after)'))


def run_migrate(argv: list[str], stdin=None) -> int:
    """Entry point for ``xts migrate``. Returns the exit code."""
    parser = XTSArgumentParser(
        prog='xts migrate',
        description='Rewrite an .xts file to the newest schema, showing a diff first.')
    parser.add_argument('path', nargs='?', help='Path to the .xts file to migrate')
    parser.add_argument('--yes', action='store_true', help='Write the change without asking')
    parser.add_argument('--dry-run', action='store_true', help='Show the diff and write nothing')
    args = parser.parse_args(argv)
    if not args.path:
        parser.print_help()
        return 1
    stdin = stdin or sys.stdin
    try:
        with open(args.path, 'r', encoding='utf-8') as stream:
            old = stream.read()
    except OSError:
        print(f'xts config specified does not exist: {args.path}')
        return 1
    try:
        new, major, declared, target = migrate_text(old)
    except xts_format.XtsFormatError as exc:
        print(str(exc))
        return 1
    if new == old:
        print(f'{args.path} is already at the newest schema ({xts_format.SCHEMA_PREFIX}{target}).')
        return 0
    source = f'{xts_format.SCHEMA_PREFIX}{major}' + ('' if declared else ' (legacy, no schema declared)')
    print(f'Migrating {args.path} from {source} to {xts_format.SCHEMA_PREFIX}{target}:')
    print(unified_diff(args.path, old, new), end='')
    if args.dry_run:
        print('Dry run: nothing written.')
        return 0
    if not args.yes:
        if not stdin.isatty():
            print('Not written: run again with --yes to write the change.')
            return 1
        print('Write this change? [y/N] ', end='', flush=True)
        answer = stdin.readline().strip().lower()
        if answer not in ('y', 'yes'):
            print('Not written.')
            return 1
    with open(args.path, 'w', encoding='utf-8') as stream:
        stream.write(new)
    print(f'Wrote {args.path}')
    return 0
