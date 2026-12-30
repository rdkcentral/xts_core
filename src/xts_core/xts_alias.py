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
  xts alias list [--check]
  xts alias clean [--yes]
  xts alias <path|url|dir> [--name <name>]
  xts alias add <path|url|dir> [--name <name>]
  xts alias remove <name>
  xts alias refresh <name>

Behavior:
- If a URL is provided:
    - download the .xts file
    - cache it under ~/.xts/cache/<filename>.<url-hash>.xts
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

Update check:
- Once a day, any xts command except `alias list` compares each alias's
  file with its URL or path and prints the ones that have changed on
  stderr. It runs nothing from any alias, fetches only the URL each alias
  was added from, gives up after SCAN_BUDGET seconds and never changes the
  command's output or exit code. XTS_NO_UPDATE_CHECK=1 turns it off.
- `xts alias list --check` does more, because you asked: it also fetches
  every URL a file lists under `sources:` (following an .xts source into
  its own) and runs each alias's own top-level `check` command.
"""

import contextlib
import errno
import hashlib
import json
import shutil
import stat
import subprocess
import sys
import os
import tempfile
import time
import uuid
from pathlib import Path
import requests
from rich.markup import escape
from urllib.parse import urlparse

import yaml
try:
    from yaml import CSafeLoader as SafeLoader
except ImportError:
    from yaml import SafeLoader

try:
    from . import utils, xts_platform
except:
    from xts_core import utils, xts_platform

try:
    from .xts_arg_parser import XTSArgumentParser
except:
    from xts_core.xts_arg_parser import XTSArgumentParser

try:
    from . import xts_format
    from .xts_format import check_compatible_text
except ImportError:
    from xts_core import xts_format
    from xts_core.xts_format import check_compatible_text

CACHE_DIR = os.path.expanduser("~/.xts/cache")
ALIAS_FILE = os.path.expanduser("~/.xts/aliases.json")
CHECK_INTERVAL = 24 * 60 * 60
CHECK_TIMEOUT = 30
#: Seconds a timed-out check has to stop what it started: yaml_runner gives a
#: command 2 seconds between SIGTERM and SIGKILL.
CHECK_STOP_GRACE = 5
SCAN_BUDGET = 10   # seconds the daily scan may take in all
URL_TIMEOUT = 5    # seconds it waits for any one URL
FETCH_TIMEOUT = 30  # seconds alias add or refresh waits for a URL...
FETCH_BUDGET = 120  # ...and lets its download take in all
MAX_SOURCE_DEPTH = 5

#: Names xts uses itself: its built-in commands, and the parser entry that
#: stands for every alias. An alias with one of these could never be run.
BUILTIN_NAMES = ("alias", "alias_name", "create", "demo", "migrate", "validate")


def check_alias_name(name: str) -> None:
    """Refuse an alias named after a built-in command.

    Raises:
        ValueError: The name is one xts uses itself.
    """
    if name in BUILTIN_NAMES:
        raise ValueError(f'"{name}" is the name of an xts built-in, so it cannot be an alias. '
                         'Choose another with --name <name>.')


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


def _is_source_url(s: str) -> bool:
    """Return whether a declared source has a usable HTTP hostname and port."""
    try:
        parsed = urlparse(s)
        return (parsed.scheme in ("http", "https") and bool(parsed.hostname)
                and (parsed.port is None or 0 < parsed.port <= 65535))
    except ValueError:
        return False


def _same_alias(first, second) -> bool:
    """Compare alias identity without comparing source fingerprints."""
    if not isinstance(first, dict) or not isinstance(second, dict):
        return first is not None and first == second
    return all(first.get(key) == second.get(key) for key in ("cached_path", "source", "revision"))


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

#: A group's settings that xts passes to yaml_runner, which are not commands.
RUNNER_GROUP_SETTINGS = ("env", "env_file")


def check_runnable(text: str, source: str) -> None:
    """
    Raise ValueError when xts could not run any command from this text.

    This is looser than `xts validate`: a section xts ignores is allowed.
    The commands are checked as xts hands them to yaml_runner, after the
    .xts format's metadata (safety, credentials, notes) is taken out.
    """
    try:
        config = yaml.load(text, SafeLoader)
    except (yaml.YAMLError, ValueError) as exc:  # ValueError: a date that does not exist
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}" if mark else ""
        problem = getattr(exc, "problem", None) or str(exc) or "cannot be parsed"
        raise ValueError(f"{source} is not valid YAML{where}: {problem}") from exc
    if isinstance(config, dict):
        config = _runner_view(config, source)

    def count_commands(node, path: tuple, strict: bool) -> int:
        # Read the way yaml_runner reads the file: it skips `description` and
        # a group's `env` and `env_file`, a
        # map with a `command` key is a command and any other map is a group.
        # Every entry of a group it keeps must be a map, or it stops every
        # command in the file.
        if "command" in node:
            command, name = node["command"], " ".join(path)
            if not command:
                raise ValueError(f'{source}: the command of "{name}" is empty')
            lines = command if isinstance(command, list) else [command]
            if not all(isinstance(line, str) for line in lines):
                raise ValueError(f'{source}: the command of "{name}" must be text '
                                 "or a list of text")
            params = node.get("params")
            if params and not isinstance(params, dict):
                raise ValueError(f'{source}: the params of "{name}" must be a map')
            return 1
        total = 0
        for key, child in node.items():
            if key == "description":
                continue
            if key in RUNNER_GROUP_SETTINGS and not has_command_key(child):
                continue  # a group's environment, which yaml_runner applies
            if key == "":
                raise ValueError(f'{source}: a command or group in "{" ".join(path)}" has no name')
            if not isinstance(key, str):
                # YAML reads 1 or true as a number or a boolean, which argparse cannot use
                raise ValueError(f'{source}: "{" ".join((*path, str(key)))}" needs a name in '
                                 'quotes, such as "1"')
            if isinstance(child, dict):
                total += count_commands(child, (*path, str(key)), strict)
            elif strict:
                raise ValueError(f'{source}: "{" ".join((*path, str(key)))}" must be '
                                 "a command or a group")
        return total

    def section_commands(name, section) -> int:
        # A top-level section with no `command` key in it is dropped whole,
        # so nothing inside it is read; any other section is read strictly.
        if name in ("description", xts_format.FUNCTIONS_KEY) or not has_command_key(section):
            return 0  # functions are yaml_runner's snippets, not commands
        if not isinstance(name, str):
            raise ValueError(f'{source}: "{name}" needs a name in quotes, such as "1"')
        return count_commands(section, (str(name),), strict=True)

    def has_command_key(node) -> bool:
        # xts keeps a section that has a `command` key anywhere in it
        return isinstance(node, dict) and (
            "command" in node or any(has_command_key(child) for child in node.values()))

    if not isinstance(config, dict) or not sum(
            section_commands(name, section) for name, section in config.items()):
        raise ValueError(f"{source} has no commands")


def _runner_view(config: dict, source: str) -> dict:
    """
    The commands of a parsed file as xts runs them: through the .xts format
    model, as XTS._load_document does, with metadata removed.

    Raises:
        ValueError: The file declares a schema it breaks, or has an empty
            command; xts would refuse to run it.
    """
    try:
        document = xts_format.load_document(config, source=source,
                                            check_requires=False, check_shell=False)
    except xts_format.XtsFormatError as exc:
        _, declared = xts_format.declared_major(config)
        if declared or isinstance(exc, xts_format.FatalFormatError):
            raise ValueError(f"{source}: {exc}") from exc
        try:  # a legacy file that breaks the format still runs, as before
            document = xts_format.load_legacy(config, source=source)
        except xts_format.XtsFormatError as legacy_exc:
            raise ValueError(f"{source}: {legacy_exc}") from legacy_exc
    return document.runner_config()


def _check_file(path: Path) -> None:
    """Raise ValueError when a local file could not be run."""
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path} is not a UTF-8 text file") from exc
    check_runnable(text, str(path))


def fetch_url_to_cache(url) -> tuple[str, str]:
    """Fetch a remote .xts file and stage it for the cache.

    The file is written beside its cached path, not over it: add_alias
    puts it in place under the alias lock, so `alias remove` or
    `alias clean` can't delete it between the copy and the registry update.

    Args:
        url: The remote URL pointing to a .xts file.

    Returns:
        tuple[str, str]: (staged copy, cached path) to pass to add_alias.
    """
    ensure_dirs()
    filename = Path(urlparse(url).path).name
    if not filename:
        raise ValueError(f"URL does not contain a filename: {url}")

    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
    cached_path = os.path.join(CACHE_DIR, f"{Path(filename).stem}.{digest}.xts")

    print(f"Fetching remote .xts config from: {url}")
    try:
        r = requests.get(url, timeout=FETCH_TIMEOUT, stream=True)
        r.raise_for_status()
        text = _download_text(r, time.monotonic() + FETCH_BUDGET)
    except requests.RequestException as e:
        raise ValueError(f"Could not fetch {url}: {e}") from e
    check_compatible_text(text, url)  # a newer schema or xts is refused first
    check_runnable(text, url)  # before it replaces a working copy

    fd, staged = tempfile.mkstemp(dir=CACHE_DIR, prefix=".stage-")
    try:
        os.chmod(staged, 0o666 & ~_umask())  # mkstemp makes it 0600
        # newline="": the copy is compared with the URL byte for byte
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(staged)
        raise
    return staged, cached_path

def _umask() -> int:
    """The process's umask, which can only be read by setting it."""
    mask = os.umask(0o022)
    os.umask(mask)
    return mask


