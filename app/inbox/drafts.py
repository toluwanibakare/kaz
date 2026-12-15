"""Reply drafts in TMB's voice. Drafts only, nothing here sends anything.

Voice rules, from ~/workspace/social-style/writing-rules.md: conversational,
natural, personal, simple English, no hype, no em dashes, no invented
details. A draft only ever repeats facts from the original message (sender,
subject, what they asked for). Anything TMB has not said is left open for
him to fill in, never invented.
"""
from __future__ import annotations

from urllib.parse import quote

from .models import Draft, Message, RankedMessage


def gmail_compose_url(to: str, subject: str, body: str) -> str:
    """Same compose URL as app.tools.daily.gmail_compose_url, reused here so
    a draft opens in Gmail for TMB to review and send himself."""
    try:
        from app.tools.daily import gmail_compose_url as _real_url
        return _real_url(to, subject, body)
    except Exception:
        return ("https://mail.google.com/mail/?view=cm&fs=1"
                f"&to={quote(to)}&su={quote(subject)}&body={quote(body)}")


def _first_name(sender: str, sender_email: str) -> str:
    name = (sender or "").strip()
    if name:
        return name.split()[0]
    local = sender_email.split("@")[0] if "@" in sender_email else sender_email
    return local.replace(".", " ").title().split()[0] if local else "there"


def _topic(message: Message) -> str:
    subject = message.subject.strip()
    return subject if subject else "your email"


def draft_reply(ranked: RankedMessage, user_name: str = "") -> Draft | None:
    """Build a reply draft for a message that needs one, else None.

    Newsletters and automated notices never get a draft. The body keeps to
    what the sender actually wrote and leaves the substance to TMB.
    """
    message = ranked.message
    if not ranked.needs_reply or ranked.category in ("newsletter", "automated"):
        return None

    name = _first_name(message.sender, message.sender_email)
    topic = _topic(message)
    to = message.sender_email or message.sender

    openings = {
        "job": f"Hi {name},\n\nThanks for getting back to me about {topic}. I appreciate the update.",
        "grant": f"Hi {name},\n\nThanks for the update on {topic}. I appreciate you letting me know.",
        "hackathon": f"Hi {name},\n\nThanks for confirming {topic}. Good to know, and I appreciate the update.",
        "client": f"Hi {name},\n\nThanks for your email about {topic}. I have seen it and I will go through it properly.",
        "general": f"Hi {name},\n\nThanks for your email about {topic}.",
    }
    closings = {
        "job": "Could you let me know what the next step is? Happy to pick it up from there.",
        "grant": "Could you let me know what happens next, and if you need anything else from me?",
        "hackathon": "Let me know if there is anything else you need from me before then.",
        "client": "I will get back to you with next steps once I have gone through it.",
        "general": "I will get back to you on this shortly.",
    }
    body = (
        f"{openings.get(ranked.category, openings['general'])}\n\n"
        f"{closings.get(ranked.category, closings['general'])}\n\n"
        "Thanks," + (f"\n{user_name}" if user_name else "")   # no name set: the sender signs it
    )
    assert "\u2014" not in body, "draft must not contain an em dash"
    return Draft(
        message_id=message.id,
        to=to,
        subject=f"Re: {message.subject}" if message.subject else "Re: your email",
        body=body,
        compose_url=gmail_compose_url(to, f"Re: {message.subject}" if message.subject else "Re: your email", body),
    )
