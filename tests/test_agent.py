from app.agent import ClinicAgent
from app.llm import LLMReply

from .conftest import NOW, ScriptedLLM, tool_call

CHAT = "77011234567@c.us"


def make_agent(llm, clinic, db, notifier):
    return ClinicAgent(llm, clinic, db, notifier, now_fn=lambda: NOW)


def test_full_booking_flow(clinic, db, notifier):
    llm = ScriptedLLM([
        tool_call("find_free_slots", date="2026-12-17", service_id="cleaning"),
        LLMReply(content="Tomorrow we have 09:00, 10:00 and 14:00. Which one suits you?"),
        tool_call("book_appointment", service_id="cleaning", date="2026-12-17", time="10:00",
                  patient_name="Aliya"),
    ])
    agent = make_agent(llm, clinic, db, notifier)

    first = agent.reply(CHAT, "Hi, can I get a teeth cleaning tomorrow?")
    assert "10:00" in first
    tool_messages = [m for m in llm.calls[1] if m["role"] == "tool"]
    assert '"ok": true' in tool_messages[0]["content"]

    second = agent.reply(CHAT, "Yes, 10:00 please, my name is Aliya")
    assert second == (
        "You're booked ✅\nService: Professional teeth cleaning\nDate and time: Thu, 17 Dec, 10:00\n"
        "Address: 12 Abay Avenue, Almaty\n"
        "If your plans change, just message us here and we'll reschedule or cancel."
    )
    assert len(llm.calls) == 3 and agent.last_turn.templates == ["booking_confirmed"]
    assert db.busy_intervals(NOW.date().replace(day=17))
    assert any("New booking" in s for s in notifier.sent)

    roles = [m["role"] for m in llm.calls[2]]
    assert roles == ["system", "user", "assistant", "system", "user"]


def test_system_prompt_has_date_and_clinic_data(clinic, db, notifier):
    llm = ScriptedLLM([LLMReply(content="We are open 09:00-19:00 on weekdays.")])
    make_agent(llm, clinic, db, notifier).reply(CHAT, "When are you open?")
    system = llm.calls[0][0]["content"]
    assert "2026-12-16" in system and "Wednesday" in system
    assert "Professional teeth cleaning" in system and "$60" in system


def test_llm_failure_hands_off_to_human(clinic, db, notifier):
    class BrokenLLM:
        def chat(self, messages, tools=None):
            raise RuntimeError("API is down")

    db.add_message(CHAT, "assistant", "earlier reply")
    answer = make_agent(BrokenLLM(), clinic, db, notifier).reply(CHAT, "Hello")
    assert answer == clinic.render_template("error", "en")
    assert "needs a staff member" in notifier.sent[-1]


def test_endless_tool_loop_is_cut(clinic, db, notifier):
    llm = ScriptedLLM([tool_call("list_my_appointments", call_id=f"c{i}") for i in range(10)])
    db.add_message(CHAT, "assistant", "earlier reply")
    answer = make_agent(llm, clinic, db, notifier).reply(CHAT, "loop")
    assert answer == clinic.render_template("error", "en")
    assert len(llm.calls) == 5


def test_long_messages_are_truncated(clinic, db, notifier):
    llm = ScriptedLLM([LLMReply(content="ok")])
    make_agent(llm, clinic, db, notifier).reply(CHAT, "a" * 5000)
    assert len(llm.calls[0][-1]["content"]) == 1000
