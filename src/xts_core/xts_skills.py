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

"""
Agent skills installed by xts, and whether they need updating.

Skills are opt-in: nothing is installed until the user runs
`xts skills install <list>`. A list is a plain file, local or a URL, one
skill per line:

    # name     repo                 ref        folder
    xts        rdkcentral/xts_core  develop    skills/xts

Each installed copy holds a `.source` file, `repo ref folder commit`, which
is how xts knows what it installed and whether the ref has moved since.
Skills go into ~/.agents/skills (read by Copilot and other agents) and into
~/.claude/skills where Claude Code is set up.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests
from rich.console import Console
from rich.table import Table

try:
    from . import utils
except ImportError:
    from xts_core import utils

CHECK_INTERVAL = 24 * 60 * 60
GIT_TIMEOUT = 10
SHA = re.compile(r'^[0-9a-f]{40}$')


def _home() -> Path:
    return Path.home()


def _state_dir() -> Path:
    return _home() / '.xts' / 'skills'


def targets() -> list[Path]:
    """Folders skills are installed into."""
    found = [_home() / '.agents' / 'skills']
    if (_home() / '.claude').is_dir():
        found.append(_home() / '.claude' / 'skills')
    return found


def _old_targets() -> list[Path]:
    """Folders earlier installers wrote to, which now hold duplicates."""
    return [_home() / '.copilot' / 'skills']


def repo_url(repo: str) -> str:
    """`owner/repo` means GitHub; anything else is used as given."""
    if re.match(r'^[\w.-]+/[\w.-]+$', repo) and not Path(repo).exists():
        return f'https://github.com/{repo}.git'
    return repo


def read_list(source: str) -> list[dict]:
    """Read a skills list from a file or URL."""
    if utils.is_url(source):
        response = requests.get(source, timeout=GIT_TIMEOUT)
        response.raise_for_status()
        text = response.text
    else:
        text = Path(source).expanduser().read_text(encoding='utf-8')
    skills = []
    for line in text.splitlines():
        fields = line.split('#', 1)[0].split()
        if not fields:
            continue
        if len(fields) != 4:
            raise ValueError(f'expected "name repo ref folder": {line.strip()}')
        name, repo, ref, folder = fields
        skills.append({'name': name, 'repo': repo, 'ref': ref, 'folder': folder})
    return skills


def _load_lists() -> list[str]:
    path = _state_dir() / 'lists.json'
    if path.exists():
        return json.loads(path.read_text(encoding='utf-8'))
    return []


def _remember_list(source: str):
    lists = _load_lists()
    if source not in lists:
        lists.append(source)
        _state_dir().mkdir(parents=True, exist_ok=True)
        (_state_dir() / 'lists.json').write_text(json.dumps(lists, indent=2), encoding='utf-8')


def read_source(skill_dir: Path) -> dict | None:
    """What xts recorded when it installed this copy, or None if xts didn't."""
    source = skill_dir / '.source'
    if not source.is_file():
        return None
    fields = source.read_text(encoding='utf-8').split()
    if len(fields) < 3:
        return None
    return {'repo': fields[0], 'ref': fields[1], 'folder': fields[2],
            'commit': fields[3] if len(fields) > 3 else None}


def installed() -> dict[str, dict[Path, dict]]:
    """Every copy xts installed: {name: {folder: source}}."""
    found: dict[str, dict[Path, dict]] = {}
    for folder in targets() + _old_targets():
        if not folder.is_dir():
            continue
        for skill_dir in sorted(folder.iterdir()):
            source = read_source(skill_dir)
            if source:
                found.setdefault(skill_dir.name, {})[folder] = source
    return found


