"""Answering for the Interview Copilot.

Builds a prompt with the last N Q and A pairs as follow-up context, then asks
the router: fast tier for spoken questions, reasoning tier for coding tasks.
MockProvider implements the provider contract for tests and the self-test.
"""
from __future__ import annotations
from typing import AsyncIterator, Any, Dict, List, Optional

from app.ai.provider import AIProvider, AIResponse
from app.copilot.detect import Detection
from app.copilot.store import QAEntry

SYSTEM_PROMPT = (
    "You are an interview copilot. Answer in 2 to 4 short sentences, plain "
    "spoken English, no filler. Answer the question asked, nothing else. "
    "For coding tasks, give the code first in a fenced block, then one short "
    "sentence about it. Never invent experience, projects, or results."
)

CV_GROUNDING = (
    "Answer only from the CV details below. If the CV does not cover it, "
    "say so instead of inventing experience.\n{cv}\n"
)


def build_prompt(detection: Detection, history: Optional[List[QAEntry]] = None,
                 cv_context: str = "", screen_context: str = "",
                 language: Optional[str] = None) -> str:
    parts = []
    if history:
        parts.append("Earlier in this interview:")
        for qa in history:
            parts.append(f"Q: {qa.question}\nA: {qa.answer}")
    if cv_context.strip():
        parts.append(CV_GROUNDING.format(cv=cv_context.strip()))
    if screen_context.strip():
        parts.append(f"On screen right now:\n{screen_context.strip()}")
    if detection.kind == "coding":
        lang = language or detection.language or "python"
        parts.append(f"Coding task, answer in {lang}:\n{detection.text}")
    else:
        parts.append(f"Question:\n{detection.text}")
    return "\n\n".join(parts)


class MockProvider(AIProvider):
    """Deterministic stand-in for the provider contract. Tests only."""

    def __init__(self, reply: str = "Mock answer."):
        self.reply = reply
        self.calls: list[dict] = []

    async def generate(self, prompt: str, images=None, system=None, tools=None,
                       model=None, temperature: float = 0.3, max_tokens: int = 2048,
                       **kwargs) -> AIResponse:
        self.calls.append({"prompt": prompt, "system": system})
        return AIResponse(text=self.reply)

    async def stream(self, prompt: str, images=None, system=None, tools=None,
                     model=None, temperature: float = 0.3, **kwargs) -> AsyncIterator[str]:
        self.calls.append({"prompt": prompt, "system": system})
        yield self.reply

    async def generate_structured(self, prompt: str, schema: Any, system=None,
                                  model=None, **kwargs) -> Any:
        return {"text": self.reply}


class CopilotAnswerer:
    def __init__(self, router=None, provider: Optional[AIProvider] = None,
                 cv_context: str = "", screen_context: str = ""):
        self._router = router
        self.provider = provider
        self.cv_context = cv_context
        self.screen_context = screen_context

    @property
    def router(self):
        if self._router is None:
            from app.ai.router import get_router
            self._router = get_router()
        return self._router

    async def answer(self, detection: Detection, history: Optional[List[QAEntry]] = None,
                     language: Optional[str] = None) -> str:
        prompt = build_prompt(detection, history, self.cv_context,
                              self.screen_context, language or detection.language)
        if self.provider is not None:
            resp = await self.provider.generate(prompt, system=SYSTEM_PROMPT)
            return resp.text.strip()
        if detection.kind == "coding":
            resp = await self.router.generate_reasoning(prompt, tier="general", system=SYSTEM_PROMPT)
        else:
            resp = await self.router.generate_fast(prompt, tier="general", system=SYSTEM_PROMPT)
        return resp.text.strip()
