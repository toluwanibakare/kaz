"""Tests for inbox triage and reply drafts.

All Gmail data here is mocked. Live Gmail is not available in this
environment, so no test touches the network or the real KAZ database.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.inbox.gmail import GmailNotConfigured
from app.inbox.models import Message
from app.inbox.ranking import rank_messages, score_message
from app.inbox.store import InboxStore
from app.inbox.triage import format_summary, triage_inbox

ME = "toluwani@example.com"


def _job_reply() -> Message:
    return Message(
        id="msg-job-1",
        sender="Ada Recruiter",
        sender_email="ada@company.com",
        to=ME,
        subject="Interview invite: Frontend Engineer role",
        snippet="We would like to invite you to an interview.",
        body="Hi Toluwani, we would like to invite you to an interview for the Frontend Engineer role. Could you let me know when you are available?",
        unread=True,
    )


def _newsletter() -> Message:
    return Message(
        id="msg-news-1",
        sender="Tech Weekly",
        sender_email="newsletter@techweekly.com",
        to=ME,
        subject="This week in tech",
        snippet="Your weekly digest is here. Unsubscribe any time.",
        body="Your weekly digest. Click here to unsubscribe.",
        unread=True,
    )


def _grant_decision() -> Message:
    return Message(
        id="msg-grant-1",
        sender="FATE Foundation",
        sender_email="grants@fatefoundation.org",
        to=ME,
        subject="Orange Corners: your application update",
        snippet="Congratulations, you have been selected.",
        body="Congratulations, you have been selected for the next stage of the programme.",
        unread=True,
    )


def _client_message() -> Message:
    return Message(
        id="msg-client-1",
        sender="Jane Client",
        sender_email="jane@client.com",
        to=ME,
        subject="Contract for website project",
        snippet="Please review the contract.",
        body="Hi Toluwani, please review the contract for the website project. Could you confirm you have seen it?",
        unread=True,
    )


class MockGmailProvider:
    """Mock provider: records every draft creation and every send attempt."""

    def __init__(self, messages):
        self._messages = list(messages)
        self.sent: list = []
        self.drafts_created: list = []

    def list_messages(self, max_results=25, query=""):
        return self._messages[:max_results]

    def create_draft(self, to, subject, body):
        self.drafts_created.append((to, subject, body))
        return {"id": "mock-draft-1"}

    # Note: deliberately no send method. Triage must never send.


class UnconfiguredProvider:
    def list_messages(self, max_results=25, query=""):
        raise GmailNotConfigured("No Gmail access token.")


def _store(tmp_path: Path) -> InboxStore:
    return InboxStore(db_path=tmp_path / "inbox-test.db")


def test_ranking_puts_job_reply_above_newsletter():
    ranked = rank_messages([_newsletter(), _job_reply()])
    assert ranked[0].message.id == "msg-job-1"
    assert ranked[0].category == "job"
    assert ranked[-1].message.id == "msg-news-1"
    assert ranked[-1].category == "newsletter"
    assert ranked[-1].score == 0
    assert ranked[-1].needs_reply is False


def test_ranking_is_explainable():
    ranked = score_message(_job_reply())
    assert ranked.score == 95
    assert ranked.reasons, "every score must carry its reasons"
    assert any("category job" in r for r in ranked.reasons)
    assert any("addressed directly" in r for r in ranked.reasons)
    assert any("question" in r for r in ranked.reasons)


def test_triage_creates_drafts_but_sends_nothing(tmp_path: Path):
    provider = MockGmailProvider([_job_reply(), _newsletter(), _grant_decision(), _client_message()])
    summary = triage_inbox(provider, _store(tmp_path))

    assert summary.total_seen == 4
    assert summary.surfaced_new == 4
    assert [r.message.id for r in summary.ranked] == [
        "msg-job-1", "msg-client-1", "msg-grant-1", "msg-news-1",
    ]
    # Drafts for the three messages that need a reply, none for the newsletter.
    assert len(summary.drafts) == 3
    assert {d.message_id for d in summary.drafts} == {"msg-job-1", "msg-client-1", "msg-grant-1"}
    assert not hasattr(provider, "send"), "provider must not expose a send method"
    assert provider.sent == []
    assert provider.drafts_created == [], "Gmail draft creation is off by default"
    # Drafts are saved locally for approval.
    store = _store(tmp_path)
    assert len(store.list_drafts()) == 3


def test_draft_is_in_tmbs_voice_and_has_no_em_dash(tmp_path: Path):
    provider = MockGmailProvider([_job_reply()])
    summary = triage_inbox(provider, _store(tmp_path), settings={"user_name": "Toluwani"})
    draft = summary.drafts[0]
    assert draft.subject == "Re: Interview invite: Frontend Engineer role"
    assert draft.to == "ada@company.com"
    assert draft.body.startswith("Hi Ada,")
    assert "\u2014" not in draft.body
    assert draft.body.endswith("Thanks,\nToluwani")
    assert draft.compose_url.startswith("https://mail.google.com/mail/?view=cm")
    assert "Nothing was sent." in format_summary(summary)


def test_draft_without_a_sign_off_name_ends_with_thanks(tmp_path: Path):
    """The shipped default has no name, so nobody's drafts are signed with someone else's."""
    from app.inbox.triage import DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS["user_name"] == ""
    summary = triage_inbox(MockGmailProvider([_job_reply()]), _store(tmp_path), settings={"user_name": ""})
    assert summary.drafts[0].body.endswith("\n\nThanks,")


def test_already_surfaced_messages_are_not_repeated(tmp_path: Path):
    store = _store(tmp_path)
    messages = [_job_reply(), _newsletter(), _grant_decision()]
    first = triage_inbox(MockGmailProvider(messages), store)
    assert first.surfaced_new == 3
    assert first.skipped_already_surfaced == 0
    assert len(first.drafts) == 2

    second = triage_inbox(MockGmailProvider(messages), store)
    assert second.surfaced_new == 0
    assert second.skipped_already_surfaced == 3
    assert second.drafts == [], "no second draft for an already surfaced message"


def test_unconfigured_gmail_reports_cleanly_instead_of_crashing(tmp_path: Path):
    summary = triage_inbox(UnconfiguredProvider(), _store(tmp_path))
    assert summary.ranked == []
    assert summary.drafts == []
    assert "No Gmail access token" in summary.note
    assert "Inbox triage:" in format_summary(summary)


def test_newsletter_never_gets_a_draft(tmp_path: Path):
    summary = triage_inbox(MockGmailProvider([_newsletter()]), _store(tmp_path))
    assert summary.drafts == []
    assert summary.ranked[0].needs_reply is False
