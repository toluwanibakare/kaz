# Inbox Triage and Reply Drafts: integration guide

Feature folder: `app/inbox/`. Tests: `tests/test_inbox.py` (7 tests, all passing
with mocks). This file tells the integration agent exactly what to wire later.
Nothing in this feature is wired into `app/main.py` or the morning briefing
yet, on purpose: this round was scoped to the feature folder only.

## What it does

Each morning, `triage_inbox()` reads the inbox through a provider, ranks
messages by explainable rules (see `app/inbox/ranking.py`), drafts replies in
TMB's voice for the ones that need one, saves the drafts locally for his
approval, and records which messages were surfaced so the same email is never
surfaced twice. Drafts only. There is no send call anywhere in `app/inbox/`,
and the Gmail provider has no send method. Sending stays with the existing
confirmation-gated `send_email` tool in `app/tools/email.py`, which TMB must
approve each time.

Entry points:

- `triage_inbox(provider, store, settings)` returns a `TriageSummary` with
  ranked messages and drafts.
- `morning_triage(settings)` runs it with the real Gmail provider and store.
- `python -m app.inbox.triage` prints the morning summary.

## Config block

Defaults live in `app/inbox/triage.py` as `DEFAULT_SETTINGS`. The integration
agent should add this block to `config/config.yaml` (defaults shown), and TMB
can override any key in `~/.config/kaz-ai/config.yaml`, which `app/core/config.py`
already deep merges over the repo config:

```yaml
inbox:
  max_messages: 25        # most messages read per run
  max_drafts: 10          # most reply drafts created per run
  min_score_to_draft: 40  # ranked score at or above this gets a draft
  lookback_query: "in:inbox newer_than:2d"
  create_gmail_drafts: false  # true = also create the draft in Gmail via the API; false = local drafts only, opened via compose URL
  user_name: ""   # sign-off name used in drafts; empty ends them with "Thanks,"
```

No other config keys are read. `load_settings()` merges defaults, then the
`inbox` block from config, then any explicit overrides passed in code.

## Credentials and one time Gmail setup

No secrets in the repo, no keys baked in. The Gmail provider reads, in order:

1. `GMAIL_ACCESS_TOKEN` env var (a valid OAuth access token).
2. `GMAIL_TOKEN_FILE` env var, or `~/.config/kaz-ai/gmail-token.json` by default,
   a JSON file holding an `access_token` from a Google OAuth desktop flow.

One time setup for TMB (needs his browser and his Google account, do it with
him, not silently):

1. In Google Cloud Console, create a desktop OAuth client, enable the Gmail API.
2. Scopes: `https://www.googleapis.com/auth/gmail.readonly` for reading.
   Add `https://www.googleapis.com/auth/gmail.compose` only if
   `create_gmail_drafts` is ever turned on.
3. Download the client secrets JSON and set `GMAIL_CREDENTIALS_FILE` to its
   path (referenced for the auth flow, not read by this code yet).
4. Run the OAuth desktop flow once to obtain a token and save it as
   `~/.config/kaz-ai/gmail-token.json`. Token refresh is not implemented yet:
   when the access token expires, repeat the flow or add refresh handling in
   `app/inbox/gmail.py` using the stored refresh token.

If no token is available, `GmailProvider` raises `GmailNotConfigured` and
triage returns a summary with a plain note explaining what is missing. It
never crashes and never reports mail it did not read.

## New dependencies

None required for reading. `app/inbox/gmail.py` uses `httpx`, which KAZ
already depends on, against the Gmail REST API. Do not add
`google-api-python-client` or `google-auth-oauthlib` unless the integration
agent switches the provider to the Google client libraries or implements
token refresh with them. If that switch happens, add them to
`requirements.txt` and note it in `HANDOVER.md`.

## Wiring into app/main.py

In `_ensure_tools_registered()`, next to the existing `daily_briefing` entry,
register a SAFE tool (triage only reads and drafts, it never sends):

```python
from app.inbox.triage import morning_triage
from app.inbox.models import TriageSummary
# wrap morning_triage in a small async tool function that returns
# format_summary(summary), following the daily_briefing pattern.
("inbox_triage", "Morning inbox triage: rank what needs an answer and draft replies for approval; never sends", InboxTriageArgs, inbox_triage_tool, PermissionLevel.SAFE),
```

Do not register any send tool for this feature, and do not add `send_email`
to the inbox flow. If TMB later wants one tap approval to send a saved draft,
that is a separate, confirmation-gated step that reuses the existing
`draft_email` compose URL opener (the draft already carries `compose_url`)
or the existing `send_email` tool with his explicit approval.

## Wiring into the morning briefing

In `app/tools/daily.py`, `daily_briefing()` can append one or two lines from
`morning_triage()` when Gmail is configured, for example the count of new
messages needing a reply and the top subject. Keep it to a summary only:
full ranked lists and draft bodies belong in the triage output, not the
briefing. If Gmail is not configured, skip the section silently, the
briefing must not fail because inbox triage is unavailable.

Also consider calling `morning_triage()` from `schedule_daily_briefing_push()`
at `briefing.time`, so the triage summary rides with the pushed briefing.
Do not change the push schedule itself without TMB's say so.

## Storage

`app/inbox/store.py` (`InboxStore`) uses the existing SQLite helper
`app/memory/database.py:get_db()`, the same store tasks and memories use.
It creates two tables on first use, it does not change any shared schema:

- `inbox_surfaced (message_id, subject, sender, score, category, surfaced_at)`
- `inbox_drafts (id, message_id, recipient, subject, body, compose_url, status, created_at)`

No migration file is needed. Tests pass a `tmp_path` database so they never
touch the real KAZ database.

## Known limits and unverified items

- Live Gmail access is unverified: no token exists in this environment, and
  the Gmail REST calls have only been exercised through mocks. Verify on
  TMB's machine after the one time setup above.
- Token refresh is not implemented (see credentials section).
- Ranking is keyword and header based by design. It will miss a message
  that needs an answer but matches no rule, and it can over rank a message
  that happens to contain a keyword. The score reasons on every ranked
  message make that visible, and TMB can ask for a rule change.
- Drafts are template based, in TMB's voice, and only repeat facts from the
  original message. They do not use the AI provider yet. If the integration
  agent wires draft generation through KAZ AI, keep the same guardrails: no
  invented details, no em dashes, drafts only, never send.
- In this sandbox, `httpx.Client()` fails at construction because of the
  sandbox proxy environment variables. The provider now resolves the token
  before constructing the client, so the unconfigured case reports cleanly.
  This is a sandbox quirk, not a KAZ bug, and should not appear on TMB's
  machine where those proxy variables are not set.

## Out of scope (do not add in this integration)

Job hunt tracker, build-in-public drafts, pre-push secret check. Those are
separate features owned by other agents.
