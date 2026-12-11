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

"""
Alias management for XTS.

Commands:
  xts alias list
  xts alias <path|url|dir> [--name <name>]
  xts alias add <path|url|dir> [--name <name>]
  xts alias remove <name>
  xts alias refresh <name>

Behavior:
- If a URL is provided:
    - download the .xts file
    - cache it under ~/.xts/cache/<filename>.xts
    - add an alias pointing to the cached local file
    - store the original URL for future refreshes
    - default alias name is filename without '.xts'
- If a file is provided:
    - cache it under ~/.xts/cache/<filename>.<hash>.xts
    - add an alias pointing to that file
    - store the original file path for future refreshes
    - default alias name is filename without '.xts'
- If a directory is provided:
    - add aliases for every '*.xts' file inside it
    - default alias name prefix is the directory name
    - if --name is provided, it becomes the prefix instead
    - aliases are created as '<prefix>/<filename_without_xts>'

Remove:
- `xts alias remove <name>` removes the alias mapping from aliases.json

Refresh:
- `xts alias refresh <name>` re-downloads or re-copies the file from its original source
"""

import hashlib
import json
import shutil
import sys
import os
from pathlib import Path
import requests
from urllib.parse import urlparse

try:
    from . import utils
except:
    from xts_core import utils

try:
    from .xts_arg_parser import XTSArgumentParser
except:
    from xts_core.xts_arg_parser import XTSArgumentParser

try:
    from .xts_format import check_compatible_text
except ImportError:
    from xts_core.xts_format import check_compatible_text

CACHE_DIR = os.path.expanduser("~/.xts/cache")
ALIAS_FILE = os.path.expanduser("~/.xts/aliases.json")

def _get_cached_path(alias_info) -> str:
    """
    Extract cached path from alias info, handling both old and new formats.
    
    Args:
        alias_info: Either a string (old format) or dict with 'cached_path' key (new format)
    
    Returns:
        The cached file path
    """
    if isinstance(alias_info, dict):
        return alias_info.get("cached_path", "")
    return alias_info  # old format: just a string path


def _get_source(alias_info) -> str:
    """
    Extract source path from alias info, handling both old and new formats.
    
    Args:
        alias_info: Either a string (old format) or dict with 'source' key (new format)
    
    Returns:
        The source path/URL
    """
    if isinstance(alias_info, dict):
        return alias_info.get("source", alias_info.get("cached_path", "unknown"))
    return alias_info  # old format: just a string path


def ensure_dirs():
    """Ensure that the cache and alias directories exist.

    Creates the cache directory (`CACHE_DIR`) and the directory
    containing the alias file (`ALIAS_FILE`) if they do not already exist.
    """
    os.makedirs(CACHE_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(ALIAS_FILE), exist_ok=True)

def _is_url(s: str) -> bool:
    """
    Return True if the string looks like an http(s) URL.
    """
    try:
        u = urlparse(s)
        return u.scheme in ("http", "https") and bool(u.netloc)
    except Exception:
        return False


def _strip_xts_suffix(name: str) -> str:
    """
    Remove a trailing '.xts' suffix from a filename.
    """
    return name[:-4] if name.endswith(".xts") else name


def _default_name_from_url(url: str) -> str:
    """
    Default alias name for a URL is the URL filename without '.xts'.
    """
    filename = Path(urlparse(url).path).name
    return _strip_xts_suffix(filename)


def _default_name_from_file(path: Path) -> str:
    """
    Default alias name for a file is the filename without '.xts'.
    """
    return _strip_xts_suffix(path.name)

def _cache_name_for_local_file(src: Path) -> str:
    """
    Produce a stable cache filename for a local file, avoiding collisions
    between same-basename files in different directories.
    """
    resolved = str(src.expanduser().resolve())
    h = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:10]

    # Keep readability: original basename + short hash + .xts
    if src.name.endswith(".xts"):
        base = src.name[:-4]
        return f"{base}.{h}.xts"
    return f"{src.name}.{h}.xts"

