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
"""What differs between Windows and the other systems."""

import contextlib
import os
import shutil
import signal
import subprocess
import sys
import time

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    import msvcrt
else:
    import fcntl

#: Seconds between tries for a lock on Windows, whose own wait gives up after ten.
_LOCK_POLL = 0.05


def lock(handle, wait: bool = True) -> None:
    """Lock an open file for this process.

    Raises:
        OSError: Without ``wait``, when another process holds the lock.
    """
    if not IS_WINDOWS:
        fcntl.flock(handle, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        return
    while True:
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return
        except OSError:
            if not wait:
                raise
            time.sleep(_LOCK_POLL)


def unlock(handle) -> None:
    """Let go of a file that ``lock`` locked."""
    if IS_WINDOWS:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(handle, fcntl.LOCK_UN)


@contextlib.contextmanager
def group(args: list[str], **options):
    """Start a process in its own session and give it with a way to stop it.

    Yields the process and ``stop(grace)``, which ends it and what it started.
    Windows has no process groups, so there a job holds them all, even those
    whose parent has gone, and ends what is left when the block does.

    Raises:
        OSError: When the process can't be started.
    """
    if not IS_WINDOWS:
        proc = subprocess.Popen(args, start_new_session=True, **options)
        yield proc, lambda grace: _stop_session(proc, grace)
        return
    from yaml_runner.windows import CREATE_SUSPENDED, Job
    proc = subprocess.Popen(args, creationflags=CREATE_SUSPENDED, **options)
    job = Job(proc)
    try:
        yield proc, lambda _grace: job.stop()
    finally:
        job.close()


def _stop_session(proc: subprocess.Popen, grace: float) -> None:
    """Interrupt a session, so that yaml_runner stops a command it supervises
    in a group of its own, then end what is left of it."""
    with contextlib.suppress(OSError):
        os.killpg(proc.pid, signal.SIGINT)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=grace)
    with contextlib.suppress(OSError):
        os.killpg(proc.pid, signal.SIGKILL)


def find_bash() -> str | None:
    """The bash that commands run in, or None."""
    if IS_WINDOWS:
        from yaml_runner.windows import find_bash as windows_bash
        return windows_bash()
    return shutil.which("bash")


def use_utf8_output() -> None:
    """Write UTF-8 on Windows, where a pipe or a file would otherwise get the
    old character set and stop xts at a character that set does not have."""
    if IS_WINDOWS:
        from yaml_runner.windows import use_utf8_output as utf8
        utf8()