def cache_local_file_to_cache(src: Path) -> tuple[str, str]:
    """
    Copy a local .xts file beside its cached path and return both.

    As for fetch_url_to_cache, add_alias installs the copy under the
    alias lock.

    Returns:
        tuple[str, str]: (staged copy, cached path) to pass to add_alias.
    """
    ensure_dirs()

    src = src.expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Local file not found: {src}")
    check_compatible_text(src.read_text(encoding="utf-8", errors="replace"), str(src))
    _check_file(src)  # before it replaces a working copy

    cache_name = _cache_name_for_local_file(src)
    dst = Path(CACHE_DIR) / cache_name

    fd, staged = tempfile.mkstemp(dir=CACHE_DIR, prefix=".stage-")
    os.close(fd)
    try:
        shutil.copy2(src, staged)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(staged)
        raise
    return staged, str(dst)

def load_aliases() -> dict:
    """
    Load aliases from ~/.xts/aliases.json.

    Returns:
        dict: {alias_name: {"cached_path": str, "source": str}}
              For backwards compatibility, old format {alias_name: path_string}
              is automatically migrated to new format.
    """
    aliases, needs_migration = _read_aliases()
    if needs_migration:
        # Read it again under the lock: another xts may have changed the
        # file since, and saving the first read would undo that change.
        with alias_lock():
            aliases, needs_migration = _read_aliases()
            if needs_migration:
                save_aliases(aliases)
    return aliases