def remote_commit(repo: str, ref: str) -> str | None:
    """The commit `ref` points at now, or None when it can't be reached."""
    if SHA.match(ref):
        return ref
    try:
        result = subprocess.run(['git', 'ls-remote', repo_url(repo), ref],
                                capture_output=True, text=True, timeout=GIT_TIMEOUT,
                                env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    refs = dict(reversed(line.split('\t', 1)) for line in result.stdout.splitlines() if '\t' in line)
    for name in (f'refs/tags/{ref}^{{}}', f'refs/tags/{ref}', f'refs/heads/{ref}'):
        if name in refs:
            return refs[name]
    return None


def status(name: str, copies: dict[Path, dict], wanted: dict | None, remote: bool = True) -> str:
    """One word on where a skill stands, with detail after it.

    ok, moved, missing, ref changed, duplicate, unreachable, not installed.
    """
    if not copies:
        return 'not installed'
    current = [folder for folder in targets() if folder in copies]
    old = [folder for folder in copies if folder not in targets()]
    gaps = [folder for folder in targets() if folder not in copies]
    if gaps:
        return 'missing from ' + ', '.join(_tilde(folder) for folder in gaps)
    if old:
        return 'duplicate in ' + ', '.join(_tilde(folder) for folder in old)
    source = copies[current[0]]
    if wanted and wanted['ref'] != source['ref']:
        return f"ref changed {source['ref']} → {wanted['ref']}"
    if not remote:
        return 'ok'
    now = remote_commit(source['repo'], source['ref'])
    if now is None:
        return f"unreachable {source['repo']}@{source['ref']}"
    if source['commit'] != now:
        return f"moved {(source['commit'] or 'unknown')[:7]} → {now[:7]}"
    return 'ok'


def _needs_update(state: str) -> bool:
    return not (state == 'ok' or state == 'not installed' or state.startswith('unreachable'))


def _tilde(path: Path) -> str:
    try:
        return '~/' + str(path.relative_to(_home()))
    except ValueError:
        return str(path)


def _catalogue() -> dict[str, dict]:
    """Every skill on the lists the user installed from; unreachable lists are skipped."""
    skills = {}
    for source in _load_lists():
        try:
            for skill in read_list(source):
                skills.setdefault(skill['name'], skill)
        except (OSError, ValueError, requests.RequestException) as e:
            utils.warning(f'Could not read skills list {source}: {e}')
    return skills


def install(skill: dict) -> str:
    """Install one skill into every target, recording the commit it came from."""
    with tempfile.TemporaryDirectory() as tmp:
        checkout = Path(tmp) / 'repo'
        result = subprocess.run(['git', 'clone', '-q', '--depth', '1', '--branch', skill['ref'],
                                 repo_url(skill['repo']), str(checkout)],
                                capture_output=True, text=True,
                                env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
        if result.returncode != 0:
            raise RuntimeError(f"could not fetch {skill['repo']}@{skill['ref']}: {result.stderr.strip()}")
        commit = subprocess.run(['git', '-C', str(checkout), 'rev-parse', 'HEAD'],
                                capture_output=True, text=True, check=True).stdout.strip()
        folder = checkout / skill['folder']
        if not (folder / 'SKILL.md').is_file():
            raise RuntimeError(f"no SKILL.md at {skill['repo']}@{skill['ref']} {skill['folder']}")
        for target in targets():
            dest = target / skill['name']
            shutil.rmtree(dest, ignore_errors=True)
            target.mkdir(parents=True, exist_ok=True)
            shutil.copytree(folder, dest, ignore=shutil.ignore_patterns('.git'))
            (dest / '.source').write_text(
                f"{skill['repo']} {skill['ref']} {skill['folder']} {commit}\n", encoding='utf-8')
    for old in _old_targets():
        if read_source(old / skill['name']):
            shutil.rmtree(old / skill['name'])
    _clear_check()
    return commit


def remove(name: str) -> list[Path]:
    """Remove every copy of a skill that xts installed."""
    removed = []
    for folder in targets() + _old_targets():
        if read_source(folder / name):
            shutil.rmtree(folder / name)
            removed.append(folder / name)
    _clear_check()
    return removed


def _pick(names: list[str]) -> dict[str, str | None]:
    """`name` or `name@ref` arguments as {name: ref or None}."""
    picked = {}
    for item in names:
        name, _, ref = item.partition('@')
        picked[name] = ref or None
    return picked


def cmd_install(source: str, names: list[str]) -> int:
    try:
        skills = read_list(source)
    except (OSError, ValueError, requests.RequestException) as e:
        utils.error(f'Could not read skills list {source}: {e}')
    picked = _pick(names)
    unknown = set(picked) - {skill['name'] for skill in skills}
    if unknown:
        utils.error(f"Not on the list: {', '.join(sorted(unknown))}")
    _remember_list(source)
    failed = 0
    for skill in skills:
        if picked and skill['name'] not in picked:
            continue
        if picked.get(skill['name']):
            skill = {**skill, 'ref': picked[skill['name']]}
        try:
            commit = install(skill)
            print(f"installed {skill['name']} from {skill['repo']}@{skill['ref']} ({commit[:7]}) "
                  f"into {', '.join(_tilde(t) for t in targets())}")
        except RuntimeError as e:
            utils.warning(f"{skill['name']}: {e}")
            failed += 1
    return 1 if failed else 0


def cmd_list() -> int:
    copies = installed()
    catalogue = _catalogue()
    if not copies and not catalogue:
        print('No skills installed. Install from a list with: xts skills install <list>')
        return 0
    table = Table('skill', 'ref', 'status')
    stale = []
    for name in sorted(set(copies) | set(catalogue)):
        state = status(name, copies.get(name, {}), catalogue.get(name))
        source = next(iter(copies.get(name, {}).values()), None) or catalogue[name]
        table.add_row(name, source['ref'], state)
        if _needs_update(state):
            stale.append(name)
    Console().print(table)
    _save_check(stale)
    if stale:
        print(f"Run: xts skills update  ({', '.join(stale)})")
    return 0


def cmd_update(names: list[str]) -> int:
    copies = installed()
    catalogue = _catalogue()
    picked = _pick(names)
    failed = 0
    updated = 0
    for name in sorted(picked or copies):
        if name not in copies and name not in catalogue:
            utils.warning(f'{name}: not installed and not on any list')
            failed += 1
            continue
        if not picked and not _needs_update(status(name, copies[name], catalogue.get(name))):
            continue
        source = catalogue.get(name) or {'name': name, **next(iter(copies[name].values()))}
        skill = {'name': name, 'repo': source['repo'], 'ref': picked.get(name) or source['ref'],
                 'folder': source['folder']}
        try:
            commit = install(skill)
            print(f"updated {name} to {skill['repo']}@{skill['ref']} ({commit[:7]})")
            updated += 1
        except RuntimeError as e:
            utils.warning(f'{name}: {e}')
            failed += 1
    if not updated and not failed:
        print('All skills are up to date.')
    return 1 if failed else 0


def cmd_remove(names: list[str]) -> int:
    copies = installed()
    for name in names or sorted(copies):
        removed = remove(name)
        if removed:
            print(f"removed {name} from {', '.join(_tilde(p.parent) for p in removed)}")
        else:
            utils.warning(f'{name}: not installed by xts')
    return 0


def _check_file() -> Path:
    return _state_dir() / 'check.json'


def _save_check(stale: list[str]):
    _state_dir().mkdir(parents=True, exist_ok=True)
    _check_file().write_text(json.dumps({'time': time.time(), 'stale': stale}), encoding='utf-8')


def _clear_check():
    _check_file().unlink(missing_ok=True)


def stale_skills(now: float | None = None) -> list[str]:
    """Installed skills that need updating.

    Local problems (a missing copy, a duplicate, a changed ref) are found on
    every call; whether a ref has moved upstream is asked of the remote at
    most once a day and cached in between.
    """
    copies = installed()
    if not copies:
        return []
    now = time.time() if now is None else now
    catalogue = _catalogue_cached()
    local = [name for name in copies
             if _needs_update(status(name, copies[name], catalogue.get(name), remote=False))]
    try:
        cached = json.loads(_check_file().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        cached = None
    if cached is None or now - cached.get('time', 0) >= CHECK_INTERVAL:
        moved = [name for name in copies if name not in local
                 and _needs_update(status(name, copies[name], catalogue.get(name)))]
        _save_check(moved)
    else:
        moved = [name for name in cached.get('stale', []) if name in copies and name not in local]
    return sorted(set(local) | set(moved))


def _catalogue_cached() -> dict[str, dict]:
    """Local lists only: the notice never waits on a list URL."""
    skills = {}
    for source in _load_lists():
        if utils.is_url(source):
            continue
        try:
            for skill in read_list(source):
                skills.setdefault(skill['name'], skill)
        except (OSError, ValueError):
            pass
    return skills


def notice():
    """Print one line on stderr when installed skills need updating.

    Never raises and never touches stdout, so it can't change a command's
    output or exit code. XTS_NO_SKILL_CHECK=1 turns it off.
    """
    if os.getenv('XTS_NO_SKILL_CHECK'):
        return
    try:
        stale = stale_skills()
    except Exception as e:  # the notice must never break the command it rides on
        utils.debug(f'skills check failed: {e}')
        return
    if stale:
        Console(stderr=True).print(
            f"[dark_orange]xts: skills need updating: {', '.join(stale)}. "
            f"Run: xts skills update[/dark_orange]", highlight=False)


def setup_skills_parser(parser):
    subparsers = parser.add_subparsers(dest='skills_action')
    install_parser = subparsers.add_parser('install', help='Install skills from a list (file or URL).')
    install_parser.add_argument('list', metavar='LIST', help='Skills list: a file or URL.')
    install_parser.add_argument('names', nargs='*', metavar='NAME[@REF]',
                                help='Only these skills, optionally at another tag or branch.')
    subparsers.add_parser('list', help='Show installed skills and whether they need updating.')
    update_parser = subparsers.add_parser('update', help='Update skills that have moved or are missing.')
    update_parser.add_argument('names', nargs='*', metavar='NAME[@REF]',
                               help='Update these skills even if current, optionally to another ref.')
    remove_parser = subparsers.add_parser('remove', aliases=['rm'], help='Remove skills xts installed.')
    remove_parser.add_argument('names', nargs='*', metavar='NAME', help='Skills to remove; all if none.')


def run_skills_builtin(skills_parser) -> int:
    """Built-in skills CLI: xts skills install|list|update|remove."""
    if len(sys.argv) < 3:
        skills_parser.print_help()
        return 0
    args = vars(skills_parser.parse_args(sys.argv[2:]))
    match args.get('skills_action'):
        case 'install':
            return cmd_install(args['list'], args['names'])
        case 'list':
            return cmd_list()
        case 'update':
            return cmd_update(args['names'])
        case 'remove' | 'rm':
            return cmd_remove(args['names'])
    skills_parser.print_help()
    return 0
