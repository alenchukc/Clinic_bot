import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.agent import ALREADY_GREETED, ClinicAgent, is_greeting_only
from app.clinic import Clinic
from app.config import Settings
from app.llm import LLMReply
from app.main import create_app

from .conftest import NOW, ROOT, ScriptedLLM

CHAT = "77011234567@c.us"
TG_USER = 555111


@pytest.fixture
def clinic_ru() -> Clinic:
    return Clinic.from_file(ROOT / "data" / "clinic.json")


def make_agent(llm, clinic, db, notifier, utc_now=None):
    kwargs = {"utc_now_fn": lambda: utc_now} if utc_now else {}
    return ClinicAgent(llm, clinic, db, notifier, now_fn=lambda: NOW, **kwargs)


def test_greeting_comes_from_clinic_json(clinic_ru):
    assert clinic_ru.greeting.startswith("Здравствуйте! Это онлайн-ассистент стоматологии «Дентал Плюс» 🦷\n")
    assert "«сколько стоит чистка?»" in clinic_ru.greeting and clinic_ru.greeting.endswith("Чем помочь?")
    assert "{" not in clinic_ru.greeting


@pytest.mark.parametrize("path", ["clinic.json", "clinic_en.json"])
def test_clinic_files_have_no_assistant_name(path):
    raw = (ROOT / "data" / path).read_text(encoding="utf-8")
    assert "assistant_name" not in raw
    assert "name" not in json.loads(raw)["assistant"]
    assert "Айгерим" not in raw and "Aigerim" not in raw


def test_first_hello_gets_greeting_without_llm(clinic_ru, db, notifier):
    llm = ScriptedLLM([])
    answer = make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "Привет!")
    assert answer == clinic_ru.greeting
    assert llm.calls == []
    assert db.history(CHAT, 10) == [
        {"role": "user", "content": "Привет!"},
        {"role": "assistant", "content": clinic_ru.greeting},
    ]


def test_first_question_gets_greeting_and_answer_in_one_message(clinic_ru, db, notifier):
    llm = ScriptedLLM([LLMReply(content="Чистка стоит 30 000 ₸. На какой день Вам удобно?")])
    answer = make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "Здравствуйте, сколько стоит чистка?")
    assert answer == f"{clinic_ru.greeting}\n\nЧистка стоит 30 000 ₸. На какой день Вам удобно?"
    system_messages = [m["content"] for m in llm.calls[0] if m["role"] == "system"]
    assert any("The code has already put this greeting" in m for m in system_messages)
    assert db.history(CHAT, 10)[-1] == {"role": "assistant", "content": answer}


def test_second_message_has_no_greeting(clinic_ru, db, notifier):
    llm = ScriptedLLM([LLMReply(content="Ответ один"), LLMReply(content="Ответ два")])
    agent = make_agent(llm, clinic_ru, db, notifier)
    agent.reply(CHAT, "Сколько стоит рентген?")
    second = agent.reply(CHAT, "А консультация?")
    assert second == "Ответ два"
    assert not any("The code has already put this greeting" in m["content"]
                   for m in llm.calls[1] if m["role"] == "system")
    assert [m["role"] for m in llm.calls[1]] == ["system", "user", "assistant", "system", "user"]


def test_return_after_long_pause_gets_short_greeting(clinic_ru, db, notifier):
    db.add_message(CHAT, "assistant", "earlier reply")
    later = datetime.now(timezone.utc) + timedelta(hours=13)
    llm = ScriptedLLM([LLMReply(content="Свободно 10:00 и 11:30.")])
    agent = make_agent(llm, clinic_ru, db, notifier, utc_now=later)

    assert agent.reply(CHAT, "Здравствуйте") == "С возвращением! Чем помочь?"
    assert llm.calls == []


def test_return_after_long_pause_with_question(clinic_ru, db, notifier):
    db.add_message(CHAT, "assistant", "earlier reply")
    later = datetime.now(timezone.utc) + timedelta(hours=13)
    llm = ScriptedLLM([LLMReply(content="Свободно 10:00 и 11:30.")])
    answer = make_agent(llm, clinic_ru, db, notifier, utc_now=later).reply(CHAT, "Есть время завтра?")
    assert answer == "С возвращением! Чем помочь?\n\nСвободно 10:00 и 11:30."


def test_short_pause_has_no_greeting(clinic_ru, db, notifier):
    db.add_message(CHAT, "assistant", "earlier reply")
    soon = datetime.now(timezone.utc) + timedelta(hours=11)
    llm = ScriptedLLM([LLMReply(content="Да, работаем.")])
    assert make_agent(llm, clinic_ru, db, notifier, utc_now=soon).reply(CHAT, "Привет") == "Да, работаем."