def _read_aliases() -> tuple[dict, bool]:
    """Read aliases.json, migrating old entries; True when any were old."""
    ensure_dirs()
    if not os.path.exists(ALIAS_FILE):
        return {}, False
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
    return aliases, needs_migration


def save_aliases(aliases: dict) -> None:
    """
    Save aliases to ~/.xts/aliases.json, atomically: a reader never sees
    half a file. Callers that read, change and save hold alias_lock().
    """
    ensure_dirs()
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(ALIAS_FILE), prefix=".aliases-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(aliases, f, indent=2, sort_keys=True)
        os.replace(tmp, ALIAS_FILE)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


_lock_depth = 0


@contextlib.contextmanager
def alias_lock():
    """
    Hold the lock every writer of aliases.json takes, so two xts processes
    can't each read the file and write back their own copy. Re-entrant
    within one process.
    """
    global _lock_depth
    if _lock_depth:
        _lock_depth += 1
        try:
            yield
        finally:
            _lock_depth -= 1
        return
    ensure_dirs()
    with open(ALIAS_FILE + ".lock", "a") as handle:
        xts_platform.lock(handle)
        _lock_depth = 1
        try:
            yield
        finally:
            _lock_depth = 0
            xts_platform.unlock(handle)


def add_alias(name: str, cached_path: str, source: str, staged: str | None = None,
              expected=None) -> None:
    """
    Add or update an alias mapping.

    Nothing the file names under `sources:` is fetched here: those are
    fetched only when asked for, by `xts alias list --check`. Adding or
    refreshing an alias starts its sources afresh, and gives the entry a
    new revision so a check that started before can't save its results.

    Args:
        name (str): Alias name.
        cached_path (str): Local cached .xts path the alias points to.
        source (str): Original source (URL or file path) of the alias.
        staged (str): A copy to move to cached_path first, under the lock
            that `alias remove` and `alias clean` hold to delete it.
        expected: When refreshing, the alias entry that was read before staging.

    Raises:
        ValueError: The name is one xts uses itself, or the alias changed
            while refreshing.
    """
    try:
        check_alias_name(name)
        with alias_lock():
            aliases = load_aliases()
            if expected is not None and not _same_alias(aliases.get(name), expected):
                raise ValueError(f"Cannot refresh alias '{name}': it changed while refreshing")
            backup = None
            existed = os.path.exists(cached_path)
            changed = staged is not None and (
                not existed or _read_regular(staged) != _read_regular(cached_path))
            if staged is not None and existed:
                fd, backup = tempfile.mkstemp(dir=CACHE_DIR, prefix=".backup-")
                os.close(fd)
                try:
                    shutil.copy2(cached_path, backup)
                except BaseException:
                    os.unlink(backup)
                    raise
            installed = False
            keep_backup = False
            try:
                if staged is not None:
                    os.replace(staged, cached_path)
                    installed = True
                if changed:
                    target = os.path.realpath(os.path.expanduser(cached_path))
                    for other_name, entry in aliases.items():
                        if (other_name != name and isinstance(entry, dict)
                                and os.path.realpath(os.path.expanduser(_get_cached_path(entry))) == target):
                            entry.pop("sources", None)
                            entry["revision"] = uuid.uuid4().hex
                aliases[name] = {
                    "cached_path": cached_path,
                    "source": source,
                    "revision": uuid.uuid4().hex,
                }
                save_aliases(aliases)
            except BaseException:
                if installed and backup is not None:
                    keep_backup = True
                    os.replace(backup, cached_path)
                    backup = None
                elif installed and not existed:
                    os.unlink(cached_path)
                raise
            finally:
                if backup is not None and not keep_backup:
                    with contextlib.suppress(OSError):
                        os.unlink(backup)
    except BaseException:
        if staged is not None:
            with contextlib.suppress(OSError):
                os.unlink(staged)
        raise


