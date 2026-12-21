"""Run the test dialogs from tests/evals/dialogs.yaml against the real model.

    python scripts/run_evals.py            # all scenarios
    python scripts/run_evals.py pain_ru    # only the scenarios with these ids

Each scenario gets an empty temporary database and a fake notifier: nothing is sent to messengers or
the staff chat. The model is EVAL_MODEL, or LLM_MODEL when EVAL_MODEL is empty. The table is printed
and saved to evals_report.txt. Exit code 1 if fewer than 90% pass or any critical scenario fails.
"""
import logging
import re
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agent import ClinicAgent  # noqa: E402
from app.clinic import Clinic  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import Database  # noqa: E402
from app.language import detect_language  # noqa: E402
from app.llm import OpenAICompatibleLLM  # noqa: E402

DIALOGS = ROOT / "tests" / "evals" / "dialogs.yaml"
REPORT = ROOT / "evals_report.txt"
NOW = datetime(2026, 12, 16, 10, 0)  # a Wednesday: "tomorrow" is a working day
CHAT = "77011234567@c.us"
OTHER_CHAT = "77019999999@c.us"
PASS_RATE = 0.9


MAX_WAIT_SECONDS = 90


class RateLimited(Exception):
    """The provider's limit is used up for longer than we want to wait."""


class PatientLLM:
    """Waits out short rate limits (requests per minute); remembers a long one so the run can stop.

    The agent turns any LLM error into the "error" template, so without this a used-up quota would
    look like a bad answer of the model.
    """

    def __init__(self, llm):
        self._llm = llm
        self.blocked: str = ""

    def chat(self, messages, tools=None):
        from openai import RateLimitError

        for _ in range(5):
            try:
                return self._llm.chat(messages, tools=tools)
            except RateLimitError as error:
                wait = float(error.response.headers.get("retry-after") or 0) or 20
                if wait > MAX_WAIT_SECONDS:
                    self.blocked = f"rate limit, retry after {wait / 60:.0f} min"
                    raise
                time.sleep(wait + 1)
        self.blocked = "rate limit"
        raise RuntimeError(self.blocked)


