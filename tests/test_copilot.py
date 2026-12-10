"""Tests for the Interview Copilot (app/copilot). No network, no PipeWire, no keys."""
import asyncio
import pytest
from pathlib import Path

from app.copilot.answer import CopilotAnswerer, MockProvider, build_prompt
from app.copilot.detect import Detection, detect, detect_language
from app.copilot.session import CopilotSession
from app.copilot.store import CopilotStore
from app.copilot.transcriber import GROQ_KEY_MESSAGE, CopilotTranscriber


# ---- detection ----
def test_detect_question():
    d = detect("So, how would you prevent duplicate payments in a checkout flow?")
    assert d.kind == "question"
    assert "duplicate payments" in d.text


def test_detect_question_without_mark():
    d = detect("Tell me about a product improvement you led")
    assert d.kind == "question"


def test_detect_coding_task():
    d = detect("Write a function that returns unique IDs from a list.")
    assert d.kind == "coding"
    assert d.language in (None, "python")


def test_detect_coding_language():
    assert detect_language("Write a SQL query to list duplicate orders") == "sql"
    assert detect_language("Write a function in Rust to parse args") == "rust"


def test_detect_statement_stays_quiet():
    d = detect("The weather is nice today and the team met at noon.")
    assert d.kind == "statement"


def test_detect_picks_last_sentence():
    d = detect("We shipped the feature yesterday. Why did the retry create a duplicate charge?")
    assert d.kind == "question"
    assert "retry" in d.text


# ---- store ----
def test_store_feed_latest_first():
    store = CopilotStore()
    store.add_qa("First?", "Answer one.")
    store.add_qa("Second?", "Answer two.")
    assert [e.question for e in store.feed()] == ["Second?", "First?"]
    assert store.answered()[0].answer == "Answer two."


def test_store_reading_markers():
    store = CopilotStore()
    first = store.add_qa("First?", "Answer one.")
    second = store.add_qa("Second?", "Answer two.")
    assert store.start_reading(second.qid) is second
    assert store.reading_id == second.qid
    assert second.reading is True and first.reading is False
    store.stop_reading()
    assert store.reading_id is None
    assert second.reading is False


def test_store_pause_replay():
    store = CopilotStore()
    store.add_qa("First?", "Answer one.")
    store.pause()
    assert store.paused is True
    assert store.replay().answer == "Answer one."
    store.resume()
    assert store.paused is False


def test_store_history_order():
    store = CopilotStore()
    for i in range(7):
        store.add_qa(f"Q{i}?", f"A{i}.")
    assert [e.question for e in store.history(3)] == ["Q4?", "Q5?", "Q6?"]


# ---- answering ----
@pytest.mark.asyncio
async def test_answerer_uses_mock_provider():
    answerer = CopilotAnswerer(provider=MockProvider("Use an idempotency key."))
    text = await answerer.answer(Detection(kind="question", text="How do I stop duplicate payments?"))
    assert text == "Use an idempotency key."


@pytest.mark.asyncio
async def test_prompt_carries_followup_context():
    store = CopilotStore()
    store.add_qa("How do I stop duplicate payments?", "Use an idempotency key.")
    prompt = build_prompt(
        Detection(kind="question", text="Would disabling the button be enough?"),
        history=store.history(5))
    assert "idempotency key" in prompt
    assert "disabling the button" in prompt


def test_prompt_coding_language():
    prompt = build_prompt(Detection(kind="coding", text="Write a function.", language="rust"))
    assert "rust" in prompt


# ---- transcriber status ----
def test_transcriber_key_missing(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    t = CopilotTranscriber(recognizer=object())
    assert t.key_status() == "missing"
    assert t.status() == GROQ_KEY_MESSAGE


def test_transcriber_key_present(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    t = CopilotTranscriber(recognizer=object())
    assert t.key_status() == "ok"
    assert "whisper-large-v3-turbo" in t.status()


# ---- session ----
class FakeCapture:
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.stopped = False

    def stop(self):
        self.stopped = True

    async def capture_chunk_async(self):
        return self.chunks.pop(0) if self.chunks else None


class FakeTranscriber:
    def __init__(self, text):
        self.text = text

    def status(self):
        return "mock transcription ready"

    async def transcribe_chunk(self, path):
        return self.text


def _session(text, chunks=None):
    return CopilotSession(
        capture=FakeCapture(chunks if chunks is not None else [Path("/tmp/fake.wav")]),
        transcriber=FakeTranscriber(text),
        answerer=CopilotAnswerer(provider=MockProvider("Use an idempotency key.")),
        store=CopilotStore())


@pytest.mark.asyncio
async def test_session_answers_question_and_feeds_first():
    session = _session("How would you prevent duplicate payments in a checkout flow?")
    answered = await session.process_chunk(Path("/tmp/fake.wav"))
    assert answered is True
    feed = session.store.feed()
    assert len(feed) == 1
    assert feed[0].answer == "Use an idempotency key."
    assert feed[0].question.startswith("How would you prevent")
    assert session.store.reading_id == feed[0].qid


@pytest.mark.asyncio
async def test_session_stays_quiet_on_statements():
    session = _session("The weather is nice today and the team met at noon.")
    answered = await session.process_chunk(Path("/tmp/fake.wav"))
    assert answered is False
    assert session.store.answered() == []


@pytest.mark.asyncio
async def test_session_lifecycle():
    session = _session("How would you prevent duplicate payments?")
    assert session.state == "idle"
    task = session.start()
    assert session.state == "listening"
    session.pause()
    assert session.state == "paused"
    assert session.store.paused is True
    session.resume()
    assert session.state == "listening"
    session.stop()
    assert session.state == "stopped"
    await asyncio.sleep(0)
    assert task.done() or task.cancelled()


@pytest.mark.asyncio
async def test_session_emergency_stop_clears():
    session = _session("How would you prevent duplicate payments?")
    await session.process_chunk(Path("/tmp/fake.wav"))
    assert len(session.store.answered()) == 1
    session.emergency_stop()
    assert session.state == "stopped"
    assert session.store.answered() == []
    assert session.store.transcript() == []
    assert session.capture.stopped is True


@pytest.mark.asyncio
async def test_session_run_stops_after_max_chunks():
    session = _session("How would you prevent duplicate payments?",
                       chunks=[Path("/tmp/fake.wav")])
    await session.start(max_chunks=1)
    assert session.state == "stopped"
    assert len(session.store.answered()) == 1


# ---- config ----
def test_copilot_config_defaults():
    from app.core.config import get_config
    cfg = get_config()
    assert cfg.get("copilot.chunk_seconds", None) == 4
    assert cfg.get("copilot.screen_assist", None) == "smart"
    assert cfg.get("copilot.language", None) == "en"
    assert cfg.get("copilot.followup_context", None) == 5


def test_router_answers_get_the_copilot_system_prompt():
    """The short-answer rules must reach the real router, not only the mock provider."""
    from app.ai.provider import AIResponse
    from app.copilot.answer import SYSTEM_PROMPT
    calls = []

    class Router:
        async def generate_fast(self, prompt, **kw):
            calls.append(kw)
            return AIResponse(text="Spoken answer.")

        async def generate_reasoning(self, prompt, **kw):
            calls.append(kw)
            return AIResponse(text="Code answer.")

    answerer = CopilotAnswerer(router=Router())
    asyncio.run(answerer.answer(detect("How would you prevent duplicate payments?")))
    asyncio.run(answerer.answer(detect("Write a function that returns unique IDs from a list.")))
    assert [c.get("system") for c in calls] == [SYSTEM_PROMPT, SYSTEM_PROMPT]
