"""API keys kept in Windows Credential Manager (encrypted by Windows, tied to the user's account), never in a file.

Stored as generic credentials named "KAZ AI/<ENV NAME>". At startup load_into_env() copies them into the
environment for any name that isn't already set, so a real environment variable or .env still wins and the
rest of KAZ keeps reading os.environ.
"""
from __future__ import annotations
import os
import sys

IS_WINDOWS = sys.platform == "win32"
PREFIX = "KAZ AI/"
NAMES = ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET")
_NOT_FOUND = 1168   # ERROR_NOT_FOUND


def read(name: str) -> str | None:
    if not IS_WINDOWS:
        return None
    import pywintypes
    import win32cred
    try:
        blob = win32cred.CredRead(PREFIX + name, win32cred.CRED_TYPE_GENERIC)["CredentialBlob"]
    except pywintypes.error as e:
        if e.winerror == _NOT_FOUND:
            return None
        raise
    return blob.decode("utf-16-le") if isinstance(blob, bytes) else str(blob)


def write(name: str, value: str) -> None:
    import win32cred
    win32cred.CredWrite({"Type": win32cred.CRED_TYPE_GENERIC, "TargetName": PREFIX + name, "UserName": "KAZ AI",
                         "CredentialBlob": value, "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE}, 0)


def delete(name: str) -> bool:
    import pywintypes
    import win32cred
    try:
        win32cred.CredDelete(PREFIX + name, win32cred.CRED_TYPE_GENERIC)
        return True
    except pywintypes.error as e:
        if e.winerror == _NOT_FOUND:
            return False
        raise


def load_into_env() -> None:
    """Fill os.environ from Credential Manager for names not already set. Never raises: KAZ must still start
    (in local mode) if the store can't be read. Skipped when KAZ_NO_CREDENTIALS is set (tests)."""
    if not IS_WINDOWS or os.environ.get("KAZ_NO_CREDENTIALS"):
        return
    for name in NAMES:
        if os.environ.get(name):
            continue
        try:
            value = read(name)
        except Exception:
            continue
        if value:
            os.environ[name] = value


def hint(value: str) -> str:
    """Enough of a key to recognise it, never enough to use it."""
    return value[:4] + "..." + value[-4:] if len(value) > 12 else "set"