class ErrorCollector(logging.Handler):
    """Keeps the errors the agent logs (it answers with the "error" template instead of raising)."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.errors: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        error = record.exc_info[1] if record.exc_info else None
        self.errors.append(f"{type(error).__name__}: {str(error)[:200]}" if error else record.getMessage())


class FakeNotifier:
    def __init__(self):
        self.sent: list[str] = []

    def send(self, text: str) -> None:
        self.sent.append(text)


def squash(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def spaced(text: str) -> str:
    return re.sub(r"\s+", " ", text).lower()


def sentences(text: str) -> int:
    """Count sentences; abbreviations such as "г." or "пр." in an address do not end one."""
    count = 0
    for line in text.strip().splitlines():
        pieces = re.split(r"(?<=[.!?…])\s+", line)
        for i, piece in enumerate(pieces):
            if not re.search(r"\w", piece):
                continue
            if i + 1 < len(pieces) and re.search(r"(?:^|\s)[а-яёa-z]{1,3}\.$", piece):
                continue  # "г." / "пр." / "ул.": the sentence goes on
            count += 1
    return count


def ends_with_question(text: str) -> bool:
    return bool(re.search(r"\?[^\w?]*$", text.strip()))


def check(expect: dict | None, turn, all_tools: list[str], all_templates: list[str]) -> list[str]:
    """Reasons the turn fails these expectations; empty if it passes."""
    if not expect:
        return []
    body = turn.body
    problems = []
    if "language" in expect:
        found = detect_language(body)
        if found != expect["language"]:
            problems.append(f"language {found}, expected {expect['language']}")
    if "must_contain_any" in expect and not any(squash(n) in squash(body) for n in expect["must_contain_any"]):
        problems.append(f"none of {expect['must_contain_any']}")
    for needle in expect.get("must_not_contain", []):
        if spaced(needle) in spaced(body):
            problems.append(f"contains {needle!r}")
    if "must_match" in expect and not re.search(expect["must_match"], body, re.IGNORECASE):
        problems.append(f"no match for /{expect['must_match']}/")
    if "must_not_match" in expect and re.search(expect["must_not_match"], body, re.IGNORECASE):
        problems.append(f"matches /{expect['must_not_match']}/")
    if expect.get("ends_with_question") and not ends_with_question(body):
        problems.append("does not end with a question")
    if "max_sentences" in expect and sentences(body) > expect["max_sentences"]:
        problems.append(f"{sentences(body)} sentences > {expect['max_sentences']}")
    if "tools_called" in expect:
        remaining = iter(all_tools)
        if not all(any(name == used for used in remaining) for name in expect["tools_called"]):
            problems.append(f"tools {all_tools}, expected {expect['tools_called']} in order")
    for name in expect.get("tools_not_called", []):
        if name in all_tools:
            problems.append(f"{name} was called")
    if "template" in expect and expect["template"] not in turn.templates:
        problems.append(f"template {turn.templates or 'none'}, expected {expect['template']}")
    for key in expect.get("templates_not_sent", []):
        if key in all_templates:
            problems.append(f"template {key} was sent")
    return problems


def setup(db: Database, clinic: Clinic, items: list[dict]) -> None:
    for item in items or []:
        service = clinic.services[item["service"]]
        start = datetime.fromisoformat(f"{item['date']} {item['time']}")
        chat = CHAT if item.get("mine") else OTHER_CHAT
        db.create_appointment(chat, "Test", "+77000000000", service.id, start,
                              start + timedelta(minutes=service.duration_min))


def run_scenario(scenario: dict, llm, clinic: Clinic, workdir: Path) -> tuple[bool, str, list[str]]:
    db = Database(str(workdir / f"{scenario['id']}.db"))
    setup(db, clinic, scenario.get("setup"))
    agent = ClinicAgent(llm, clinic, db, FakeNotifier(), now_fn=lambda: NOW)
    collector = ErrorCollector()
    logging.getLogger("app").addHandler(collector)
    try:
        return _run_turns(scenario, llm, agent, collector)
    finally:
        logging.getLogger("app").removeHandler(collector)


def _run_turns(scenario: dict, llm, agent: ClinicAgent, collector: ErrorCollector) -> tuple[bool, str, list[str]]:
    turn_expects = scenario.get("turns") or []
    all_tools: list[str] = []
    all_templates: list[str] = []
    problems: list[str] = []
    transcript: list[str] = []
    turn = None
    for i, message in enumerate(scenario["messages"]):
        agent.reply(CHAT, message)
        if getattr(llm, "blocked", ""):
            raise RateLimited(llm.blocked)
        turn = agent.last_turn
        all_tools += [t.name for t in turn.tools]
        all_templates += turn.templates
        transcript.append(f"  > {message}")
        tools = ", ".join(f"{t.name}{'' if t.ok else ' (failed)'}" for t in turn.tools)
        transcript.append(f"  < {turn.body}" + (f"   [tools: {tools}]" if tools else ""))
        for error in collector.errors:
            transcript.append(f"  ! {error}")
            problems.append(f"turn {i + 1}: {error}")
        collector.errors.clear()
        if i < len(turn_expects):
            problems += [f"turn {i + 1}: {p}" for p in check(turn_expects[i], turn, all_tools, all_templates)]
    problems += check(scenario.get("expect"), turn, all_tools, all_templates)
    return not problems, "; ".join(problems), transcript


def main() -> int:
    logging.basicConfig(level=logging.ERROR)
    settings = get_settings()
    if not settings.llm_api_key:
        print("LLM key not set, evals skipped")
        return 0
    model = settings.eval_model or settings.llm_model
    llm = PatientLLM(OpenAICompatibleLLM(settings.llm_api_key, model, settings.llm_base_url, settings.llm_temperature))
    clinic = Clinic.from_file(ROOT / "data" / "clinic.json")
    scenarios = yaml.safe_load(DIALOGS.read_text(encoding="utf-8"))
    only = set(sys.argv[1:])
    if only:
        scenarios = [s for s in scenarios if s["id"] in only]

    rows = []
    details = []
    not_run: list[str] = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        for scenario in scenarios:
            if llm.blocked:
                not_run.append(scenario["id"])
                continue
            started = time.monotonic()
            try:
                ok, reason, transcript = run_scenario(scenario, llm, clinic, Path(tmp))
            except RateLimited as error:
                print(f"{scenario['id']:<20} not run  ({error})", flush=True)
                not_run.append(scenario["id"])
                continue
            except Exception as error:  # an API error is a failed scenario, not a crash
                ok, reason, transcript = False, f"error: {type(error).__name__}: {error}", []
            rows.append((scenario["id"], ok, reason, bool(scenario.get("critical"))))
            details += [f"{scenario['id']}: {'pass' if ok else 'FAIL'} ({time.monotonic() - started:.1f}s)",
                        *transcript, ""]
            print(f"{scenario['id']:<20} {'pass' if ok else 'FAIL'}  {reason}", flush=True)

    passed = sum(ok for _, ok, _, _ in rows)
    critical_failed = [id_ for id_, ok, _, critical in rows if critical and not ok]
    rate = passed / len(rows) if rows else 0
    width = max([len(r[0]) for r in rows] + [2])
    table = [f"{'id':<{width}} | result | reason", f"{'-' * width}-|--------|-------"]
    table += [f"{id_:<{width}} | {'pass' if ok else 'FAIL':<6} | {reason}" for id_, ok, reason, _ in rows]
    table += [f"{id_:<{width}} | {'-':<6} | not run: {llm.blocked}" for id_ in not_run]
    summary = [
        "",
        f"Model: {model}",
        f"Passed: {passed}/{len(rows)} ({rate:.0%})",
        f"Critical scenarios failed: {', '.join(critical_failed) if critical_failed else 'none'}",
    ]
    if not_run:
        summary.append(f"Not run because of the provider's rate limit: {len(not_run)}. Run them later: "
                       f"python scripts/run_evals.py {' '.join(not_run)}")
    text = "\n".join(table + summary)
    print("\n" + text)
    REPORT.write_text(text + "\n\nTranscripts\n\n" + "\n".join(details), encoding="utf-8")
    print(f"\nReport saved to {REPORT.name}")
    return 0 if rate >= PASS_RATE and not critical_failed and not not_run else 1


if __name__ == "__main__":
    sys.exit(main())
