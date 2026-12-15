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

"""Turns on tab completion for bash."""

import os
from importlib import resources
from pathlib import Path

# bash-completion reads a command's file from the user's folder by itself.
BASH_COMPLETION = Path("/usr/share/bash-completion/bash_completion")


def enable_completion() -> bool:
    """Install the bash completion file if the user does not have one.

    An existing file is never changed, so an empty one keeps completion off.

    Returns:
        bool: True only when the file was installed by this call.
    """
    if os.path.basename(os.getenv("SHELL", "")) != "bash" or not BASH_COMPLETION.exists():
        return False
    data_home = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    target = data_home / "bash-completion" / "completions" / "xts"
    if target.exists():
        return False
    script = resources.files("xts_core").joinpath("data/xts_bash_completion.sh")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(script.read_text(encoding="utf-8"), encoding="utf-8")
    except OSError:
        return False
    return True
