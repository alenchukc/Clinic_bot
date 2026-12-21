import io
import json
import logging
import re

import pytest

from app.agent import SYSTEM_PROMPT, ClinicAgent
from app.clinic import Clinic, format_date
from app.language import conversation_language
from app.llm import LLMReply
from app.postprocess import postprocess_reply, prices_in
from app.redact import SecretFilter

from .conftest import NOW, ROOT, ScriptedLLM, tool_call

CHAT = "77011234567@c.us"
KEYS = ["booking_confirmed", "booking_cancelled", "handoff", "urgent", "unknown", "error"]
LANGS = ["ru", "en", "kk"]
VALUES = {"service": "X", "date": "17.12.2026", "time": "10:00"}


@pytest.fixture
def clinic_ru() -> Clinic:
    return Clinic.from_file(ROOT / "data" / "clinic.json")


def make_agent(llm, clinic, db, notifier):
    db.add_message(CHAT, "assistant", "earlier reply")  # no greeting in front of the answer
    return ClinicAgent(llm, clinic, db, notifier, now_fn=lambda: NOW)


# --- templates in the clinic data ---

@pytest.mark.parametrize("path", ["clinic.json", "clinic_en.json"])
@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("lang", LANGS)
def test_every_template_renders_in_every_language(path, key, lang):
    clinic = Clinic.from_file(ROOT / "data" / path)
    raw = json.loads((ROOT / "data" / path).read_text(encoding="utf-8"))
    assert raw["templates"][key][lang]
    text = clinic.render_template(key, lang, **VALUES)
    assert "{" not in text and "}" not in text
    assert text == clinic.render_template(key, lang, **VALUES).strip()


def test_template_fills_clinic_fields(clinic_ru):
    assert "+7 700 000 00 00" in clinic_ru.render_template("urgent", "ru")
    assert "г. Алматы, пр. Абая, 12" in clinic_ru.render_template("booking_confirmed", "ru", **VALUES)


def test_template_language_falls_back_to_default_then_english():
    data = {
        "name": "Test", "working_hours": {}, "assistant": {"default_language": "ru"},
        "services": [{"id": "c", "name": "C", "price": "1", "duration_min": 30}],
        "templates": {"handoff": {"ru": "Передано", "en": "Passed on"}, "unknown": {"en": "Checking"}},
    }
    clinic = Clinic(data)
    assert clinic.render_template("handoff", "kk") == "Передано"
    assert clinic.render_template("unknown", "kk") == "Checking"
    assert clinic.render_template("error", "ru").startswith("Sorry")


def test_unknown_placeholder_is_kept_and_logged(clinic_ru, caplog):
    clinic_ru.templates["handoff"]["ru"] = "Передано {nobody}"
    with caplog.at_level(logging.WARNING):
        assert clinic_ru.render_template("handoff", "ru") == "Передано {nobody}"
    assert "nobody" in caplog.text


def test_date_format():
    day = NOW.date().replace(day=22)
    assert format_date(day, "ru") == "22.12.2026"
    assert format_date(day, "kk") == "22.12.2026"
    assert format_date(day, "en") == "Tue, 22 Dec"


# --- critical messages are sent by the code ---

def test_successful_booking_sends_template_not_model_text(clinic_ru, db, notifier):
    llm = ScriptedLLM([
        tool_call("book_appointment", service_id="consultation", date="2026-12-17", time="10:30",
                  patient_name="Алия"),
        LLMReply(content="Готово, ждём Вас!"),
    ])
    agent = make_agent(llm, clinic_ru, db, notifier)
    answer = agent.reply(CHAT, "Да, подтверждаю")
    assert answer == (
        "Вы записаны ✅\nУслуга: Консультация стоматолога\nДата и время: 17.12.2026, 10:30\n"
        "Адрес: г. Алматы, пр. Абая, 12\nЕсли планы изменятся, просто напишите сюда — перенесём или отменим."
    )
    assert len(llm.calls) == 1
    assert db.history(CHAT, 10)[-1] == {"role": "assistant", "content": answer}


