"""Ask from the answer bar: Today facts with sources; a model answer only when it checks out."""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import eurogas_nexus.db.models  # noqa: F401  (registers every table)
from eurogas_nexus.application.caller import firm_caller
from eurogas_nexus.application.desk_ask import ask, topics_for
from eurogas_nexus.db.base import Base

SEED = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "seed_demo_desk.py"
NOW = datetime(2026, 11, 7, 7, tzinfo=UTC)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{tmp_path / 'desk.sqlite'}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    spec = importlib.util.spec_from_file_location("seed_demo_desk", SEED)
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    with Session(engine) as session:
        seed.seed(session, NOW)
        session.commit()
    return engine


@pytest.mark.parametrize(
    ("question", "book", "expected"),
    [
        ("what's going on with Norwegian supply this week", False, ["outages", "supply"]),
        ("why did storage withdrawal jump", False, ["supply"]),
        ("any outages at NBP?", False, ["outages", "prices"]),
        ("how is our credit with Rhinmark", True, ["book"]),
        ("how is our credit with Rhinmark", False, ["prices", "outages", "supply", "alerts"]),
        ("挪威供应怎么样", False, ["outages", "supply"]),
        ("summarise the day", False, ["prices", "outages", "supply", "alerts"]),
    ],
)
def test_topics_follow_the_question_and_the_book_needs_permission(question, book, expected):
    assert topics_for(question, book_allowed=book) == expected


def test_an_outage_question_gets_outage_lines_with_sources_and_as_of(desk):
    with Session(desk) as session:
        answer = ask(session, firm_caller(), "what outages are there", now=NOW)
    assert answer.topics == ["outages"]
    assert answer.lines and all(line.topic == "outages" for line in answer.lines)
    assert all(line.source and line.as_of for line in answer.lines)
    assert answer.answer is None and answer.basis == "facts" and answer.ai == "off"


def test_book_lines_only_for_a_caller_allowed_the_book(desk):
    with Session(desk) as session:
        hidden = ask(session, firm_caller(), "what is our position", now=NOW)
        shown = ask(session, firm_caller(), "what is our position", now=NOW, book_allowed=True)
    assert not any(line.topic == "book" for line in hidden.lines)
    assert any(line.topic == "book" for line in shown.lines)


def test_a_model_answer_is_shown_only_when_it_passes_the_checks(desk):
    with Session(desk) as session:
        facts = ask(session, firm_caller(), "what outages are there", now=NOW)
        first = facts.lines[1].text.split(":")[0]  # a facility name the facts give
        good = ask(session, firm_caller(), "what outages are there", now=NOW,
                   model=lambda _m: f"{first} is out. Simulated demo data.")
        invented = ask(session, firm_caller(), "what outages are there", now=NOW,
                       model=lambda _m: "Twelve fields are out and TTF rose 7.5 EUR/MWh.")
        advice = ask(session, firm_caller(), "what outages are there", now=NOW,
                     model=lambda _m: f"{first} is out, so buy TTF now.")
    assert good.basis == "model" and good.ai == "used" and good.answer
    assert invented.answer is None and invented.ai == "refused"
    assert advice.answer is None and advice.ai == "refused"
    assert invented.lines  # the facts still stand


def test_the_route_answers_without_a_provider(desk):
    from eurogas_nexus.api.app import create_app

    client = TestClient(create_app())
    response = client.post("/api/analysis/ask", json={"question": "what outages are there"})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["ai"] == "off" and data["lines"] and data["topics"] == ["outages"]
    assert client.post("/api/analysis/ask", json={"question": "x"}).status_code == 422


def test_ask_fact_dates_follow_the_answer_language():
    from eurogas_nexus.application.desk_ask import _day
    from eurogas_nexus.application.reports.lang import writing

    assert _day("2026-11-16") == "16 Nov"
    with writing("zh-CN"):
        assert _day("2026-11-16") == "11月16日"
        assert _day("2026-11-09T06:00:00Z") == "11月9日"


# ------------------------------------------------------------------ cargo and today (ask)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("when's the next cargo?", ["cargo"]),
        ("what is the ETA of the vessel", ["cargo"]),
        ("do we have a regas slot at Gate", ["cargo"]),
        ("what do i need to do today?", ["today"]),
        ("any deadline coming up", ["today"]),
        ("what is on the checklist", ["today"]),
        ("what is still open today", ["today"]),
        ("when is the next nomination cut-off", ["today"]),
        ("what moved today", ["prices"]),
        ("planned maintenance this week", ["outages"]),
        ("下一艘货船什么时候到港", ["cargo"]),
        ("今天有什么待办", ["today"]),
        ("今天该做什么", ["today"]),
        ("今天需要做什么", ["today"]),
        ("今天有什么要处理的", ["today"]),
    ],
)
def test_cargo_and_today_questions_get_their_own_topic(question, expected):
    assert topics_for(question, book_allowed=True) == expected


