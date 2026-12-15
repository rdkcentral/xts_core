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

import datetime
import importlib_resources
import os
from pathlib import Path
import platform
import subprocess
import tempfile
import xts_core
from rich.markup import escape

from .utils import info, error, warning

SCRIPT_PATH = Path(__file__).absolute()
SCRIPT_DIR = Path(os.path.dirname(SCRIPT_PATH))

def main():
    if 'Linux' in platform.platform():
        _linux_install()
    else:
        error('Unfortunately XTS does not currently support your OS')

def _linux_install():
    user_home = Path('.').home()
    try:
        info(f'Tab completion for bash installed: {install_completion(user_home)}')
    except OSError as exc:
        warning(f'Could not install tab completion: {exc}')
    xts_dir = user_home.joinpath(Path('.xts'))
    bin_dir = xts_dir.joinpath(Path('bin'))
    log_dir = xts_dir.joinpath(Path('logs'))
    tmp_dir = tempfile.TemporaryDirectory()
    tmp_dir_path = Path(tmp_dir.name)
    info(f'Created temporary workspace: {tmp_dir_path}')
    os.makedirs(bin_dir, exist_ok=True)
    os.makedirs(log_dir, exist_ok=True)
    result = subprocess.run(['pyinstaller',
                    '--onefile',
                    f'{SCRIPT_DIR}/xts.py',
                    '--name',
                    'xts',
                    '--distpath',
                    f'{bin_dir}',
                    '--collect-all',
                    'xts_core',
                    '--workpath',
                    f'{tmp_dir_path}',
                    '--specpath',
                    f'{tmp_dir_path}'
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True)
    info(f'Cleaning up temporary workspace: {tmp_dir_path}')
    try:
        tmp_dir.cleanup()
    except:
        warning(f'Could not cleanup temporary workspace: {tmp_dir_path}')
    log_file = log_dir.joinpath(f'build_{datetime.datetime.now()}.log')
    with open(log_file,'w+') as f:
        f.write(result.stdout)
    if result.returncode != 0:
        error('Something went wrong trying to install xts\n'+
                f'Please check the log for more info: {escape(str(log_file))}\n' + 
                'Raise an issue on xts_core for more help:\n'+
                'https://github.com/rdkcentral/xts_core/issues/new?template=01-bugs.yml')
    else:
        shell = os.path.basename(os.environ.get('SHELL',''))
        match shell:
            case 'bash':
                _install_bash(user_home)
                info('XTS has been installed successfully.\n')
            case _:
                warning('XTS has been installed successfully, but we could not automatically add xts to your PATH.\n' +
                        'Please add the following line to your shell config file:\n' +
                        f'export PATH="{user_home.joinpath(Path(".xts/bin"))}:$PATH"\n')

def _install_bash(user_home: Path):
    rc_file = ''
    if (bashrc := user_home.joinpath(Path('.bashrc'))).exists():
         rc_file = bashrc
    elif (bash_profile := user_home.joinpath(Path('.bash_profile'))).exists():
         rc_file = bash_profile
    else:
        warning('Could not find .bashrc or .bash_profile to add xts to PATH. Please add the following line to your shell config file:\n' +
                f'export PATH="{user_home.joinpath(Path(".xts/bin"))}:$PATH"\n')
        return
    rc_content = rc_file.read_text(encoding='utf-8')
    if '# XTS PATH' not in rc_content:
        with open(rc_file, 'a', encoding='utf-8') as f:
            f.write('\n# XTS PATH\n')
            f.write(f'export PATH="{user_home.joinpath(Path(".xts/bin"))}:$PATH"\n')

def install_completion(user_home: Path | None = None) -> Path:
    """Install bash tab completion where every bash-completion version finds it.

    Installs made with pip or uv already carry the file, but a tool's own
    folder is only searched by bash-completion 2.12 and later.

    Returns:
        Path: The file written.
    """
    user_home = user_home or Path.home()
    data_home = Path(os.getenv('XDG_DATA_HOME') or user_home / '.local' / 'share')
    target = data_home / 'bash-completion' / 'completions' / 'xts'
    script = importlib_resources.files(xts_core).joinpath('data/bash-completion/xts').read_text(encoding='utf-8')
    # Earlier versions sourced this copy from .bashrc: keep it current.
    old_copy = user_home / '.bash_completion.d' / 'xts_bash_completion.sh'
    for path in (target, old_copy) if old_copy.exists() else (target,):
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False, encoding='utf-8') as tmp:
            tmp.write(script)
        os.replace(tmp.name, path)
    return target


if __name__ == '__main__':
    main()