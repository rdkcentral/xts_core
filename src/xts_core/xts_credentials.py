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

"""Credentials declared in .xts files: check, inject and mask.

A file, group or command can declare the credentials its commands need::

    credentials:
      XTS_ALLOCATOR_TOKEN: {from: env, required: true}
      DEVICE_KEY: {from: file, path: ~/.xts/device.key}
      LAB_PASSWORD: {from: keyring, service: lab}

Before a command runs, xts reads each one, stops with a clear message if
a required one is missing, puts the values in the command's environment
and masks them as ``***`` in everything printed while the command runs.
Values are never written to messages or logs.
"""

import contextlib
import os
import re
import shlex
import sys
import threading
from pathlib import Path

MASK = '***'

class CredentialError(RuntimeError):
    """A required credential could not be found."""


def _read_env(name: str, spec: dict, environ) -> str | None:
    return environ.get(spec.get('var') or name) or None


def _read_file(name: str, spec: dict, environ) -> str | None:
    path = Path(os.path.expandvars(spec['path'])).expanduser()
    try:
        with path.open(encoding='utf-8', newline='') as stream:  # keeps \r\n as it is
            value = stream.read()
    except OSError:
        return None
    except UnicodeDecodeError:
        # from None: the decode error quotes the file's bytes, which may be the secret
        raise CredentialError(
            f'Credential {name} could not be read from {_where(name, spec)}: '
            'it is not UTF-8 text.') from None
    # Only the line ending an editor adds: spaces can be part of a password.
    value = value.removesuffix('\n').removesuffix('\r')
    return value or None


def _read_keyring(name: str, spec: dict, environ) -> str | None:
    try:
        import keyring
    except ImportError as exc:
        raise CredentialError(
            f'Credential {name} is read from the system keyring, which needs the optional '
            '"keyring" package: pip install keyring') from exc
    try:
        return keyring.get_password(spec.get('service') or 'xts', spec.get('username') or name) or None
    except Exception:
        # The backend's own text may say more than a message should, so it is left out.
        raise CredentialError(
            f'Credential {name} could not be read from {_where(name, spec)}: '
            'the keyring gave an error. Check that a keyring backend is set up.') from None


_READERS = {'env': _read_env, 'file': _read_file, 'keyring': _read_keyring}


def _where(name: str, spec: dict) -> str:
    source = spec.get('from', 'env')
    if source == 'env':
        return f'environment variable {spec.get("var") or name}'
    if source == 'file':
        return f'file {spec["path"]}'
    return f'keyring service "{spec.get("service") or "xts"}", user "{spec.get("username") or name}"'


def resolve_credentials(specs: dict, environ=None) -> dict:
    """Read every declared credential.

    Args:
        specs (dict): ``{NAME: {from, required, path, var, service, username}}``.
        environ (mapping, optional): Environment to read from. Defaults to os.environ.

    Returns:
        dict: ``{NAME: value}`` for each credential found.

    Raises:
        CredentialError: One or more required credentials are missing. The
        message names each one and where it was looked for, never a value.
    """
    environ = os.environ if environ is None else environ
    values = {}
    missing = []
    for name, spec in specs.items():
        spec = spec or {}
        value = _READERS[spec.get('from', 'env')](name, spec, environ)
        if value is None:
            if spec.get('required', True):
                missing.append(f'{name} (from {_where(name, spec)})')
            continue
        values[name] = value
    if missing:
        raise CredentialError(
            'Missing required credential(s): ' + ', '.join(missing)
            + '. Set them and run the command again.')
    return values


def inject_credentials(values: dict, environ=None, declared=()) -> None:
    """Put credential values in the environment the command inherits.

    A declared name that did not resolve is taken out of it, so the command
    cannot inherit an unmasked value of that name from the caller's shell.
    """
    environ = os.environ if environ is None else environ
    for name in declared:
        if name not in values:
            environ.pop(name, None)
    for name, value in values.items():
        environ[name] = value