CARGO_BOARD = [
    {
        "cargo_id": "c2", "vessel_name": "Demo Beta", "destination_terminal": "Demo Gate",
        "hub": "TTF", "status": "laden", "eta_utc": "2026-11-12T06:00:00+00:00",
        "eta": {"text": "ETA from feed (the vessel feed's estimate, medium confidence)",
                "recorded_at_utc": "2026-11-07T05:00:00+00:00"},
        "slot": None, "delivered_mwh": 900000.0, "simulated": False, "months": [],
        "next": "Cover the open December volume before the slot window.",
    },
    {
        "cargo_id": "c1", "vessel_name": "Demo Alpha", "destination_terminal": "Demo Gate",
        "hub": "TTF", "status": "laden", "eta_utc": "2026-11-09T06:00:00+00:00",
        "eta": {"text": "ETA from feed (the master's notice, high confidence)",
                "recorded_at_utc": "2026-11-07T05:00:00+00:00"},
        "slot": {"window_start_utc": "2026-11-09T06:00:00+00:00",
                 "window_end_utc": "2026-11-10T06:00:00+00:00"},
        "delivered_mwh": 1050000.0, "simulated": True,
        "months": [{"hub": "TTF", "month": "2026-12", "cover_ratio": 0.62}],
        "next": "Sell the open volume at TTF.",
    },
    {"cargo_id": "c3", "vessel_name": "Demo Gamma", "error": "no_input"},
]


def test_a_cargo_question_lists_cargoes_by_eta_with_a_rule_based_headline(desk):
    with Session(desk) as session:
        answer = ask(session, firm_caller(), "when's the next cargo?", now=NOW,
                     book_allowed=True, cargo_reader=lambda _s: CARGO_BOARD)
    assert answer.topics == ["cargo"] and answer.ai == "off" and answer.basis == "facts"
    texts = [line.text for line in answer.lines]
    assert texts[0].startswith("Demo Alpha to Demo Gate (TTF)")  # soonest ETA first
    assert "simulated cargo record" in texts[0]
    assert "62% covered by paper positions for 2026-12" in texts[0]
    assert "09 Nov 06:00 UTC" in texts[0] and "the master's notice, high confidence" in texts[0]
    assert answer.simulated and "ASK_CARGO_SKIPPED:1" in answer.warnings
    assert answer.headline == (
        "Next cargo: Demo Alpha at Demo Gate, ETA 09 Nov 06:00 UTC "
        "(from feed (the master's notice, high confidence)); slot 09 Nov 06:00 UTC to "
        "10 Nov 06:00 UTC. 1 more on the way. Simulated cargo record."
    )
    # The stored suggestion is shown, attributed, but never sent to the model.
    suggestion = next(line for line in answer.lines if line.source == "cargo:c1:suggestion")
    assert suggestion.text.startswith("Demo Alpha: suggestion on record: Sell the open")
    assert not suggestion.for_model
    assert "cargo:c1:suggestion" not in answer.sources
    assert all("for_model" not in line for line in answer.as_dict()["lines"])


def test_a_cargo_question_without_book_access_reads_nothing(desk):
    with Session(desk) as session:
        answer = ask(session, firm_caller(), "when's the next cargo?", now=NOW,
                     cargo_reader=lambda _s: pytest.fail("read without portfolio.read"))
    assert answer.lines == [] and answer.headline is None
    assert "ASK_CARGO_NOT_PERMITTED" in answer.warnings and "ASK_NO_FACTS" in answer.warnings


def test_no_cargo_on_the_way_is_a_fact_not_a_default_pack(desk):
    with Session(desk) as session:
        answer = ask(session, firm_caller(), "next cargo eta", now=NOW, book_allowed=True,
                     cargo_reader=lambda _s: [])
    assert [line.topic for line in answer.lines] == ["cargo"]
    assert answer.headline == "No cargo is on the way in your books."


def _today(items, needs=()):
    return {
        "as_of": NOW.isoformat(),
        "rows": [
            {"key": "needs_me", "items": list(needs)},
            {"key": "checklist", "days": [{"gas_day": "2026-11-07", "which": "today",
                                           "items": items}]},
        ],
    }


