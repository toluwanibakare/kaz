"""Morning inbox triage: rank what needs an answer, draft replies, remember
what was already surfaced so the same email is never surfaced twice.

Entry points:
  triage_inbox(provider, store, settings) -> TriageSummary
  morning_triage() -> TriageSummary, using the real Gmail provider and store
  python -m app.inbox.triage prints the morning summary.

Drafts only. Nothing in this module sends an email, and there is no send
call anywhere in app/inbox. Sending stays with the existing
confirmation-gated send_email tool, and only TMB can approve it.
"""
from __future__ import annotations

import asyncio
import datetime

from pydantic import BaseModel

from .drafts import draft_reply
from .gmail import GmailNotConfigured, GmailProvider
from .models import Message, TriageSummary
from .ranking import rank_messages
from .store import InboxStore

DEFAULT_SETTINGS = {
    "max_messages": 25,
    "max_drafts": 10,
    "min_score_to_draft": 40,
    "lookback_query": "in:inbox newer_than:2d",
    "create_gmail_drafts": False,
    "user_name": "",   # sign-off name in drafts; empty ends them with "Thanks,"
}


def load_settings(overrides: dict | None = None) -> dict:
    """Defaults, then config file inbox block, then explicit overrides."""
    settings = dict(DEFAULT_SETTINGS)
    try:
        from app.core.config import get_config
        cfg = get_config().get("inbox", {}) or {}
        if isinstance(cfg, dict):
            settings.update(cfg)
    except Exception:
        pass
    if overrides:
        settings.update(overrides)
    return settings


def triage_inbox(provider, store: InboxStore | None = None,
                 settings: dict | None = None) -> TriageSummary:
    """Run one triage pass over whatever the provider returns.

    provider needs only a list_messages(max_results, query) method, so tests
    can pass a mock. Returns the summary and the drafts; never sends.
    """
    cfg = load_settings(settings)
    store = store or InboxStore()
    try:
        messages: list[Message] = provider.list_messages(
            max_results=int(cfg["max_messages"]), query=str(cfg["lookback_query"]))
    except GmailNotConfigured as exc:
        return TriageSummary(source="gmail", note=str(exc))
    except Exception as exc:
        return TriageSummary(source="gmail", note=f"Could not read Gmail: {type(exc).__name__}: {exc}")

    ranked = rank_messages(messages)
    summary = TriageSummary(ranked=ranked, total_seen=len(messages), source="gmail")

    for item in ranked:
        if store.is_surfaced(item.message.id):
            summary.skipped_already_surfaced += 1
            continue
        store.mark_surfaced(item.message.id, item.message.subject,
                            item.message.sender, item.score, item.category)
        summary.surfaced_new += 1
        if item.needs_reply and item.score >= int(cfg["min_score_to_draft"]) \
                and len(summary.drafts) < int(cfg["max_drafts"]):
            draft = draft_reply(item, user_name=str(cfg["user_name"]))
            if draft is not None:
                store.save_draft(draft)
                summary.drafts.append(draft)
                if cfg.get("create_gmail_drafts"):
                    provider.create_draft(draft.to, draft.subject, draft.body)
    return summary


def format_summary(summary: TriageSummary) -> str:
    if summary.note and not summary.ranked:
        return f"Inbox triage: {summary.note}"
    lines = [f"Good morning. {summary.surfaced_new} new message(s) need your attention "
             f"out of {summary.total_seen} checked."]
    if summary.skipped_already_surfaced:
        lines.append(f"{summary.skipped_already_surfaced} already surfaced before, so skipped.")
    needs = [r for r in summary.ranked if r.needs_reply]
    for item in needs[:10]:
        why = "; ".join(item.reasons)
        lines.append(f"- [{item.score}] {item.category}: {item.message.subject} "
                     f"from {item.message.sender} ({why})")
    if summary.drafts:
        lines.append(f"{len(summary.drafts)} reply draft(s) saved for your approval. "
                     "Nothing was sent.")
    elif needs:
        lines.append("No drafts were created for these.")
    else:
        lines.append("Nothing needs a reply right now.")
    return "\n".join(lines)


def morning_triage(settings: dict | None = None) -> TriageSummary:
    """Morning run with the real Gmail provider and the real store."""
    return triage_inbox(GmailProvider(), InboxStore(), settings)


class InboxTriageArgs(BaseModel):
    pass


async def inbox_triage_tool(_args: InboxTriageArgs) -> tuple[bool, str]:
    """Tool wrapper for main.py: run the morning triage, return the summary.

    Gmail calls run in a thread so the voice loop is never blocked. When
    Gmail is not configured the summary just says so; nothing raises.
    """
    summary = await asyncio.to_thread(morning_triage)
    return True, format_summary(summary)


def main() -> None:
    print(format_summary(morning_triage()))


if __name__ == "__main__":
    main()