def _declared_sources(xts_text: str) -> list[str]:
    """The URLs an .xts file lists under its top-level `sources:`."""
    try:
        data = yaml.safe_load(xts_text)
    except (yaml.YAMLError, ValueError):  # ValueError: a bad date such as 2026-13-45
        return []
    declared = data.get("sources") if isinstance(data, dict) else None
    if not isinstance(declared, list):
        return []
    return [url for url in declared if isinstance(url, str) and _is_source_url(url)]


def snapshot_sources(xts_text: str) -> dict:
    """
    Hash every URL an .xts file declares under `sources:`.

    A source that is itself an .xts file is followed into its own
    `sources:`, so the whole tree is covered; each URL is fetched once,
    and the walk stops MAX_SOURCE_DEPTH files deep. Redirects are not
    followed: a source that redirects counts as unreachable.

    Returns:
        dict: {url: sha256 of its content, or None when it can't be reached}.
    """
    found = {}
    pending = [(url, 1) for url in _declared_sources(xts_text)]
    while pending:
        url, depth = pending.pop(0)
        if url in found:
            continue
        try:
            response = requests.get(url, timeout=10, allow_redirects=False)
            response.raise_for_status()
            if 300 <= getattr(response, "status_code", 200) < 400:
                raise requests.RequestException(f"{url} redirects")
        except requests.RequestException:
            found[url] = None
            continue
        found[url] = hashlib.sha256(response.content).hexdigest()
        if depth < MAX_SOURCE_DEPTH and urlparse(url).path.endswith(".xts"):
            text = response.content.decode("utf-8", "replace")
            pending.extend((child, depth + 1) for child in _declared_sources(text))
    return found


def sources_state(name: str, alias_info) -> dict:
    """
    Fetch an alias's sources and compare them with the first time they
    were fetched since the alias was added or refreshed.

    Only `xts alias list --check` calls this: it is the one place xts
    contacts the URLs a file names. A source seen for the first time, or
    one that was unreachable until now, becomes the baseline; one that
    can't be reached keeps its last good fingerprint.

    Returns:
        dict: {url: 'changed' or 'unreachable'} for each source that is
        not as recorded.
    """
    try:
        text = _read_regular(_get_cached_path(alias_info)).decode("utf-8", "replace")
    except OSError:
        return {}
    current = snapshot_sources(text)
    states = {}
    with alias_lock():
        aliases = load_aliases()
        entry = aliases.get(name)
        recorded = dict(entry.get("sources", {})) if isinstance(entry, dict) else {}
        for url, digest in current.items():
            if digest is None:
                states[url] = "unreachable"
            elif recorded.get(url) is None:
                recorded[url] = digest
            elif recorded[url] != digest:
                states[url] = "changed"
        if isinstance(entry, dict) and _same_alias(entry, alias_info) and recorded != entry.get("sources", {}):
            entry["sources"] = recorded
            save_aliases(aliases)
    return states