def _step(label, at, urgency="open", step="nomination", status="to_send"):
    return {"ref": f"contract:{label}", "hub": "TTF", "label": label, "step": step,
            "status": {"status": status}, "urgency": urgency, "simulated": False,
            "deadline": {"name": "nomination cut-off", "at_utc": at}}


def test_today_lines_put_the_soonest_cut_off_first_with_time_left():
    from eurogas_nexus.application.desk_ask_facts import today_lines

    today = _today([
        _step("Later contract", "2026-11-07T14:00:00+00:00"),
        _step("First contract", "2026-11-07T08:30:00+00:00", urgency="due_soon"),
        _step("Done", "2026-11-07T07:30:00+00:00", urgency="none"),
    ])
    lines, headline = today_lines(today, None, now=NOW)
    assert lines[0].text.startswith("2 open steps")
    assert "1 of them overdue or due within" in lines[0].text
    assert lines[1].text == (
        "Nomination for First contract at TTF, gas day 2026-11-07: to send; nomination cut-off "
        "07 Nov 08:30 UTC (in 1 h 30 min), due soon."
    )
    assert lines[2].text.startswith("Nomination for Later contract")
    assert headline == ("Due first: Nomination for First contract by 07 Nov 08:30 UTC "
                        "(in 1 h 30 min); 1 more open today and tomorrow.")


def test_today_lines_add_the_stored_plan_but_keep_its_steps_from_the_model():
    from eurogas_nexus.application.desk_ask_facts import today_lines

    plan = {"plan": {"run_id": "r1", "planned_at_utc": "2026-11-07T05:00:00+00:00",
                     "simulated": True,
                     "now": {"later": 3, "steps": [
                         {"kind": "buy", "label": "TTF", "day": "2026-11-08",
                          "last_day": "2026-11-08", "mwh": 12000.0, "scheduled_mwh": 0.0,
                          "price_per_mwh": 40.5, "amount": -486000.0, "ahead": False},
                     ]}}}
    lines, headline = today_lines(_today([]), plan, now=NOW)
    header, step = lines[-2], lines[-1]
    assert header.text == ("Stored whole-book plan of 07 Nov 05:00 UTC: 1 steps to do now, "
                           "3 more on later gas days.")
    assert header.for_model and header.simulated
    assert step.text.startswith("The stored plan lists as step 1: Buy ") and not step.for_model
    assert headline.startswith("No open step with a cut-off today or tomorrow")
    assert headline.endswith(header.text)


def test_the_today_answer_is_built_from_the_checklist_when_the_model_is_off(desk):
    with Session(desk) as session:
        answer = ask(session, firm_caller(), "what do i need to do today?", now=NOW,
                     book_allowed=True, plan_reader=lambda _s: {"plan": None})
    assert answer.topics == ["today"] and answer.lines
    assert all(line.topic == "today" for line in answer.lines)
    assert answer.headline and answer.basis == "facts" and answer.ai == "off"
    assert len(answer.lines) <= 10


def test_a_refused_model_text_names_the_check_and_only_the_offending_token(desk):
    with Session(desk) as session:
        refused = ask(session, firm_caller(), "what outages are there", now=NOW,
                      model=lambda _m: "Twelve fields are out and TTF rose 7.5 EUR/MWh.")
        advice = ask(session, firm_caller(), "what outages are there", now=NOW,
                     model=lambda _m: "It is out, so buy TTF now.")
        long = ask(session, firm_caller(), "what outages are there", now=NOW,
                   model=lambda _m: " ".join(["Sentence one."] * 9))
    assert refused.refusal_check == "number" and "7.5" in refused.warnings[-1]
    assert advice.warnings[-1] == "ASK_MODEL_TEXT_REFUSED:advice:buy"
    assert long.warnings[-1] == "ASK_MODEL_TEXT_REFUSED:sentences:9 sentences"
    assert all(len(w.split(":", 2)[2]) <= 60 for w in (refused.warnings[-1], advice.warnings[-1]))


def test_the_model_sees_no_suggestion_or_plan_step_lines(desk):
    seen = []

    def model(messages):
        seen.append(messages[1]["content"])
        return None

    with Session(desk) as session:
        ask(session, firm_caller(), "next cargo", now=NOW, book_allowed=True, model=model,
            cargo_reader=lambda _s: CARGO_BOARD)
    assert seen and "Demo Alpha" in seen[0] and "suggestion" not in seen[0]
    assert "Sell" not in seen[0] and "sell" not in seen[0].lower()


