from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.agent import ClinicAgent
from app.clinic import Clinic
from app.config import Settings
from app.language import detect_language
from app.llm import LLMReply
from app.main import create_app

from .conftest import NOW, ROOT, ScriptedLLM

CHAT = "77011234567@c.us"

RU_GREETING = (
    "Здравствуйте! Это онлайн-ассистент стоматологии «Дентал Плюс» 🦷\n"
    "Подскажу цены, свободное время и запишу на приём — например, «сколько стоит чистка?» "
    "или «запишите на завтра». Чем помочь?"
)
EN_GREETING = (
    "Hi! This is the virtual assistant of Дентал Плюс 🦷\n"
    "I can share prices, check free times and book your visit — e.g. \"How much is a cleaning?\" "
    "or \"Book me for tomorrow\". How can I help?"
)
KK_GREETING = (
    "Сәлеметсіз бе! Бұл «Дентал Плюс» стоматологиясының онлайн-көмекшісі 🦷\n"
    "Бағаларды айтып, бос уақытты тауып, қабылдауға жазып беремін. Немен көмектесейін?"
)


@pytest.fixture
def clinic_ru() -> Clinic:
    return Clinic.from_file(ROOT / "data" / "clinic.json")


def make_agent(llm, clinic, db, notifier, utc_now=None):
    kwargs = {"utc_now_fn": lambda: utc_now} if utc_now else {}
    return ClinicAgent(llm, clinic, db, notifier, now_fn=lambda: NOW, **kwargs)


def minimal(assistant: dict) -> Clinic:
    return Clinic({
        "name": "Test",
        "services": [{"id": "c", "name": "Consultation", "price": "1", "duration_min": 30}],
        "working_hours": {},
        "assistant": assistant,
    })


@pytest.mark.parametrize("text, language", [
    ("Hello!", "en"),
    ("How much is a cleaning?", "en"),
    ("Здравствуйте, сколько стоит чистка?", "ru"),
    ("Привет", "ru"),
    ("Сәлеметсіз бе", "kk"),
    ("Салем", "kk"),
    ("Тіс тазалау қанша тұрады?", "kk"),
    ("Hi, можно записаться на завтра?", "ru"),
    ("12:00", None),
    ("👋", None),
    ("", None),
])
def test_detect_language(text, language):
    assert detect_language(text) == language


@pytest.mark.parametrize("text, greeting", [
    ("Привет", RU_GREETING),
    ("Hello!", EN_GREETING),
    ("Сәлеметсіз бе", KK_GREETING),
])
def test_first_greeting_follows_language_of_first_message(clinic_ru, db, notifier, text, greeting):
    llm = ScriptedLLM([])
    assert make_agent(llm, clinic_ru, db, notifier).reply(CHAT, text) == greeting
    assert llm.calls == []


def test_greetings_have_no_assistant_name_and_say_it_is_an_assistant(clinic_ru):
    for language, marker in [("ru", "онлайн-ассистент"), ("en", "virtual assistant"), ("kk", "онлайн-көмекшісі")]:
        greeting = clinic_ru.greeting_for(language)
        assert marker in greeting
        assert "{" not in greeting and "Айгерим" not in greeting
        assert 2 <= len(greeting.splitlines()) <= 3


def test_english_question_gets_english_greeting_and_answer(clinic_ru, db, notifier):
    llm = ScriptedLLM([LLMReply(content="A cleaning costs 30 000 ₸.")])
    answer = make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "Hi, how much is a cleaning?")
    assert answer == f"{EN_GREETING}\n\nA cleaning costs 30 000 ₸."


def test_message_without_letters_gets_default_language_greeting(clinic_ru, db, notifier):
    llm = ScriptedLLM([LLMReply(content="ok")])
    answer = make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "12:00")
    assert answer == f"{RU_GREETING}\n\nok"


def test_telegram_start_uses_default_language(db, notifier):
    class Sender:
        def __init__(self):
            self.sent = []

        def send_message(self, chat_id, text, reply_markup=None):
            self.sent.append(text)

    for update_id, (path, expected) in enumerate([("clinic.json", RU_GREETING), ("clinic_en.json", None)], 1):
        clinic = Clinic.from_file(ROOT / "data" / path)
        sender = Sender()
        app = create_app(
            Settings(telegram_webhook_secret="s"), db=db, clinic=clinic,
            agent=make_agent(ScriptedLLM([]), clinic, db, notifier),
            greenapi_sender=Sender(), meta_sender=Sender(), telegram_sender=sender, instagram_sender=Sender(),
        )
        update = {"update_id": update_id, "message": {
            "message_id": update_id, "from": {"id": 40 + update_id, "is_bot": False, "first_name": "A"},
            "chat": {"id": 40 + update_id, "type": "private"}, "text": "/start",
        }}
        TestClient(app).post("/webhook/telegram", json=update, headers={"X-Telegram-Bot-Api-Secret-Token": "s"})
        assert sender.sent == [expected or clinic.greeting_for("en")]
        assert sender.sent[0].startswith("Здравствуйте!" if path == "clinic.json" else "Hi!")


def test_welcome_back_follows_language(clinic_ru, db, notifier):
    db.add_message(CHAT, "assistant", "earlier reply")
    later = datetime.now(timezone.utc) + timedelta(hours=13)
    answer = make_agent(ScriptedLLM([]), clinic_ru, db, notifier, utc_now=later).reply(CHAT, "Hi")
    assert answer == "Welcome back! How can I help?"


def test_fallback_follows_language(clinic_ru, db, notifier):
    class BrokenLLM:
        def chat(self, messages, tools=None):
            raise RuntimeError("API is down")

    db.add_message(CHAT, "assistant", "earlier reply")
    answer = make_agent(BrokenLLM(), clinic_ru, db, notifier).reply(CHAT, "Can I book for Friday?")
    assert answer == "Sorry, I can't reply right now. Our administrator will message you here shortly."


def test_prompt_tells_the_model_the_client_language(clinic_ru, db, notifier):
    llm = ScriptedLLM([LLMReply(content="ok")])
    db.add_message(CHAT, "assistant", "earlier reply")
    make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "Can I book a cleaning?")
    assert 'The client\'s language now looks like "en"' in llm.calls[0][0]["content"]


def test_texts_fall_back_to_default_language_then_english():
    clinic = minimal({"default_language": "ru", "welcome_back": "С возвращением!"})
    assert clinic.welcome_back_for("kk") == "С возвращением!"
    assert clinic.welcome_back_for("en") == "С возвращением!"
    assert clinic.fallback_for("ru") == "Sorry, I can't reply right now. Our administrator will message you here shortly."
    assert clinic.greeting_for("kk").startswith("Hi! This is the virtual assistant of Test")


def test_prompt_has_conversation_route_and_situations(clinic_ru, db, notifier):
    llm = ScriptedLLM([LLMReply(content="ok")])
    db.add_message(CHAT, "assistant", "earlier reply")
    make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "Сколько стоит чистка?")
    system = llm.calls[0][0]["content"]
    assert "Always reply in the language of the client's latest message" in system
    assert 'Never say "please call to check"' in system
    for situation in ["Price question", "Too expensive", "Fear of treatment", "Reschedule / cancel",
                      "Pain, swelling, bleeding", "Complaint, discount request", "Off-topic", "asks for a human"]:
        assert situation in system, situation
    assert "list_my_appointments" in system and "handoff_to_human with urgent=true" in system
    assert "usually 1–3 sentences" in system
