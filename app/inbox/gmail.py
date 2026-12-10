"""Gmail reading for inbox triage.

KAZ had no real Gmail read code before this feature: app/tools/email.py is
a stub that reports search as not configured, and app/tools/daily.py only
opens a pre-filled Gmail compose URL in the browser. This module adds the
read side, using the same credentials pattern as the rest of KAZ: secrets
come from the environment or a local file, never baked into the repo.

Credentials, in priority order:
  1. GMAIL_ACCESS_TOKEN env var (a valid OAuth access token).
  2. GMAIL_TOKEN_FILE env var, or ~/.config/kaz-ai/gmail-token.json,
     a JSON file holding an access_token from a Google OAuth desktop flow.
  3. GMAIL_CREDENTIALS_FILE env var, the OAuth client secrets file used to
     obtain that token (see INTEGRATION.md for the one time setup).

Reads use the Gmail REST API over httpx, which KAZ already depends on, so
no new dependency is needed for reading. The optional google-api-python-client
path is not used here. If no token is available, every call raises
GmailNotConfigured instead of failing silently, and triage reports that.

There is deliberately no send method in this module. Draft creation in
Gmail is opt-in (see create_draft) and triage never calls it by default.
Sending stays with the existing confirmation-gated send_email tool.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path

from app.core.config import USER_CONFIG_DIR

import httpx

from .models import Message

GMAIL_API = "https://gmail.googleapis.com/gmail/v1"
DEFAULT_TOKEN_FILE = USER_CONFIG_DIR / "gmail-token.json"
READ_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]


class GmailNotConfigured(Exception):
    """Raised when no Gmail credentials are available."""


class GmailProvider:
    """Minimal Gmail REST client: list, read, and optionally create drafts."""

    def __init__(self, access_token: str | None = None, token_file: str | Path | None = None):
        self._token = access_token or os.getenv("GMAIL_ACCESS_TOKEN") or ""
        self._token_file = Path(token_file or os.getenv("GMAIL_TOKEN_FILE") or DEFAULT_TOKEN_FILE)
        self._client: httpx.Client | None = None

    def _access_token(self) -> str:
        if self._token:
            return self._token
        if self._token_file.exists():
            try:
                data = json.loads(self._token_file.read_text())
                token = data.get("access_token", "")
                if token:
                    self._token = token
                    return token
            except Exception:
                pass
        raise GmailNotConfigured(
            "No Gmail access token. Set GMAIL_ACCESS_TOKEN or place a token at "
            f"{self._token_file} (see app/inbox/INTEGRATION.md for the one time setup)."
        )

    def _get(self, path: str, params: dict | None = None) -> dict:
        token = self._access_token()
        client = self._client or httpx.Client(timeout=20)
        self._client = client
        resp = client.get(
            f"{GMAIL_API}{path}",
            headers={"Authorization": f"Bearer {token}"},
            params=params or {},
        )
        resp.raise_for_status()
        return resp.json()

    def list_messages(self, max_results: int = 25, query: str = "in:inbox newer_than:2d") -> list[Message]:
        data = self._get("/users/me/messages", {"maxResults": max_results, "q": query})
        messages = []
        for item in data.get("messages", []):
            try:
                messages.append(self.get_message(item["id"]))
            except Exception:
                continue
        return messages

    def get_message(self, message_id: str) -> Message:
        data = self._get(f"/users/me/messages/{message_id}", {"format": "full"})
        headers = {h["name"].lower(): h.get("value", "") for h in data.get("payload", {}).get("headers", [])}
        return Message(
            id=data.get("id", message_id),
            sender=headers.get("from", ""),
            sender_email=_email_from_header(headers.get("from", "")),
            to=headers.get("to", ""),
            subject=headers.get("subject", ""),
            snippet=data.get("snippet", ""),
            body=_extract_text(data.get("payload", {})),
            date=headers.get("date", ""),
            unread="UNREAD" in data.get("labelIds", []),
            labels=list(data.get("labelIds", [])),
        )

    def create_draft(self, to: str, subject: str, body: str) -> dict:
        """Create a Gmail draft. Opt-in only, never called by triage by default.
        This creates a draft, it does not send anything."""
        raw = base64.urlsafe_b64encode(
            f"To: {to}\r\nSubject: {subject}\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n{body}".encode()
        ).decode()
        token = self._access_token()
        client = self._client or httpx.Client(timeout=20)
        self._client = client
        resp = client.post(
            f"{GMAIL_API}/users/me/drafts",
            headers={"Authorization": f"Bearer {token}"},
            json={"message": {"raw": raw}},
        )
        resp.raise_for_status()
        return resp.json()

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None


def _email_from_header(header: str) -> str:
    if "<" in header and ">" in header:
        return header.split("<", 1)[1].split(">", 1)[0].strip()
    return header.strip()


def _decode_b64(data: str) -> str:
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
    except Exception:
        return ""


def _extract_text(payload: dict) -> str:
    if payload.get("mimeType") == "text/plain" and payload.get("body", {}).get("data"):
        return _decode_b64(payload["body"]["data"])
    for part in payload.get("parts", []):
        if part.get("mimeType") == "text/plain" and part.get("body", {}).get("data"):
            return _decode_b64(part["body"]["data"])
        nested = _extract_text(part)
        if nested:
            return nested
    return ""