def alias_state(alias_info, check_url: bool = False, timeout: float = 10,
                deadline: float | None = None, follow_redirects: bool = True) -> str:
    """
    Compare an alias's cached copy with its source.

    Args:
        alias_info: The alias's entry from load_aliases().
        check_url (bool): Download a URL source to compare it.
        timeout (float): Seconds to wait for a URL.
        deadline (float): time.monotonic() by which a download must end;
            one that runs past it counts as unreachable.
        follow_redirects (bool): False for the daily check, which runs
            inside any xts command and so never contacts a host the user
            didn't choose; a redirect then counts as unreachable.

    Returns:
        str: 'up to date', 'changed', 'missing', 'unreadable', 'unreachable',
             or '' when there is nothing to compare.
    """
    source, cached = _get_source(alias_info), Path(_get_cached_path(alias_info))
    if source == str(cached):
        return "" if _readable(cached) == "ok" else _readable(cached)  # source unknown
    cached_state = _readable(cached)
    if cached_state != "ok":
        return cached_state
    if not _is_url(source):
        try:
            same = _read_regular(source) == _read_regular(cached)
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
            return "missing"
        except OSError:
            return "unreadable"  # it may come back, so clean must not remove it
        return "up to date" if same else "changed"
    if not check_url:
        return ""
    try:
        response = requests.get(source, timeout=timeout, stream=True,
                                allow_redirects=follow_redirects)
        if response.is_redirect:
            response.close()
            return "unreachable"
        response.raise_for_status()
        text = _download_text(response, deadline)
    except requests.RequestException:
        return "unreachable"
    try:
        same = text.encode("utf-8") == _read_regular(cached)
    except OSError:
        return "unreadable"
    return "up to date" if same else "changed"


def _download_text(response, deadline: float | None) -> str:
    """
    A streamed response's body as text, stopping at the deadline: the
    request's timeout limits each wait, not the whole download, so a server
    that keeps sending could otherwise hold up the command the scan rides on.
    Decoded as requests does for a page that names its charset; utf-8
    otherwise.
    """
    chunks = []
    try:
        for chunk in response.iter_content(64 * 1024):
            if deadline is not None and time.monotonic() > deadline:
                raise requests.Timeout("the download ran past the scan's budget")
            chunks.append(chunk)
    finally:
        response.close()
    return b"".join(chunks).decode(response.encoding or "utf-8", "replace")


def _open_regular(path):
    """
    Open a file to read, without waiting, only if it is a regular file.
    A named pipe in place of an alias's file would otherwise hang list,
    clean and the check before running an alias, waiting for a writer.

    Raises:
        IsADirectoryError: for a folder, which counts as missing.
        OSError: for anything else that isn't a regular file.
    """
    if xts_platform.IS_WINDOWS and os.path.isdir(path):  # os.open refuses a folder there
        raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), str(path))
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    try:
        mode = os.fstat(fd).st_mode
        if stat.S_ISDIR(mode):
            raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), str(path))
        if not stat.S_ISREG(mode):
            raise OSError(errno.EINVAL, "not a regular file", str(path))
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def _read_regular(path) -> bytes:
    """The bytes of a regular file; see _open_regular."""
    with _open_regular(path) as f:
        return f.read()


def _readable(path: Path) -> str:
    """Return 'ok', 'missing' or 'unreadable' for a cached copy."""
    try:
        with _open_regular(path):
            return "ok"
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return "missing"
    except OSError:
        return "unreadable"


def list_aliases(check_urls: bool = False) -> None:
    """
    Print every alias and its source, marking the ones that need attention.
    With check_urls (`alias list --check`) it also fetches each URL source
    and everything listed under `sources:`, and runs each alias's own
    `check` command: the user asked for that, so it is the one place xts
    does.
    """
    aliases = load_aliases()
    if not aliases:
        utils.warning('No aliases added')
    shared = {}
    for entry in aliases.values():
        path = os.path.realpath(os.path.expanduser(_get_cached_path(entry)))
        shared.setdefault(path, set()).add(_get_source(entry))
    # names, paths, URLs and check output are text, not Rich markup
    for k, v in sorted(aliases.items()):
        state = alias_state(v, check_urls)
        if state == "up to date" and not check_urls:
            state = ""
        mark = f" [bold]({state})[/bold]" if state else ""
        utils.info(f"[bold]{escape(k)}[/bold]{mark} [default]->[/default] {escape(_get_source(v))}")
        if check_urls:
            path = os.path.realpath(os.path.expanduser(_get_cached_path(v)))
            if len(shared[path]) > 1 and any(_is_url(source) for source in shared[path]):
                utils.info(f"  Ambiguous shared cache; run xts alias refresh {escape(k)}")
                continue
            for url, source_state in sources_state(k, v).items():
                utils.info(f"  {escape(url)} ({source_state})")
            for line in run_alias_check(k, v):
                utils.info(f"  {escape(line)}")


