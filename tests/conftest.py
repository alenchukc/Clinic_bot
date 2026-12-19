import json
from datetime import datetime
from pathlib import Path

import pytest

from app.clinic import Clinic
from app.db import Database
from app.llm import LLMReply, ToolCall

ROOT = Path(__file__).resolve().parents[1]

NOW = datetime(2026, 12, 16, 10, 0)


class FakeNotifier:
    def __init__(self):
        self.sent: list[str] = []

    def send(self, text: str) -> None:
        self.sent.append(text)


class ScriptedLLM:
    def __init__(self, replies: list[LLMReply]):
        self.replies = list(replies)
        self.calls: list[list[dict]] = []

    def chat(self, messages, tools=None):
        self.calls.append([dict(m) for m in messages])
        return self.replies.pop(0)


def tool_call(name: str, call_id: str = "call_1", **args) -> LLMReply:
    return LLMReply(content=None, tool_calls=[ToolCall(id=call_id, name=name, arguments=json.dumps(args))])


@pytest.fixture
def clinic() -> Clinic:
    return Clinic.from_file(ROOT / "data" / "clinic_en.json")


@pytest.fixture
def db(tmp_path) -> Database:
    return Database(str(tmp_path / "test.db"))


@pytest.fixture
def notifier() -> FakeNotifier:
    return FakeNotifier()
