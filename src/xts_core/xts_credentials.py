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
import sys
from pathlib import Path

MASK = '***'


class CredentialError(RuntimeError):
    """A required credential could not be found."""


def _read_env(name: str, spec: dict, environ) -> str | None:
    return environ.get(spec.get('var') or name) or None


def _read_file(name: str, spec: dict, environ) -> str | None:
    path = Path(os.path.expandvars(spec['path'])).expanduser()
    try:
        value = path.read_text(encoding='utf-8').strip()
    except OSError:
        return None
    return value or None


def _read_keyring(name: str, spec: dict, environ) -> str | None:
    try:
        import keyring
    except ImportError as exc:
        raise CredentialError(
            f'Credential {name} is read from the system keyring, which needs the optional '
            '"keyring" package: pip install keyring') from exc
    return keyring.get_password(spec.get('service') or 'xts', spec.get('username') or name) or None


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


def inject_credentials(values: dict, environ=None) -> None:
    """Put credential values in the environment the command inherits."""
    environ = os.environ if environ is None else environ
    for name, value in values.items():
        environ[name] = value


def mask(text: str, secrets) -> str:
    """Replace every secret in text with ``***``, longest first."""
    if not isinstance(text, str):
        return text
    for secret in sorted((s for s in secrets if s), key=len, reverse=True):
        text = text.replace(secret, MASK)
    return text


class MaskingStream:
    """A text stream that masks secrets in everything written to it."""

    def __init__(self, stream, secrets):
        self._stream = stream
        self._secrets = [s for s in secrets if s]

    def write(self, text):
        return self._stream.write(mask(text, self._secrets))

    def writelines(self, lines):
        for line in lines:
            self.write(line)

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
    sys.stdout = MaskingStream(original_out, secrets)
    sys.stderr = MaskingStream(original_err, secrets)
    try:
        yield
    finally:
        sys.stdout, sys.stderr = original_out, original_err