# The normal XTS runner in a child process, using a captured config.
# `python -c` puts the working folder first on sys.path; the installed xts
# does not, so drop it, or an xts_core folder there would be imported.
# (Not -I: that also hides a `pip install --user` xts.)
_RUN_CHECK = ("import sys\n"
              "if sys.path and sys.path[0] == '':\n"
              "    del sys.path[0]\n"
              "from xts_core.xts import main\n"
              "main()\n")


def run_alias_check(name: str, alias_info) -> list[str]:
    """
    Run an alias's own top-level `check` command, exactly as
    `xts <name> check` runs it, for `xts alias list --check`.

    An .xts file may define a top-level `check` command that prints one line
    for each thing that needs updating and nothing when all is current.
    xts never runs it on its own: only `alias list --check` and
    `xts <name> check` do.

    Returns:
        list[str]: The lines it printed; none when it has no check, or the
        check failed, timed out, printed text that isn't UTF-8 or could
        not run.
    """
    try:
        with alias_lock():
            if not _same_alias(load_aliases().get(name), alias_info):
                return []
            text = _read_regular(_get_cached_path(alias_info))
    except OSError:
        return []
    try:
        data = yaml.safe_load(text.decode("utf-8", "replace"))
    except (yaml.YAMLError, ValueError):
        return []
    section = data.get("check") if isinstance(data, dict) else None
    if not isinstance(section, dict) or "command" not in section:
        return []
    try:
        fd, snapshot = tempfile.mkstemp(suffix=".xts")
    except OSError:
        return []
    try:
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(text)
            return _run_check_snapshot(name, snapshot)
        except OSError:
            return []
    finally:
        with contextlib.suppress(OSError):
            os.unlink(snapshot)


def _run_check_snapshot(name: str, snapshot: str) -> list[str]:
    env = dict(os.environ, XTS_NO_UPDATE_CHECK="1")
    prefix = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-c", _RUN_CHECK]
    try:
        with xts_platform.group(
                [*prefix, "--_xts-check-snapshot", name, snapshot],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                env=env) as (proc, stop):
            try:
                out, _ = proc.communicate(timeout=CHECK_TIMEOUT)
            except subprocess.TimeoutExpired:
                # A command with a timeout of its own runs in a process group that
                # yaml_runner supervises: interrupt xts first, so yaml_runner stops
                # that group, then stop everything left in the check's own group.
                stop(CHECK_STOP_GRACE)
                # Something it started in a session of its own may still hold the
                # pipe open, so don't read it to the end: close it and reap the child.
                with contextlib.suppress(OSError):
                    proc.stdout.close()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=5)
                return []
    except OSError:
        return []
    if proc.returncode != 0:
        return []
    try:
        text = out.decode("utf-8")
    except UnicodeDecodeError:
        return []
    # yaml_runner passes output on as text, turning bytes that aren't UTF-8
    # into U+FFFD, so that marks output that wasn't text
    if "\ufffd" in text:
        return []
    return [line.strip() for line in text.splitlines() if line.strip()]


def updates_needed(budget: float = SCAN_BUDGET) -> list[str]:
    """
    What the daily scan reports: each alias whose own file differs from its
    URL or path. It runs no code from any alias and fetches nothing but the
    URL each alias was added from. It stops after `budget` seconds, so a
    slow or offline network can't hold up the command it rides on.
    """
    deadline = time.monotonic() + budget
    lines = []
    for name, info in sorted(load_aliases().items()):
        left = deadline - time.monotonic()
        if left <= 0:
            break
        timeout = min(URL_TIMEOUT, left)
        if _is_url(_get_source(info)):
            state = _bounded_url_state(info, timeout)
        else:
            state = alias_state(info)
        if state == "changed":
            lines.append(f"{name}: its file has changed. Run: xts alias refresh {name}")
    return lines