def test_eta_is_an_allowed_acronym_in_model_text():
    from eurogas_nexus.application.grounding import check_grounding

    assert check_grounding("The ETA is 09 Nov.", "Demo Alpha: ETA 09 Nov 06:00 UTC.").ok


def test_five_or_more_cargoes_each_with_a_suggestion_keep_every_cargo(desk):
    board = [{**CARGO_BOARD[1], "cargo_id": f"c{n}", "vessel_name": f"Demo V{n}",
              "eta_utc": f"2026-11-{10 + n:02d}T06:00:00+00:00"} for n in range(10)]
    with Session(desk) as session:
        answer = ask(session, firm_caller(), "next cargo", now=NOW, book_allowed=True,
                     cargo_reader=lambda _s: board)
    records = [line for line in answer.lines if not line.source.endswith(":suggestion")]
    suggestions = [line for line in answer.lines if line.source.endswith(":suggestion")]
    assert [line.source for line in records] == [f"cargo:c{n}" for n in range(8)]
    assert len(suggestions) == 8
    assert answer.lines[:8] == records  # every cargo first, suggestions after


def test_an_unreadable_checklist_is_never_an_all_clear():
    from eurogas_nexus.application.desk_ask_facts import today_lines

    today = {"as_of": NOW.isoformat(), "rows": [
        {"key": "needs_me", "items": []},
        {"key": "checklist", "days": [], "populated": False,
         "empty": {"code": "checklist_unavailable", "reason": "x", "action": "y"}},
    ]}
    lines, headline = today_lines(today, None, now=NOW)
    assert lines[0].source == "checklist:unavailable"
    assert "could not be read" in headline and "No open step" not in headline
    assert "nothing else needs you" not in headline


def test_a_chinese_cargo_ratio_line_reaches_the_model_without_advice_words(desk):
    seen = []
    with Session(desk) as session:
        answer = ask(session, firm_caller(), "下一艘船货什么时候到港", language="zh-CN", now=NOW,
                     book_allowed=True, cargo_reader=lambda _s: CARGO_BOARD,
                     model=lambda m: seen.append(m) or None)
    assert seen and "纸面头寸覆盖 62%" in seen[0][1]["content"]
    assert "对冲" not in seen[0][1]["content"] and "记录在案" not in seen[0][1]["content"]
    assert answer.ai == "failed" and "ASK_MODEL_NO_REPLY" in answer.warnings


def test_a_question_with_only_withheld_lines_is_skipped_not_failed(desk):
    from eurogas_nexus.application import desk_ask_facts as facts

    plan = {"plan": {"run_id": "r1", "planned_at_utc": "2026-11-07T05:00:00+00:00",
                     "now": {"later": 0, "steps": []}}}
    calls = []
    original = facts.today_lines

    def only_withheld(today, plan_view, *, now):
        lines, headline = original(today, plan_view, now=now)
        for line in lines:
            line.for_model = False
        return lines, headline

    facts.today_lines = only_withheld
    try:
        with Session(desk) as session:
            answer = ask(session, firm_caller(), "what do i need to do today?", now=NOW,
                         book_allowed=True, plan_reader=lambda _s: plan,
                         model=lambda m: calls.append(m))
    finally:
        facts.today_lines = original
    assert answer.ai == "skipped" and not calls and "ASK_NO_MODEL_FACTS" in answer.warnings


def test_plan_steps_are_said_in_the_requested_language():
    from eurogas_nexus.application.desk_ask_facts import today_lines
    from eurogas_nexus.application.reports.lang import writing

    plan = {"plan": {"run_id": "r1", "planned_at_utc": "2026-11-07T05:00:00+00:00",
                     "currency": "EUR",
                     "now": {"later": 0, "steps": [
                         {"kind": "buy", "label": "TTF", "day": "2026-11-08",
                          "last_day": "2026-11-08", "mwh": 12000.0, "scheduled_mwh": 0.0,
                          "price_per_mwh": 40.5, "amount": -486000.0, "ahead": False}]}}}
    with writing("zh-CN"):
        lines, _ = today_lines(_today([]), plan, now=NOW)
    step = lines[-1].text
    assert step.startswith("已存计划的第1步：买入 TTF，2026-11-08") and "Buy" not in step
    assert "12,000 MWh" in step and "价格 40.500" in step and "EUR" in step
