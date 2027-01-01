"""OS-backed and restricted-file secret storage for API keys."""

from __future__ import annotations

import ctypes
import json
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_SERVICE_NAME = "antigravity-local"
_WIN_CRED_PREFIX = "AntigravityLocal/"
_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2


def _get_config_dir() -> Path:
    override = os.environ.get("ANTIGRAVITY_LOCAL_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".antigravity-local"


def _get_secrets_path() -> Path:
    return _get_config_dir() / "secrets.json"


def _use_file_backend_only() -> bool:
    return bool(
        os.environ.get("ANTIGRAVITY_LOCAL_CONFIG_DIR")
        or os.environ.get("ANTIGRAVITY_LOCAL_SECRET_STORE") == "file"
    )


def restrict_file_permissions(path: Path) -> None:
    """Restrict *path* permissions to the current user where supported."""
    if not path.exists():
        return
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError as exc:
            logger.debug("Unable to chmod %s: %s", path, exc)


def _read_secrets_file() -> dict[str, str]:
    path = _get_secrets_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {
                str(k): str(v)
                for k, v in data.items()
                if isinstance(k, str) and isinstance(v, str) and v
            }
    except (OSError, ValueError, TypeError) as exc:
        logger.warning("Failed to read secrets file %s: %s", path, exc)
    return {}


def _write_secrets_file(data: dict[str, str]) -> None:
    path = _get_secrets_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    restrict_file_permissions(path)


def _get_file_secret(key: str) -> str | None:
    return _read_secrets_file().get(key)


def _set_file_secret(key: str, value: str) -> None:
    data = _read_secrets_file()
    data[key] = value
    _write_secrets_file(data)


def _delete_file_secret(key: str) -> None:
    path = _get_secrets_path()
    if not path.exists():
        return
    data = _read_secrets_file()
    if key in data:
        del data[key]
        _write_secrets_file(data)


def _try_keyring() -> Any | None:
    try:
        import keyring  # type: ignore[import-not-found]

        return keyring
    except ImportError:
        return None


if os.name == "nt":
    from ctypes import wintypes

    class _FILETIME(ctypes.Structure):
        _fields_ = [
            ("dwLowDateTime", wintypes.DWORD),
            ("dwHighDateTime", wintypes.DWORD),
        ]

    class _CREDENTIALW(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", _FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _advapi32.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), wintypes.DWORD]
    _advapi32.CredWriteW.restype = wintypes.BOOL
    _advapi32.CredReadW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(_CREDENTIALW)),
    ]
    _advapi32.CredReadW.restype = wintypes.BOOL
    _advapi32.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    _advapi32.CredDeleteW.restype = wintypes.BOOL
    _advapi32.CredFree.argtypes = [ctypes.c_void_p]
    _advapi32.CredFree.restype = None


def _win_cred_target(key: str) -> str:
    return f"{_WIN_CRED_PREFIX}{key}"


def _win_get_secret(key: str) -> str | None:
    if os.name != "nt":
        return None
    cred_ptr = ctypes.POINTER(_CREDENTIALW)()
    ok = _advapi32.CredReadW(
        _win_cred_target(key),
        _CRED_TYPE_GENERIC,
        0,
        ctypes.byref(cred_ptr),
    )
    if not ok:
        return None
    try:
        cred = cred_ptr.contents
        size = int(cred.CredentialBlobSize)
        if size <= 0 or not cred.CredentialBlob:
            return None
        raw = bytes(cred.CredentialBlob[:size])
        return raw.decode("utf-8")
    finally:
        _advapi32.CredFree(cred_ptr)


def _win_set_secret(key: str, value: str) -> bool:
    if os.name != "nt":
        return False
    raw = value.encode("utf-8")
    buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    cred = _CREDENTIALW(
        Flags=0,
        Type=_CRED_TYPE_GENERIC,
        TargetName=_win_cred_target(key),
        Comment=None,
        LastWritten=_FILETIME(0, 0),
        CredentialBlobSize=len(raw),
        CredentialBlob=buf,
        Persist=_CRED_PERSIST_LOCAL_MACHINE,
        AttributeCount=0,
        Attributes=None,
        TargetAlias=None,
        UserName="antigravity-local",
    )
    return bool(_advapi32.CredWriteW(ctypes.byref(cred), 0))


def _win_delete_secret(key: str) -> bool:
    if os.name != "nt":
        return False
    return bool(_advapi32.CredDeleteW(_win_cred_target(key), _CRED_TYPE_GENERIC, 0))


def get_secret(key: str) -> str | None:
    """Retrieve a secret by *key*, returning None if absent."""
    if not key:
        return None
    if _use_file_backend_only():
        return _get_file_secret(key)

    kr = _try_keyring()
    if kr is not None:
        try:
            val = kr.get_password(_SERVICE_NAME, key)
            if val:
                return str(val)
        except Exception as exc:  # noqa: BLE001
            logger.debug("keyring.get_password failed for %s: %s", key, exc)

    if os.name == "nt":
        try:
            val = _win_get_secret(key)
            if val:
                return val
        except Exception as exc:  # noqa: BLE001
            logger.debug("Windows Credential Manager read failed for %s: %s", key, exc)

    return _get_file_secret(key)


def set_secret(key: str, value: str | None) -> None:
    """Store *value* under *key*, or delete it if *value* is None or blank."""
    if not key:
        return
    cleaned = (value or "").strip()
    if not cleaned:
        delete_secret(key)
        return

    if _use_file_backend_only():
        _set_file_secret(key, cleaned)
        return

    kr = _try_keyring()
    if kr is not None:
        try:
            kr.set_password(_SERVICE_NAME, key, cleaned)
            _delete_file_secret(key)
            return
        except Exception as exc:  # noqa: BLE001
            logger.debug("keyring.set_password failed for %s: %s", key, exc)

    if os.name == "nt":
        try:
            if _win_set_secret(key, cleaned):
                _delete_file_secret(key)
                return
        except Exception as exc:  # noqa: BLE001
            logger.debug("Windows Credential Manager write failed for %s: %s", key, exc)

    _set_file_secret(key, cleaned)


def delete_secret(key: str) -> None:
    """Delete any stored secret for *key* across active backends."""
    if not key:
        return
    if _use_file_backend_only():
        _delete_file_secret(key)
        return

    kr = _try_keyring()
    if kr is not None:
        try:
            kr.delete_password(_SERVICE_NAME, key)
        except Exception:  # noqa: BLE001
            pass

    if os.name == "nt":
        try:
            _win_delete_secret(key)
        except Exception:  # noqa: BLE001
            pass

    _delete_file_secret(key)