def test_taken_time_sends_no_template_and_model_offers_another(clinic_ru, db, notifier):
    db.create_appointment("other@c.us", "Б", "+77000000001", "consultation",
                          NOW.replace(day=17, hour=10, minute=30), NOW.replace(day=17, hour=11))
    llm = ScriptedLLM([
        tool_call("book_appointment", service_id="consultation", date="2026-12-17", time="10:30",
                  patient_name="Алия"),
        LLMReply(content="Это время уже занято. Свободно 11:00 или 11:30, какое подходит?"),
    ])
    agent = make_agent(llm, clinic_ru, db, notifier)
    answer = agent.reply(CHAT, "Да")
    assert answer == "Это время уже занято. Свободно 11:00 или 11:30, какое подходит?"
    assert agent.last_turn.templates == []
    assert not agent.last_turn.tools[0].ok


def test_cancellation_sends_template(clinic_ru, db, notifier):
    appointment_id = db.create_appointment(CHAT, "Алия", "+77011234567", "xray",
                                           NOW.replace(day=18, hour=12), NOW.replace(day=18, hour=12, minute=30))
    llm = ScriptedLLM([tool_call("cancel_appointment", appointment_id=appointment_id)])
    answer = make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "Да, отмените")
    assert answer == ("Запись отменена: Рентген зубов, 18.12.2026, 12:00. "
                      "Если захотите записаться снова, напишите сюда.")


def test_urgent_handoff_sends_urgent_template(clinic_ru, db, notifier):
    llm = ScriptedLLM([tool_call("handoff_to_human", reason="client in pain", urgent=True)])
    agent = make_agent(llm, clinic_ru, db, notifier)
    answer = agent.reply(CHAT, "Очень болит зуб")
    assert answer == clinic_ru.render_template("urgent", "ru")
    assert "+7 700 000 00 00" in answer and "URGENT" in notifier.sent[-1]


def test_urgent_reason_without_flag_still_sends_urgent(clinic_ru, db, notifier):
    llm = ScriptedLLM([tool_call("handoff_to_human", reason="Swelling and bleeding after extraction")])
    agent = make_agent(llm, clinic_ru, db, notifier)
    agent.reply(CHAT, "Кровь идёт")
    assert agent.last_turn.templates == ["urgent"]


def test_plain_handoff_sends_handoff_template(clinic_ru, db, notifier):
    llm = ScriptedLLM([tool_call("handoff_to_human", reason="wants a discount")])
    answer = make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "Позовите человека")
    assert answer == "Ваш вопрос передан администратору — он ответит здесь в рабочее время."


@pytest.mark.parametrize("text, lang", [
    ("Позовите администратора", "ru"),
    ("Call a manager please", "en"),
    ("Әкімшіні шақырыңызшы", "kk"),
])
def test_template_language_follows_client(clinic_ru, db, notifier, text, lang):
    llm = ScriptedLLM([tool_call("handoff_to_human", reason="asks for a person")])
    answer = make_agent(llm, clinic_ru, db, notifier).reply(CHAT, text)
    assert answer == clinic_ru.render_template("handoff", lang)


def test_short_reply_keeps_language_of_earlier_messages(clinic_ru, db, notifier):
    llm = ScriptedLLM([
        LLMReply(content="Tomorrow 10:00 or 11:00 are free. Which one suits you?"),
        tool_call("book_appointment", service_id="consultation", date="2026-12-17", time="10:00",
                  patient_name="Aliya"),
    ])
    agent = make_agent(llm, clinic_ru, db, notifier)
    agent.reply(CHAT, "Can I see a dentist tomorrow at 10:00? I'm Aliya")
    answer = agent.reply(CHAT, "да")
    assert answer.startswith("You're booked ✅\nService: Consultation with a dentist\nDate and time: Thu, 17 Dec, 10:00")


def test_conversation_language():
    assert conversation_language("10:30", ["How much?"], "ru") == "en"
    assert conversation_language("да", ["How much?"], "ru") == "en"
    assert conversation_language("5", [], "ru") == "ru"
    assert conversation_language("а пломба?", ["How much?"], "en") == "ru"
    assert conversation_language("Тісім ауырып тұр", [], "ru") == "kk"