def test_system_prompt_has_clinic_and_honest_role(clinic_ru, db, notifier):
    llm = ScriptedLLM([LLMReply(content="ok")])
    make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "Где вы находитесь?")
    system = llm.calls[0][0]["content"]
    assert 'You are the online assistant of the dental clinic "Дентал Плюс"' in system
    assert "never pretend to be human and never give yourself a name" in system
    assert "assistant_name" not in system and "Айгерим" not in system
    assert "Профессиональная чистка зубов" in system and "30 000 ₸" in system
    assert "Do NOT write the confirmation text yourself" in system
    assert "Do not ask for the phone number" in system


def test_prompt_asks_phone_outside_whatsapp_and_respects_emoji_flag(db, notifier):
    data = json.loads((ROOT / "data" / "clinic.json").read_text(encoding="utf-8"))
    data["assistant"]["emoji"] = False
    clinic = Clinic(data)
    llm = ScriptedLLM([LLMReply(content="ok")])
    make_agent(llm, clinic, db, notifier).reply("tg:1", "Сколько стоит рентген?")
    system = llm.calls[0][0]["content"]
    assert "Ask for the client's name and phone number in one question" in system
    assert "Do not use emoji." in system and "You're booked ✅" not in system


def test_greeting_detection():
    for text in ["Привет", "привет!!! 😊", "Здравствуйте", "Добрый день!", "Салем", "Сәлеметсіз бе", "hi", "Hello"]:
        assert is_greeting_only(text), text
    for text in ["Привет, сколько стоит чистка?", "Здравствуйте, хочу записаться", "Привет?", "12:00", "день рождения"]:
        assert not is_greeting_only(text), text


def test_telegram_start_uses_same_greeting(clinic_ru, db, notifier):
    class Sender:
        def __init__(self):
            self.sent = []

        def send_message(self, chat_id, text, reply_markup=None):
            self.sent.append((chat_id, text, reply_markup))

    llm = ScriptedLLM([LLMReply(content="Чистка стоит 30 000 ₸.")])
    agent = make_agent(llm, clinic_ru, db, notifier)
    sender = Sender()
    app = create_app(
        Settings(telegram_webhook_secret="s"), db=db, agent=agent, clinic=clinic_ru,
        greenapi_sender=Sender(), meta_sender=Sender(), telegram_sender=sender, instagram_sender=Sender(),
    )
    client = TestClient(app)
    headers = {"X-Telegram-Bot-Api-Secret-Token": "s"}

    def update(update_id, text):
        user = {"id": TG_USER, "is_bot": False, "first_name": "Aliya"}
        return {"update_id": update_id, "message": {
            "message_id": update_id, "from": user, "chat": {"id": TG_USER, "type": "private"}, "text": text,
        }}

    client.post("/webhook/telegram", json=update(1, "/start"), headers=headers)
    assert sender.sent[0][1] == clinic_ru.greeting
    assert sender.sent[0][2]["keyboard"][0][0]["text"] == "Отправить номер телефона"

    client.post("/webhook/telegram", json=update(2, "Сколько стоит чистка?"), headers=headers)
    assert sender.sent[1][1] == "Чистка стоит 30 000 ₸."


CYRILLIC = re.compile("[\u0400-\u04ff]")


def test_prompt_is_english_and_pins_client_language(clinic, db, notifier):
    db.add_message(CHAT, "assistant", "earlier reply")
    llm = ScriptedLLM([LLMReply(content="ok")])
    make_agent(llm, clinic, db, notifier).reply(CHAT, "Can I come on Friday?")
    system = llm.calls[0][0]["content"]
    assert "Always reply in the language of the client's latest message" in system
    assert "Switch only when the client starts writing in another language" in system
    assert "Short or neutral messages" in system
    instructions, examples = system.split("\n\nExamples.", 1)
    instructions = instructions.replace(clinic.describe(), "")
    for polite_form in ('"Вы"', '"Сіз"'):
        assert polite_form in instructions
        instructions = instructions.replace(polite_form, "")
    assert not CYRILLIC.search(instructions)
    assert "Client: What's the weather tomorrow?" in examples and "Клиент: Сколько стоит чистка?" in examples
    assert not CYRILLIC.search(ALREADY_GREETED)


def test_russian_greeting_reminds_to_keep_client_language(clinic_ru, db, notifier):
    llm = ScriptedLLM([LLMReply(content="A cleaning costs 30 000 ₸.")])
    make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "Hello, how much is a cleaning?")
    system_messages = [m["content"] for m in llm.calls[0] if m["role"] == "system"]
    assert any("still reply in the client's language" in m for m in system_messages)