def _mask_values(secrets) -> list[str]:
    """Every text to mask for these secrets, longest first.

    Besides each whole value: the value with the newlines a text stream
    gives it, the value without surrounding blank space, and each nonblank
    line of a multi-line value, so printing or indenting part of a key
    does not show it.
    """
    values = set()
    for secret in secrets:
        if not secret:
            continue
        text = secret.replace('\r\n', '\n').replace('\r', '\n')
        values.update((secret, text, text.strip()))
        lines = [line.strip() for line in text.strip().split('\n')]
        if len(lines) > 1:
            values.update(line for line in lines if line)
        # as a passthrough argument it shows shell-quoted in the command line
        values.add(shlex.quote(secret))
    values.discard('')
    return sorted(values, key=lambda value: (-len(value), value))


class _Masker:
    """Mask values in text that arrives in pieces."""

    def __init__(self, secrets):
        self._values = _mask_values(secrets)
        self._pattern = re.compile('|'.join(re.escape(value) for value in self._values))
        self._held = ''

    def _hold_from(self, text: str, start: int) -> int:
        """Where the end of text may be the start of a longer value."""
        longest = len(self._values[0])
        for index in range(max(start, len(text) - longest + 1), len(text)):
            tail = text[index:]
            if any(len(value) > len(tail) and value.startswith(tail) for value in self._values):
                return index
        return len(text)

    def take(self) -> str:
        """Return what is held back, unmasked, and hold nothing."""
        held, self._held = self._held, ''
        return held

    def feed(self, text: str, before: str = '') -> str:
        """Return the text that is safe to show, holding back the rest.

        ``before`` is text held by another masker of the same stream that
        came first; it goes ahead of this one's own.
        """
        if not self._values:
            return before + text
        text = before + self._held + text
        out = []
        position = 0
        while True:
            hold = self._hold_from(text, position)
            match = self._pattern.search(text, position)
            if match is None or match.start() >= hold:
                break
            out += [text[position:match.start()], MASK]
            position = match.end()
        out.append(text[position:hold])
        self._held = text[hold:]
        return ''.join(out)

    def finish(self) -> str:
        """Return what was held back, masked: no more text will come."""
        held, self._held = self._held, ''
        return self._pattern.sub(MASK, held) if self._values else held


def mask(text: str, secrets) -> str:
    """Replace every secret in text with ``***``, longest first."""
    if not isinstance(text, str):
        return text
    masker = _Masker(secrets)
    return masker.feed(text) + masker.finish()


class MaskingStream:
    """A text stream that masks secrets in everything written to it.

    yaml_runner writes a command's output a line at a time, so a secret can
    span several writes. Text that may be the start of one is held until
    the next write settles it, or until ``finish``.

    Each thread that writes has a masker of its own: yaml_runner reads a
    command's stdout and stderr in two threads, and moves XTS-PROGRESS and
    XTS-HEARTBEAT lines from stdout to stderr, so a line from one thread
    must not split the held start of a secret from the other.
    """

    def __init__(self, stream, secrets):
        self._stream = stream
        self._secrets = secrets
        self._maskers = {}
        self._lock = threading.Lock()

    def write(self, text):
        with self._lock:
            writer = threading.current_thread()
            # A thread that has ended will write no more. The next command's
            # reader carries on its stream, so what it held goes first into
            # this writer's masker: output keeps its order, and a secret split
            # across two commands of a list is still found whole.
            carried = ''.join(self._maskers.pop(thread).take()
                              for thread in [thread for thread in self._maskers
                                             if thread is not writer and not thread.is_alive()])
            masker = self._maskers.setdefault(writer, _Masker(self._secrets))
            self._stream.write(masker.feed(text, before=carried))
        return len(text)

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def finish(self):
        """Write out what is still held, masked."""
        with self._lock:
            for masker in self._maskers.values():
                self._stream.write(masker.finish())
            self._maskers.clear()
        self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


@contextlib.contextmanager
def masked_output(secrets):
    """Mask secrets in stdout and stderr for the duration of the block."""
    secrets = [s for s in secrets if s]
    if not secrets:
        yield
        return
    original_out, original_err = sys.stdout, sys.stderr
    masking = [MaskingStream(original_out, secrets), MaskingStream(original_err, secrets)]
    sys.stdout, sys.stderr = masking
    try:
        yield
    finally:
        sys.stdout, sys.stderr = original_out, original_err
        for stream in masking:
            stream.finish()
