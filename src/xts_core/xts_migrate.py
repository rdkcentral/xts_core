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
import os
import stat
import sys
import tempfile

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


def _document_start(text: str) -> tuple[int, int]:
    """Where the document's keys may start, and their indent.

    Returns:
        tuple: (line after the ``---`` marker, or 0 without one; column of
        the first key)
    """
    line = 0
    for event in yaml.parse(text, SafeLoader):
        if isinstance(event, yaml.DocumentStartEvent) and event.explicit:
            line = next(token.start_mark.line for token in yaml.scan(text, SafeLoader)
                        if isinstance(token, yaml.DocumentStartToken)) + 1
        elif isinstance(event, yaml.MappingStartEvent):
            return line, event.start_mark.column
    return line, 0


def _declare_schema(text: str, major: int) -> str:
    """Insert ``schema: xts/<major>`` after the file's header comment.

    The header is the comment block at the very top (the licence). Comments
    after it belong to the keys below them, so the line goes before those.
    The line always goes after a ``---`` marker and any YAML directives.

    Raises:
        xts_format.XtsFormatError: The line cannot be added without
        changing what the file says, e.g. the file is one ``{...}`` map.
    """
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith('\n'):
        lines[-1] += '\n'
    start, indent = _document_start(text)
    index = start
    if not any(line.lstrip().startswith('#') for line in lines[:max(start - 1, 0)]):
        while index < len(lines) and lines[index].lstrip().startswith('#'):
            index += 1
        while index < len(lines) and not lines[index].strip():
            index += 1
    schema = f'{xts_format.SCHEMA_PREFIX}{major}'
    insert = [f'{" " * indent}schema: {schema}\n']
    if index > start and lines[index - 1].strip():
        insert.insert(0, '\n')
    if index < len(lines):
        insert.append('\n')
    new_text = ''.join(lines[:index] + insert + lines[index:])

    data = yaml.load(text, SafeLoader)
    try:
        unchanged = 'schema' not in data and yaml.load(new_text, SafeLoader) == {**data, 'schema': schema}
    except yaml.YAMLError:
        unchanged = False
    if not unchanged:
        raise xts_format.XtsFormatError(
            f'Cannot add "schema: {schema}" to this file without breaking it. Write its top-level '
            'keys one per line, with no command or group named "schema", and try again.')
    return new_text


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
    # Read the result back, so a file is never replaced by one xts refuses.
    xts_format.load_document(yaml.load(new_text, SafeLoader), check_requires=False)
    return new_text, major, declared, current


def write_atomically(path, text):
    """Replace the file at path with text, so a failure part way leaves
    the original whole: write a temporary file beside it with the same
    permissions, then rename it over the original. A symlink is followed,
    so the file it points at is replaced and the link is kept."""
    target = os.path.realpath(path)
    mode = stat.S_IMODE(os.stat(target).st_mode)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(target), prefix='.xts-migrate-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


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
    try:
        write_atomically(args.path, new)
    except OSError as exc:
        print(f'Not written: {exc}. {args.path} is unchanged.')
        return 1
    print(f'Wrote {args.path}')
    return 0