def fetch_url_to_cache(url):
    """Fetch a remote .xts file and store it in the cache.

    If the URL has been cached before, returns the existing cached file path.
    Otherwise, fetches the content from the URL, stores it in the cache,
    and then returns the cached path.

    Args:
        url: The remote URL pointing to a .xts file.

    Returns:
        The filesystem path to the cached .xts file.
    """
    ensure_dirs()
    filename = Path(urlparse(url).path).name
    if not filename:
        raise ValueError(f"URL does not contain a filename: {url}")
    
    cached_path = os.path.join(CACHE_DIR, filename)
    
    print(f"Fetching remote .xts config from: {url}")
    r = requests.get(url)
    r.raise_for_status()
    # Refuse a file this xts cannot run before it replaces the cached copy.
    check_compatible_text(r.text, url)

    with open(cached_path, "w", encoding="utf-8") as f:
        f.write(r.text)

    return cached_path

def cache_local_file_to_cache(src: Path) -> str:
    """
    Copy a local .xts file into the cache and return the cached path.

    This refreshes (overwrites) the cached file whenever called.
    """
    ensure_dirs()

    src = src.expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Local file not found: {src}")
    # Refuse a file this xts cannot run before it replaces the cached copy.
    check_compatible_text(src.read_text(encoding="utf-8", errors="replace"), str(src))

    cache_name = _cache_name_for_local_file(src)
    dst = Path(CACHE_DIR) / cache_name

    shutil.copy2(src, dst)  # overwrite to refresh
    return str(dst)

def load_aliases() -> dict:
    """
    Load aliases from ~/.xts/aliases.json.

    Returns:
        dict: {alias_name: {"cached_path": str, "source": str}}
              For backwards compatibility, old format {alias_name: path_string}
              is automatically migrated to new format.
    """
    ensure_dirs()
    if not os.path.exists(ALIAS_FILE):
        return {}
    with open(ALIAS_FILE, encoding="utf-8") as f:
        aliases = json.load(f)
    
    # Migrate old format to new format
    needs_migration = False
    for name, value in list(aliases.items()):
        if isinstance(value, str):
            # Old format: migrate to new format
            # For migrated aliases, source is same as cached_path (unknown original)
            aliases[name] = {
                "cached_path": value,
                "source": value
            }
            needs_migration = True
    
    if needs_migration:
        save_aliases(aliases)
    
    return aliases


def save_aliases(aliases: dict) -> None:
    """
    Save aliases to ~/.xts/aliases.json.
    """
    ensure_dirs()
    with open(ALIAS_FILE, "w", encoding="utf-8") as f:
        json.dump(aliases, f, indent=2, sort_keys=True)

def add_alias(name: str, cached_path: str, source: str) -> None:
    """
    Add or update an alias mapping.

    Args:
        name (str): Alias name.
        cached_path (str): Local cached .xts path the alias points to.
        source (str): Original source (URL or file path) of the alias.
    """
    aliases = load_aliases()
    aliases[name] = {
        "cached_path": cached_path,
        "source": source
    }
    save_aliases(aliases)


def list_aliases() -> None:
    aliases = load_aliases()
    if not aliases:
        utils.warning('No aliases added')
    for k, v in sorted(aliases.items()):
        source = _get_source(v)
        utils.info(f"[bold]{k}[/bold] [default]->[/default] {source}")


def remove_alias(name: str) -> bool:
    """
    Remove an alias if it exists.
    """
    aliases = load_aliases()

    if name not in aliases:
        return False
    
    alias_info = aliases[name]
    cached_path = _get_cached_path(alias_info)
    del aliases[name] 
    save_aliases(aliases)
    
    # remove cached file if it's inside ~/.xts/cache
    try:
        cache_root = Path(CACHE_DIR).expanduser().resolve()
        target = Path(cached_path).expanduser().resolve()
        if cache_root in target.parents and target.is_file():
            target.unlink()
    except Exception:
        # don't fail alias removal due to cache cleanup issues
        pass

    return True 


def resolve_alias_to_xts_path(alias_name: str) -> str | None:
    """
    Resolve an alias name to a local .xts file path.

    Args:
        alias_name (str): Alias name to resolve.

    Returns:
        str | None: Local path if found, else None.
    """
    aliases = load_aliases()
    alias_info = aliases.get(alias_name)
    if alias_info is None:
        return None
    return _get_cached_path(alias_info)