def _bounded_url_state(info, timeout: float) -> str:
    """Run a URL comparison in a child that cannot outlive its deadline."""
    deadline = time.monotonic() + timeout
    prefix = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-c", _RUN_CHECK]
    try:
        proc = subprocess.Popen(
            [*prefix, "--_xts-url-state", str(timeout)],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.PIPE)
    except OSError:
        return "unreachable"
    try:
        payload = {"source": _get_source(info), "cached_path": _get_cached_path(info)}
        out, _ = proc.communicate(input=json.dumps(payload).encode("utf-8"),
                                  timeout=max(0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        return "unreachable"
    return out.decode("utf-8", "replace").strip() if proc.returncode == 0 else "unreachable"


def _update_check_path() -> str:
    """When the update check last ran; beside the alias file, so it moves with it."""
    return os.path.join(os.path.dirname(ALIAS_FILE), "update_check.json")


def _claim_daily_scan(now: float) -> bool:
    """
    True when the daily scan is due, recording that it ran. The stamp is
    read and written under a lock, so of two xts commands started together
    only one scans; a busy lock means another is scanning.
    """
    check_file = _update_check_path()
    os.makedirs(os.path.dirname(check_file), exist_ok=True)
    with open(check_file + ".lock", "a") as handle:
        try:
            xts_platform.lock(handle, wait=False)
        except OSError:
            return False
        try:
            try:
                with open(check_file, encoding="utf-8") as f:
                    last = json.load(f).get("time", 0)
            except (OSError, ValueError, AttributeError):
                last = 0
            if not isinstance(last, (int, float)) or isinstance(last, bool):
                last = 0  # a stamp xts can't read counts as a missed check
            if 0 <= now - last < CHECK_INTERVAL:
                return False
            with open(check_file, "w", encoding="utf-8") as f:
                json.dump({"time": now}, f)
            return True
        finally:
            xts_platform.unlock(handle)


def update_notice(now: float | None = None) -> None:
    """
    Once a day, print on stderr each alias whose file has changed.

    Never raises and never writes to stdout, so it cannot change a command's
    output or exit code. XTS_NO_UPDATE_CHECK=1 turns it off.
    """
    if os.getenv("XTS_NO_UPDATE_CHECK") or os.getenv("_XTS_COMPLETE"):
        return
    if sys.stderr is None:  # started with stderr closed: print() would use stdout
        return
    try:
        # recorded before the scan, so a slow or failing one runs once a day, not every command
        if not _claim_daily_scan(time.time() if now is None else now):
            return
        lines = updates_needed()
    except Exception as e:  # the notice must never break the command it rides on
        if os.getenv("XTS_DEBUG"):
            utils.stderr_notice(f"xts: update check failed: {e}")
        return
    if lines:
        utils.stderr_notice("xts: updates available (checked once a day; xts alias list --check shows more):")
        for line in lines:
            utils.stderr_notice(f"  {line}")


def clean_aliases(assume_yes: bool = False) -> int:
    """
    Remove the aliases whose local source or cached file is missing.

    Returns:
        int: 0 when nothing is left to clean, 1 when the user said no.
    """
    missing = {name: info for name, info in sorted(load_aliases().items())
               if alias_state(info) == "missing"}
    if not missing:
        print("No aliases to clean")
        return 0
    print("These aliases have a missing file:")
    for name, info in missing.items():
        print(f"  {name} -> {_get_source(info)}")
    if not assume_yes:
        try:
            answer = input("Remove them? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing removed. Use --yes to remove them without asking.")
            return 1
    # Only what was shown, and only if it is still as shown: the file may
    # have come back, or the name been added again, while xts waited.
    # Under the alias lock, so nothing can add the name again between the
    # recheck and the removal.
    with alias_lock():
        current = load_aliases()
        for name, info in missing.items():
            entry = current.get(name)
            if (_same_alias(entry, info) and alias_state(entry) == "missing"
                    and remove_alias(name, expected=entry)):
                print(f"Removed alias: {name}")
    return 0


def remove_alias(name: str, expected=None) -> bool:
    """
    Remove an alias if it exists.

    Args:
        name (str): The alias to remove.
        expected: When given, remove it only if its entry is still this one.
    """
    with alias_lock():
        aliases = load_aliases()
        if name not in aliases or (expected is not None and aliases[name] != expected):
            return False
        alias_info = aliases[name]
        cached_path = _get_cached_path(alias_info)
        del aliases[name]
        save_aliases(aliases)

        # Two names for the same file share one cached copy, perhaps
        # spelt differently, so compare where the paths lead. Decided
        # under the lock, which add and refresh also hold to install a copy.
        target_path = os.path.realpath(os.path.expanduser(cached_path))
        if any(os.path.realpath(os.path.expanduser(_get_cached_path(other))) == target_path
               for other in aliases.values()):
            return True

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


def resolve_alias_to_xts_path(alias_name: str, aliases: dict | None = None) -> str | None:
    """
    Resolve an alias name to a local .xts file path.

    Args:
        alias_name (str): Alias name to resolve.
        aliases (dict): The registry already read by the caller, so it
            sees the same entry; read afresh when not given.

    Returns:
        str | None: Local path if found, else None.
    """
    if aliases is None:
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
        alias_name = name or _default_name_from_url(input_value)
        check_alias_name(alias_name)
        staged, cached = fetch_url_to_cache(input_value)
        add_alias(alias_name, cached, input_value, staged)  # source is the URL
        added.append((alias_name, cached))
        return added

    p = Path(input_value).expanduser()

    # File case
    if p.is_file():
        alias_name = name or _default_name_from_file(p)
        check_alias_name(alias_name)
        staged, cached = cache_local_file_to_cache(p)
        source = str(p.resolve())  # source is the resolved file path
        add_alias(alias_name, cached, source, staged)
        added.append((alias_name, cached))
        return added

    # Directory case
    if p.is_dir():
        single = _module_file(p, name)
        if single is not None:
            alias_name = name or _default_name_from_file(single)
            check_alias_name(alias_name)
            staged, cached = cache_local_file_to_cache(single)
            add_alias(alias_name, cached, str(single.resolve()), staged)
            added.append((alias_name, cached))
            return added

        xts_files = sorted(p.glob("*.xts")) or sorted((p / "xts").glob("*.xts"))
        if not xts_files:
            raise FileNotFoundError(f"No .xts files found in directory: {p} (or its xts/ folder)")

        # Path('.').name is empty, so name the folder from its full path.
        prefix = name or p.resolve().name

        # Check every file first, so a refused file adds none of them.
        for f in xts_files:
            check_compatible_text(f.read_text(encoding="utf-8", errors="replace"), str(f.resolve()))
            _check_file(f)

        for f in xts_files:
            base = _default_name_from_file(f)
            alias_name = f"{prefix}/{base}"
            staged, cached = cache_local_file_to_cache(f)
            source = str(f.resolve())  # source is the resolved file path
            add_alias(alias_name, cached, source, staged)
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
        staged, cached = fetch_url_to_cache(source)
        add_alias(alias_name, cached, source, staged, expected=alias_info)
        return (alias_name, cached)
    else:
        # Re-copy from local file
        p = Path(source).expanduser()
        if not p.is_file():
            raise FileNotFoundError(f"Source file not found: {source}")
        staged, cached = cache_local_file_to_cache(p)
        add_alias(alias_name, cached, source, staged, expected=alias_info)
        return (alias_name, cached)

def setup_alias_parser(parser:XTSArgumentParser):
    subparsers = parser.add_subparsers(dest='alias_action')
    list_parser = subparsers.add_parser('list',
                                        help='List all aliases, marking changed and missing files.')
    list_parser.add_argument('--check',
                             action='store_true',
                             help="Also check aliases added from a URL, and run each alias's check command.")
    clean_parser = subparsers.add_parser('clean', help='Remove aliases whose file is missing.')
    clean_parser.add_argument('--yes',
                              action='store_true',
                              help='Remove them without asking.')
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
    refresh_parser.add_argument('--yes', '-y',
                                action='store_true',
                                help="Run the file's on_add command without asking.")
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
    add_parser.add_argument('--yes', '-y',
                            action='store_true',
                            help="Run the file's on_add command without asking.")

def run_alias_builtin(alias_parser, on_add=None) -> int:
    """
    Built-in alias CLI.

    Supported:
      xts alias list [--check]
      xts alias clean [--yes]
      xts alias help
      xts alias remove <name>
      xts alias refresh <name> [--yes]
      xts alias add <path|url|dir> [--name <name>] [--yes]
      xts alias add <name> <path|url|dir> [--yes]

    Notes:
    - A directory holding one .xts file (in it or its xts/ folder), or
      <name>.xts there, adds that file as <name>; otherwise every *.xts
      file is added as <prefix>/<file>.
    - After add or refresh, on_add(name, cached_path, yes) runs the file's
      on_add command; its exit code becomes the result.
    """
    if len(sys.argv) < 3:
        alias_parser.print_help()
        raise SystemExit(0)
    args_dict = vars(alias_parser.parse_args(sys.argv[2:]))
    action = args_dict.get('alias_action')
    match action:
        case 'list':
            list_aliases(args_dict.get('check', False))
            return 0

        case 'clean':
            return clean_aliases(args_dict.get('yes', False))
    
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
            except (ValueError, FileNotFoundError) as e:
                utils.error(str(e))
                return 2
            except Exception as e:
                utils.error(f"Failed to refresh alias: {str(e)}")
                return 2
            return on_add(name, cached_path, args_dict.get('yes')) if on_add else 0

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
                sys.stderr.write(f"error: {e}\n")
                return 2
            except Exception as e:
                utils.error(f"Failed to add alias: {str(e)}")
                return 2
    
            for k, v in added:
                print(f"{k} -> {v}")
            result = 0
            if on_add:
                for k, v in added:
                    result = on_add(k, v, args_dict.get('yes')) or result
            return result