def test_model_reply_goes_through_postprocess(clinic_ru, db, notifier):
    llm = ScriptedLLM([LLMReply(content="**Чистка** стоит 30 000 ₸.\n\n\n- Записать Вас?")])
    answer = make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "Сколько стоит чистка?")
    assert answer == "Чистка стоит 30 000 ₸.\n\n• Записать Вас?"


def test_invented_price_is_blocked_and_staff_notified(clinic_ru, db, notifier, caplog):
    llm = ScriptedLLM([LLMReply(content="Имплант стоит 150 000 ₸. Записать?")])
    agent = make_agent(llm, clinic_ru, db, notifier)
    with caplog.at_level(logging.WARNING):
        answer = agent.reply(CHAT, "Сколько стоит имплант?")
    assert answer == "Уточню этот вопрос у администратора — он ответит здесь."
    assert "needs a staff member" in notifier.sent[-1]
    assert "150 000" in caplog.text and CHAT in caplog.text


def test_empty_model_reply_gives_error_template(clinic_ru, db, notifier):
    llm = ScriptedLLM([LLMReply(content="   ")])
    answer = make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "Сколько стоит чистка?")
    assert answer == clinic_ru.render_template("error", "ru")


def test_empty_message_gets_question_without_llm(clinic_ru, db, notifier):
    llm = ScriptedLLM([])
    assert make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "") == "Чем могу помочь?"
    assert llm.calls == []


def test_first_emoji_only_message_gets_greeting(clinic_ru, db, notifier):
    llm = ScriptedLLM([])
    agent = ClinicAgent(llm, clinic_ru, db, notifier, now_fn=lambda: NOW)
    assert agent.reply(CHAT, "🙂") == clinic_ru.greeting
    assert llm.calls == []


# --- system prompt ---

def test_system_prompt_has_patterns_and_rules():
    assert "RESPONSE PATTERNS" in SYSTEM_PROMPT and "FORMAT RULES" in SYSTEM_PROMPT
    assert "{assistant_name}" not in SYSTEM_PROMPT


def test_few_shot_prices_come_from_clinic_data(clinic_ru, db, notifier):
    llm = ScriptedLLM([LLMReply(content="ok")])
    make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "Привет, сколько стоит?")
    system = llm.calls[0][0]["content"]
    examples = system.split("\n\nExamples.", 1)[1]
    assert "Профессиональная чистка зубов стоит 30 000 ₸" in examples
    assert "консультации за 7 000 ₸" in examples
    assert re.search("[әіңғүұқөһ]", examples)  # a Kazakh example
    assert "Client: Can I book a consultation for tomorrow?" in examples
    for amount in prices_in(examples):
        assert amount in clinic_ru.allowed_amounts()


# --- postprocess_reply ---

def test_markdown_is_removed(clinic_ru):
    text, warnings = postprocess_reply("## Цены\n**Чистка** — `30 000 ₸`\n* Рентген\n- Пломба\n__ok__", clinic_ru, "ru")
    assert text == "Цены\nЧистка — 30 000 ₸\n• Рентген\n• Пломба\nok"
    assert warnings == []


def test_blank_lines_are_collapsed(clinic_ru):
    assert postprocess_reply("  Раз\n\n\n\nДва  ", clinic_ru, "ru")[0] == "Раз\n\nДва"


@pytest.mark.parametrize("text", [
    "Чистка стоит 30 000 ₸.", "Пломба от 25 000 тенге.", "Отбеливание 75000 тг", "Консультация 7 000 KZT",
    "Время: 10:30, 11:00. Записать?", "Позвоните 103 или +7 700 000 00 00",
])
def test_real_prices_pass(clinic_ru, text):
    assert postprocess_reply(text, clinic_ru, "ru") == (text, [])


def test_invented_price_turns_into_unknown(clinic_ru):
    text, warnings = postprocess_reply("Имплант стоит 70 000 ₸.", clinic_ru, "ru")
    assert text == clinic_ru.render_template("unknown", "ru")
    assert warnings == ["unknown_price: 70000"]


def test_same_sum_in_different_spelling(clinic_ru):
    assert prices_in("70 000 ₸") == prices_in("70000 тг") == prices_in("70\u00a0000 тенге") == [70000]


def test_dollar_prices(clinic):
    assert postprocess_reply("A cleaning is $60.", clinic, "en")[1] == []
    assert postprocess_reply("An implant is $900.", clinic, "en")[0] == clinic.render_template("unknown", "en")
    assert prices_in("60 USD, USD 150") == [60, 150]