def _module_file(folder: Path, name: str | None) -> Path | None:
    """Return the one .xts file a folder stands for, or None.

    A repo keeps its file in its root or in an ``xts/`` folder. With a
    name, ``<name>.xts`` there is the file; otherwise a folder holding
    exactly one .xts file stands for it. Several unrelated files return
    None, and each is added as ``<prefix>/<file>``.
    """
    places = (folder, folder / "xts")
    if name:
        for place in places:
            candidate = place / f"{name}.xts"
            if candidate.is_file():
                return candidate
    for place in places:
        found = sorted(place.glob("*.xts"))
        if found:
            return found[0] if len(found) == 1 else None
    return None


def resolve_alias_source_dir(alias_name: str) -> str | None:
    """Return the folder of the local file an alias was added from.

    None when the alias came from a URL or its source file is gone.
    Commands get it as ``XTS_FILE_DIR`` so they can use files that sit
    beside their .xts file.
    """
    alias_info = load_aliases().get(alias_name)
    if alias_info is None:
        return None
    source = _get_source(alias_info)
    if _is_url(source) or not os.path.isfile(source) or source == _get_cached_path(alias_info):
        return None
    return os.path.dirname(os.path.abspath(source))


def add_alias_from_input(input_value: str, name: str | None) -> list[tuple[str, str]]:
    """
    Add alias(es) from a URL, file path, or directory.

    Returns:
        list[tuple[str, str]]: List of (alias_name, resolved_path) entries added.
    """
    added: list[tuple[str, str]] = []

    # URL case
    if _is_url(input_value):
        cached = fetch_url_to_cache(input_value)
        alias_name = name or _default_name_from_url(input_value)
        add_alias(alias_name, cached, input_value)  # source is the URL
        added.append((alias_name, cached))
        return added

    p = Path(input_value).expanduser()

    # File case
    if p.is_file():
        alias_name = name or _default_name_from_file(p)
        cached = cache_local_file_to_cache(p)
        source = str(p.resolve())  # source is the resolved file path
        add_alias(alias_name, cached, source)
        added.append((alias_name, cached))
        return added

    # Directory case
    if p.is_dir():
        single = _module_file(p, name)
        if single is not None:
            alias_name = name or _default_name_from_file(single)
            check_compatible_text(single.read_text(encoding="utf-8", errors="replace"), str(single.resolve()))
            cached = cache_local_file_to_cache(single)
            add_alias(alias_name, cached, str(single.resolve()))
            added.append((alias_name, cached))
            return added

        xts_files = sorted(p.glob("*.xts")) or sorted((p / "xts").glob("*.xts"))
        if not xts_files:
            raise FileNotFoundError(f"No .xts files found in directory: {p} (or its xts/ folder)")

        prefix = name or p.name

        # Check every file first, so a refused file adds none of them.
        for f in xts_files:
            check_compatible_text(f.read_text(encoding="utf-8", errors="replace"), str(f.resolve()))

        for f in xts_files:
            base = _default_name_from_file(f)
            alias_name = f"{prefix}/{base}"
            cached = cache_local_file_to_cache(f)
            source = str(f.resolve())  # source is the resolved file path
            add_alias(alias_name, cached, source)
            added.append((alias_name, cached))

        return added

    raise FileNotFoundError(f"Not a url, file, or directory: {input_value}")


def refresh_alias(alias_name: str) -> tuple[str, str]:
    """
    Refresh an alias by re-fetching or re-copying from the original source.

    Args:
        alias_name (str): Name of the alias to refresh.

    Returns:
        tuple[str, str]: (alias_name, new_cached_path)

    Raises:
        ValueError: If the alias doesn't exist or was migrated from old format.
        FileNotFoundError: If the source file/directory no longer exists.
    """
    aliases = load_aliases()
    
    if alias_name not in aliases:
        raise ValueError(f"Alias not found: {alias_name}")
    
    alias_info = aliases[alias_name]
    if not isinstance(alias_info, dict):
        raise ValueError(f"Cannot refresh alias '{alias_name}': missing source information")
    
    source = alias_info.get("source")
    cached = alias_info.get("cached_path")
    
    if not source:
        raise ValueError(f"Cannot refresh alias '{alias_name}': no source information available")
    
    # Check if this is a migrated alias (source == cached_path means unknown original)
    if source == cached:
        raise ValueError(
            f"Cannot refresh alias '{alias_name}': original source unknown (migrated from old format). "
            f"Remove and re-add the alias to enable refresh."
        )
    
    # Determine if source is a URL or local path
    if _is_url(source):
        # Re-fetch from URL
        cached = fetch_url_to_cache(source)
        add_alias(alias_name, cached, source)
        return (alias_name, cached)
    else:
        # Re-copy from local file
        p = Path(source).expanduser()
        if not p.is_file():
            raise FileNotFoundError(f"Source file not found: {source}")
        cached = cache_local_file_to_cache(p)
        add_alias(alias_name, cached, source)
        return (alias_name, cached)

