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
"""What xts does differently on Windows, and alike on every system."""

import os
import subprocess
import sys
import time

import pytest

from xts_core import xts_platform

HOLD = ("import sys\nfrom xts_core import xts_platform\nhandle = open(sys.argv[1], 'a')\n"
        "xts_platform.lock(handle)\nprint('held', flush=True)\nsys.stdin.read()\n"
        "xts_platform.unlock(handle)\n")


@pytest.fixture
def held(tmp_path):
    """A lock file that another process holds; close its stdin to let go."""
    path = tmp_path / "lock"
    with subprocess.Popen([sys.executable, "-c", HOLD, str(path)], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as holder:
        assert holder.stdout.readline().strip() == b"held"
        yield path, holder
        holder.stdin.close()


def test_a_lock_another_process_holds_is_refused_without_waiting(held):
    with open(held[0], "a") as handle, pytest.raises(OSError):
        xts_platform.lock(handle, wait=False)


def test_a_lock_is_waited_for_until_the_other_process_lets_go(held):
    path, holder = held
    holder.stdin.close()
    with open(path, "a") as handle:
        xts_platform.lock(handle)
        xts_platform.unlock(handle)


def test_a_lock_can_be_taken_again_once_let_go(tmp_path):
    for _ in range(2):
        with open(tmp_path / "lock", "a") as handle:
            xts_platform.lock(handle, wait=False)
            xts_platform.unlock(handle)


@pytest.mark.parametrize("parent", ["run", "Popen"], ids=["parent stays", "parent has gone"])
def test_stopping_a_process_stops_what_it_started(tmp_path, parent):
    ticks = tmp_path / "ticks"
    tick = (f"import time\nwhile True:\n    open({str(ticks)!r}, 'a').write('x')\n"
            "    time.sleep(0.1)\n")
    middle = f"import subprocess, sys\nsubprocess.{parent}([sys.executable, '-c', {tick!r}])\n"
    start = (f"import subprocess, sys, time\nsubprocess.run([sys.executable, '-c', {middle!r}])\n"
             "time.sleep(60)\n")
    with xts_platform.group([sys.executable, "-c", start], stderr=subprocess.DEVNULL) as (proc, stop):
        for _ in range(100):
            if ticks.exists():
                break
            time.sleep(0.1)
        time.sleep(0.5)
        stop(2)
        proc.wait(timeout=5)
        time.sleep(0.5)
        size = os.path.getsize(ticks)
        time.sleep(0.5)
        assert size > 0 and os.path.getsize(ticks) == size