def test_empty_reply_turns_into_error(clinic_ru):
    assert postprocess_reply("", clinic_ru, "en") == (clinic_ru.render_template("error", "en"), ["empty"])
    assert postprocess_reply("**  **", clinic_ru, "ru")[0] == clinic_ru.render_template("error", "ru")


# --- secrets in logs ---

def test_secrets_are_masked_in_logs_and_exceptions():
    token = "TEST-ONLY-fake-bot-token-0001"
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(SecretFilter([token, "gsk_" + "k" * 30, "short"]))
    logger = logging.getLogger("test.redact")
    logger.addHandler(handler)
    try:
        try:
            raise RuntimeError(f"POST https://api.telegram.org/bot{token}/sendMessage failed")
        except RuntimeError:
            logger.exception("call with key %s failed", "gsk_" + "k" * 30)
    finally:
        logger.removeHandler(handler)
    out = stream.getvalue()
    assert token not in out and "gsk_kkkk" not in out
    assert "***" in out and "sendMessage failed" in out


# --- language guard ---

def test_language_hint_comes_right_before_the_client_message(clinic_ru, db, notifier):
    llm = ScriptedLLM([LLMReply(content="A cleaning costs 30 000 ₸. Which day suits you?")])
    make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "How much is cleaning?")
    hint = llm.calls[0][-2]
    assert hint["role"] == "system" and "reply in that language, not in Russian" in hint["content"]


def test_reply_in_wrong_language_is_rewritten_once(clinic_ru, db, notifier):
    llm = ScriptedLLM([
        LLMReply(content="Профессиональная чистка стоит 30 000 ₸. На какой день Вам удобно?"),
        LLMReply(content="A professional cleaning costs 30 000 ₸. Which day suits you?"),
    ])
    agent = make_agent(llm, clinic_ru, db, notifier)
    answer = agent.reply(CHAT, "How much is cleaning?")
    assert answer == "A professional cleaning costs 30 000 ₸. Which day suits you?"
    assert "not in English" in llm.calls[1][-1]["content"]
    assert agent.last_turn.warnings == ["language_retry: ru -> en"]


def test_short_reply_is_not_judged_by_language(clinic_ru, db, notifier):
    llm = ScriptedLLM([LLMReply(content="ok")])
    assert make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "Сколько стоит?") == "ok"
    assert len(llm.calls) == 1


def test_booking_without_clear_yes_is_refused(clinic_ru, db, notifier):
    llm = ScriptedLLM([
        tool_call("book_appointment", service_id="consultation", date="2026-12-17", time="10:30",
                  patient_name="Ален"),
        LLMReply(content="Консультация 17.12 в 10:30, Ален. Подтверждаете?"),
    ])
    agent = make_agent(llm, clinic_ru, db, notifier)
    answer = agent.reply(CHAT, "Ален, +7 700 000 00 00")
    assert answer == "Консультация 17.12 в 10:30, Ален. Подтверждаете?"
    assert agent.last_turn.templates == [] and not db.appointments_for_chat(CHAT, after=NOW)
    assert "has not confirmed" in llm.calls[1][-1]["content"]


@pytest.mark.parametrize("text, ok", [
    ("Да", True), ("да, подтверждаю", True), ("Yes please", True), ("ok", True), ("Иә", True), ("👍", True),
    ("Ален, +7 700 000 00 00", False), ("10:30", False), ("Запишите на завтра в 10:30", False), ("Даже не знаю", False),
])
def test_confirmation_words(text, ok):
    from app.tools import is_confirmation
    assert is_confirmation(text) is ok


def test_booking_asks_service_before_name(clinic_ru, db, notifier):
    llm = ScriptedLLM([LLMReply(content="ok")])
    make_agent(llm, clinic_ru, db, notifier).reply(CHAT, "Хочу записаться")
    system = llm.calls[0][0]["content"]
    assert "Booking order: 1) the service" in system
    assert "Never ask for the name or phone before the service, the day and the time are chosen" in system
    assert "Клиент: Хочу записаться" in system and "• Отбеливание зубов" in system