ALIAS_ACTIONS = ('list', 'remove', 'rm', 'refresh', 'add')


def setup_alias_parser(parser:XTSArgumentParser):
    parser.usage = ('xts alias <module name> <.xts file, folder, "." or URL>\n'
                    '       xts alias {list,remove,refresh,add} ...')
    subparsers = parser.add_subparsers(dest='alias_action')
    list_parser = subparsers.add_parser('list',
                                        help='List all aliases.')
    remove_parser = subparsers.add_parser('remove', aliases=['rm'], help='Remove an alias.')
    remove_parser.add_argument('alias',
                                action='store',
                                help='Alias to remove.',
                                default=None,
                                choices=list(load_aliases().keys()))
    refresh_parser = subparsers.add_parser('refresh', help='Refresh an alias from its original source.')
    refresh_parser.add_argument('alias',
                              action='store',
                              help='Alias to refresh.',
                              default=None,
                              metavar='ALIAS_NAME')
    add_parser = subparsers.add_parser('add', help='Add an alias of an xts file URI.')
    add_parser.add_argument('path',
                             action='store',
                             metavar='URI',
                             default=None,
                             help='URI of xts file to add.')
    add_parser.add_argument('source',
                             nargs='?',
                             metavar='SOURCE',
                             help='With two arguments, the first is the alias name '
                                  'and this is the file, folder or URL (xts 2.0 form).')
    add_parser.add_argument('--name',
                              action='store',
                              help='Name to use for alias')

def run_alias_builtin(alias_parser) -> int:
    """
    Built-in alias CLI.

    Supported:
      xts alias <module name> <.xts file | folder | . | URL>
      xts alias list
      xts alias help
      xts alias remove <name>
      xts alias refresh <name>
      xts alias add <path|url|dir> [--name <name>]
      xts alias add <name> <path|url|dir>

    Notes:
    - A directory holding one .xts file (in it or its xts/ folder), or
      <name>.xts there, adds that file as <name>; otherwise every *.xts
      file is added as <prefix>/<file>.
    """
    if len(sys.argv) < 3:
        alias_parser.print_help()
        raise SystemExit(0)
    argv = sys.argv[2:]
    # The main form: xts alias <module name> <location>, where the location
    # is a .xts file, a folder ("." for this one) or a URL.
    if argv[0] not in ALIAS_ACTIONS and not argv[0].startswith('-'):
        argv = ['add'] + argv
    args_dict = vars(alias_parser.parse_args(argv))
    action = args_dict.get('alias_action')
    match action:
        case 'list':
            list_aliases()
            return 0
    
        case'remove'|'rm':
            if remove_alias(args_dict.get('alias')):
                print(f"Removed alias: {args_dict.get('alias')}")
                return 0
            print(f"Alias not found: {args_dict.get('alias')}")
            return 2

        case 'refresh':
            try:
                name, cached_path = refresh_alias(args_dict.get('alias'))
                print(f"Refreshed alias: {name} -> {cached_path}")
                return 0
            except (ValueError, FileNotFoundError) as e:
                utils.error(str(e))
                return 2
            except Exception as e:
                utils.error(f"Failed to refresh alias: {str(e)}")
                return 2

        case 'add':
            input_value = args_dict.get('path')
            if not input_value:
                alias_parser.print_help()
                return 2
            if args_dict.get('source'):
                if args_dict.get('name'):
                    alias_parser.error('give the name once: "add <name> <source>" or "add <source> --name <name>"')
                args_dict['name'], input_value = input_value, args_dict['source']

            try:
                added = add_alias_from_input(input_value, args_dict.get('name',None))
            except (FileNotFoundError, ValueError) as e:
                alias_parser.error(str(e))
                return 2
            except Exception as e:
                utils.error(f"Failed to add alias: {str(e)}")
                return 2
    
            for k, v in added:
                print(f"{k} -> {v}")
            return 0
