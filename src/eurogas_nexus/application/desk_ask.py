"""Ask from the answer bar: a desk question answered from the facts the desk already holds.

A trader types a question into the search bar ("what's going on with Norwegian supply this
week", "why did storage withdrawal jump") and presses Enter. The answer is built in three
steps, each one an existing part of the product:

1. **Facts.** The Today read (``application/desk_today.build_today``) for this caller: prices
   and day change, outages, alerts, storage and the NW Europe balance, and the book and the
   tightest limit when the caller may read the book. Every figure there already carries its
   unit, as-of time and simulated flag, and is what the caller may see on its own page. The
   facts are written as short desk lines, each with its source and as-of, and only the topics
   the question is about are kept (all market topics when it names none).
2. **Answer.** When the deployment enables the model and the caller holds the analysis
   capability, the model answers under ``ai_style.ANSWER_RULES`` from exactly those lines
   (``ai_payloads.ask_payload``: the question, the lines, ``S1`` source aliases, the
   simulated flag; no identifiers). Its text is shown only if it passes
   ``ai_style.answer_verdict`` (length, no advice to trade or nominate, no number, hub, unit,
   direction or source the facts lack: ``application/grounding``). Otherwise the fact lines
   stand on their own and the reply says why.
3. **Record.** Every model call is audited under the caller's identity, as "Why?" and the
   brief are.

Nothing here writes data, executes anything or reads a figure the caller cannot already see.

答案栏提问：以"今日概览"中调用者可见的事实（带来源与时间）为依据，模型仅可在
ai_style 规则与 grounding 校验通过时给出简答，否则只显示事实行。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from eurogas_nexus.application.caller import Caller

#: What a question is about, by the words it uses (English and Chinese). A question that
#: names no topic gets every market topic; the book is only ever included when asked for.
TOPIC_WORDS: dict[str, tuple[str, ...]] = {
    "outages": (
        "outage", "maintenance", "remit", "umm", "trip", "offline", "unavailab", "shut",
        "停运", "检修", "故障", "中断",
    ),
    "supply": (
        "norway", "norwegian", "landing", "lng", "send-out", "sendout", "supply", "storage",
        "withdraw", "inject", "balance", "flow", "fill", "inventory", "demand",
        "挪威", "液化", "供应", "储气", "库存", "注气", "采气", "流量", "平衡", "需求",
    ),
    "prices": (
        "price", "ttf", "nbp", "peg", "ztp", "psv", "curve", "front month", "move",
        "rall", "fell", "fall", "drop", "rise", "rose", "market",
        "价格", "价", "上涨", "下跌", "市场",
    ),
    "alerts": ("alert", "warning", "告警", "预警"),
    "cargo": (
        "cargo", "vessel", "ship|", "ships|", "tanker", "eta|", "etas|", "arriv", "slot", "berth",
        "regas",
        "send-out", "sendout", "discharg", "laden",
        "货船", "船货", "船期", "到港", "靠泊", "槽位", "再气化", "船舶",
    ),
    "today": (
        "to do|", "todo", "to-do", "need to do", "deadline", "due|", "cut-off", "cutoff",
        "nominat", "checklist", "plan|", "plans|", "next step", "待办", "截止", "提名",
        "清单", "计划", "下一步",
    ),
    "book": (
        "position", "book", "long", "short", "exposure", "credit", "limit", "mandate",
        "headroom", "counterpart", "p&l", "pnl", "hedge",
        "头寸", "敞口", "信用", "限额", "盈亏", "对冲", "账簿",
    ),
}
MARKET_TOPICS = ("prices", "outages", "supply", "alerts")
MAX_LINES_PER_TOPIC = 5
#: Cargo and today lines are kept up to their own caps (``desk_ask_facts``): one line per
#: cargo (8 records, then up to 8 suggestions), and the checklist's summary, steps, other items
#: and the stored plan.
TOPIC_CAPS = {"cargo": 16, "today": 10}
#: "today" alone is a time word, not a topic ("what moved today"): with one of these it asks
#: what is still to be done.
_TODAY_TASK = re.compile(
    r"\b(?:do|need|needs|must|should|have to|left|remaining|open|pending|outstanding|agenda|"
    r"to-?dos?)\b")
_TODAY_TASK_ZH = ("要做", "该做", "做什么", "需要做", "要处理", "需要处理", "待办", "待处理", "待")
MAX_DETAIL_CHARS = 60
MAX_QUESTION_CHARS = 500


@dataclass
class FactLine:
    topic: str
    text: str
    source: str
    as_of: str | None
    simulated: bool = False
    #: False for a line shown to the reader but not sent to the model (a stored suggestion or
    #: plan step, whose words the advice check would let the model repeat).
    for_model: bool = True
    #: The source system the line's figure was read from, where it is licensed market data
    #: (a hub close): what the licence check before the model call reads (``ai_licence``).
    family: str | None = None


REFUSED_WARNING = "ASK_MODEL_TEXT_REFUSED"


@dataclass
class Answer:
    question: str
    topics: list[str]
    answer: str | None
    basis: str  # "model" when the checked model text is shown, else "facts"
    ai: str  # "used", "off" (no model for this caller/deployment), "refused", "failed", "skipped"
    lines: list[FactLine]
    sources: list[str]
    simulated: bool
    as_of: str
    warnings: list[str] = field(default_factory=list)
    #: The rule-based answer to a cargo or today question, built from the fact lines (never
    #: from the model): what the reader sees when the AI text is off, refused or missing.
    headline: str | None = None

    def as_dict(self) -> dict[str, Any]:
        data = dict(self.__dict__)
        data["lines"] = [
            {key: value for key, value in line.__dict__.items() if key != "for_model"}
            for line in self.lines
        ]
        return data

    @property
    def refusal_check(self) -> str | None:
        """The check that refused the model text, from its warning."""

        for warning in self.warnings:
            if warning.startswith(REFUSED_WARNING + ":"):
                return warning.split(":", 2)[1]
        return None


ModelCall = Callable[[list[dict[str, str]]], str | None]


def _says(text: str, word: str) -> bool:
    """Whether ``text`` uses ``word``: Latin words from a word start (a trailing ``|`` means
    the whole word), Chinese anywhere."""

    if not word.isascii():
        return word in text
    if word.endswith("|"):
        return re.search(r"(?<![a-z])" + re.escape(word[:-1]) + r"(?![a-z])", text) is not None
    return re.search(r"(?<![a-z])" + re.escape(word), text) is not None


def topics_for(question: str, *, book_allowed: bool) -> list[str]:
    """The topics a question is about, in a fixed order; the market topics when none."""

    text = question.lower()
    found = [topic for topic, words in TOPIC_WORDS.items() if any(_says(text, w) for w in words)]
    if "today" not in found and (_says(text, "today") or "今天" in text or "今日" in text):
        if _TODAY_TASK.search(text) or any(word in text for word in _TODAY_TASK_ZH):
            found.append("today")
    # Norwegian supply is read net of REMIT outages, so a Norway question gets them too.
    if ("norw" in text or "挪威" in text) and "outages" not in found:
        found.insert(0, "outages")
    found = [topic for topic in TOPIC_WORDS if topic in found]
    if not book_allowed:
        found = [topic for topic in found if topic != "book"]
    return found or list(MARKET_TOPICS)


def ask(
    session,
    caller: Caller,
    question: str,
    *,
    language: str = "en",
    model: ModelCall | None = None,
    book_allowed: bool = False,
    balance_reader: Callable[[], dict | None] | None = None,
    cargo_reader: Callable[[Any], list[dict]] | None = None,
    plan_reader: Callable[[Any], dict | None] | None = None,
    now: datetime | None = None,
) -> Answer:
    """Answer ``question`` from the caller's Today facts, with the model when it may be used.

    ``cargo_reader(session)`` returns the cargo board's lines and ``plan_reader(session)`` the
    stored whole-book plan; both are given only for a caller who may read the book, and both
    read under that caller's book scope.
    """

    from eurogas_nexus.application.desk_today import build_today

    now = now or datetime.now(UTC)
    question = question.strip()[:MAX_QUESTION_CHARS]
    topics = topics_for(question, book_allowed=book_allowed)
    today = build_today(session, caller, now=now, balance_reader=balance_reader)
    warnings = list(today.get("warnings") or [])
    lines = [
        line
        for line in fact_lines(today, book_allowed=book_allowed, language=language)
        if line.topic in topics
    ]
    headlines = []
    for topic, line_set, headline in _routine_topics(
        session, today, topics, language=language, now=now, book_allowed=book_allowed,
        cargo_reader=cargo_reader, plan_reader=plan_reader, warnings=warnings,
    ):
        lines += line_set[: TOPIC_CAPS[topic]]
        headlines.append(_zh_dates(headline) if language.lower().startswith("zh") else headline)
    simulated = any(line.simulated for line in lines)
    model_lines = [line for line in lines if line.for_model]
    withheld: set[str] = set()
    if model is not None:
        # A close whose licence does not let it go to any configured model provider is shown
        # to the reader and kept off the payload (application/ai_licence).
        from eurogas_nexus.application.ai_licence import withheld as licence_withheld

        withheld = licence_withheld({line.family for line in model_lines if line.family})
        model_lines = [line for line in model_lines if line.family not in withheld]
    sources = sorted({line.source for line in model_lines})
    answer = Answer(
        question=question,
        topics=topics,
        answer=None,
        basis="facts",
        ai="off" if model is None else "failed",
        lines=lines,
        sources=sources,
        simulated=simulated,
        as_of=now.isoformat(),
        warnings=warnings,
        headline=" ".join(text for text in headlines if text) or None,
    )
    if withheld:
        answer.warnings.append("ASK_LICENSED_FACTS_WITHHELD:" + ",".join(sorted(withheld)))
    if model is None or not lines:
        if not lines:
            answer.warnings.append("ASK_NO_FACTS")
        return answer
    if not model_lines:
        answer.ai = "skipped"
        answer.warnings.append("ASK_NO_MODEL_FACTS")
        return answer

    from eurogas_nexus.application.ai_payloads import ask_messages
    from eurogas_nexus.application.ai_style import answer_verdict

    messages = ask_messages(question, model_lines, simulated=simulated, language=language)
    from eurogas_nexus.application.ai_licence import declare_check_to, declare_to

    # The licence stage of ai_call.ask_model checks these again before anything leaves.
    declare_to(model, {line.family for line in model_lines if line.family})
    declare_check_to(model, lambda text: answer_verdict(
        text, evidence_text=messages[1]["content"], simulated=simulated, language=language))
    content = model(messages)
    if not content:
        answer.warnings.append("ASK_MODEL_NO_REPLY")
        return answer
    verdict = answer_verdict(content, evidence_text=messages[1]["content"], simulated=simulated,
                             language=language)
    if not verdict.ok:
        answer.ai = "refused"
        answer.warnings.append(
            f"{REFUSED_WARNING}:{verdict.check}:{_offending_token(verdict.detail)}"
        )
        return answer
    answer.answer = content.strip()
    answer.basis = "model"
    answer.ai = "used"
    return answer


def _offending_token(detail: str) -> str:
    """The token a check refused, bounded: the part of the detail after its explanation
    ("unit not in the evidence: GWh" gives "GWh"), on one line."""

    token = " ".join((detail or "").rsplit(": ", 1)[-1].split())
    return token[:MAX_DETAIL_CHARS]


def _routine_topics(session, today, topics, *, language, now, book_allowed, cargo_reader,
                    plan_reader, warnings):
    """``(topic, lines, headline)`` for the cargo and today topics the question is about."""

    from eurogas_nexus.application import desk_ask_facts as facts
    from eurogas_nexus.application.reports.lang import writing

    as_of = now.isoformat()
    if "cargo" in topics:
        plans: list[dict] = []
        if not book_allowed:
            warnings.append("ASK_CARGO_NOT_PERMITTED")
        elif cargo_reader is not None:
            try:
                plans = list(cargo_reader(session) or [])
            except Exception as exc:  # noqa: BLE001 - the other topics stand
                warnings.append(f"ASK_CARGO_UNAVAILABLE:{exc.__class__.__name__}")
                plans = None
        if plans is not None and book_allowed and cargo_reader is not None:
            with writing(language):
                line_set, headline, skipped = facts.cargo_lines(plans, as_of=as_of)
            if skipped:
                warnings.append(f"ASK_CARGO_SKIPPED:{skipped}")
            yield "cargo", _localised(line_set, language), headline
    if "today" in topics:
        plan = None
        if book_allowed and plan_reader is not None:
            try:
                plan = plan_reader(session)
            except Exception as exc:  # noqa: BLE001 - the checklist stands without it
                warnings.append(f"ASK_PLAN_UNAVAILABLE:{exc.__class__.__name__}")
        with writing(language):
            line_set, headline = facts.today_lines(today, plan, now=now)
        yield "today", _localised(line_set, language), headline


def _localised(lines: list[FactLine], language: str) -> list[FactLine]:
    if language.lower().startswith("zh"):
        for line in lines:
            line.text = _zh_dates(line.text)
    return lines


# ------------------------------------------------------------------------------ fact lines


def _day(value: str | None) -> str:
    """``15 Nov`` from an ISO date or instant; the input when it is not a date."""

    if not value:
        return T("n/a", "无")
    try:
        parsed = (
            date.fromisoformat(value)
            if len(value) == 10
            else datetime.fromisoformat(value.replace("Z", "+00:00"))
        )
    except ValueError:
        return value
    return T(f"{parsed:%d %b}", f"{parsed.month}月{parsed.day}日")


def _number(value: float, decimals: int) -> str:
    return f"{value:,.{decimals}f}"


def _price_decimals(unit: str) -> int:
    return 3 if unit.endswith("/MWh") else 2


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_DAY_MONTH = re.compile(r"\b(\d{1,2}) (" + "|".join(_MONTHS) + r")\b")


def _zh_dates(text: str) -> str:
    """``15 Nov`` as ``11月15日``: a Chinese answer writes the month as a number, which the
    number check must find in the facts it was given."""

    return _DAY_MONTH.sub(lambda m: f"{_MONTHS.index(m.group(2)) + 1}月{int(m.group(1))}日", text)


def fact_lines(
    today: dict[str, Any], *, book_allowed: bool, language: str = "en"
) -> list[FactLine]:
    """The Today read as desk lines, each with its topic, source and as-of."""

    from eurogas_nexus.application.reports.lang import writing

    rows = {row.get("key"): row for row in today.get("rows") or []}
    out: list[FactLine] = []
    changes = rows.get("changes") or {}
    # The lines are the answer's fallback and its evidence list: in the interface's language.
    with writing(language):
        out += _price_lines(rows.get("key_figures") or {})
        out += _outage_lines(changes.get("outages") or {})
        out += _alert_lines(changes.get("alerts") or {})
        out += _supply_lines(rows.get("fundamentals") or {})
        if book_allowed:
            out += _book_lines(rows.get("key_figures") or {}, rows.get("book") or {})
    by_topic: dict[str, int] = {}
    kept = []
    for line in out:
        by_topic[line.topic] = by_topic.get(line.topic, 0) + 1
        if by_topic[line.topic] <= MAX_LINES_PER_TOPIC:
            kept.append(line)
    if language.lower().startswith("zh"):
        for line in kept:
            line.text = _zh_dates(line.text)
    return kept


def _price_lines(key_figures: dict[str, Any]) -> list[FactLine]:
    lines = []
    for price in key_figures.get("prices") or []:
        if price.get("value") is None:
            continue
        unit = str(price.get("unit") or "")
        decimals = _price_decimals(unit)
        text = T(f"{price.get('label')} {_number(price['value'], decimals)} {unit} "
                 f"(close {_day(price.get('close_day'))})",
                 f"{price.get('label')} {_number(price['value'], decimals)} {unit}"
                 f"（收盘 {_day(price.get('close_day'))}）")
        if price.get("day_change") is not None:
            text += T(f", {price['day_change']:+.{decimals}f} on the day",
                      f"，日变化{price['day_change']:+.{decimals}f}")
        if price.get("simulated"):
            text += T(", simulated price, not a market price", "，模拟价格，非市场价格")
        lines.append(FactLine("prices", text + T(".", "。"), f"price:{price.get('hub')}",
                              price.get("as_of"), bool(price.get("simulated")),
                              family=str(price.get("source") or "") or None))
    return lines


def _outage_lines(outages: dict[str, Any]) -> list[FactLine]:
    counts = outages.get("counts") or {}
    if not counts:
        return []
    lines = [
        FactLine(
            "outages",
            T(f"{counts.get('active', 0)} outages active now and {counts.get('scheduled', 0)} "
              f"scheduled in the next {outages.get('horizon_days', 14)} days (REMIT).",
              f"目前有{counts.get('active', 0)}处停运，未来{outages.get('horizon_days', 14)}天"
              f"计划{counts.get('scheduled', 0)}处（REMIT）。"),
            "remit:counts",
            outages.get("as_of"),
            any(item.get("simulated") for item in outages.get("items") or []),
        )
    ]
    for item in outages.get("items") or []:
        size = item.get("unavailable")
        amount = (T(f"{_number(size, 0)} {item.get('unit') or ''} unavailable",
                    f"不可用{_number(size, 0)} {item.get('unit') or ''}") if size is not None
                  else T("capacity offline not stated", "未说明停运容量"))
        until = (T(f", until {_day(item.get('end_utc'))}", f"，至{_day(item.get('end_utc'))}")
                 if item.get("end_utc") else T(", no end date", "，未给出结束日期"))
        when = (T("now", "目前") if item.get("status") == "active"
                else T(f"from {_day(item.get('start_utc'))}", f"自{_day(item.get('start_utc'))}起"))
        lines.append(
            FactLine(
                "outages",
                T(f"{item.get('facility')} ({item.get('zone') or 'n/a'}): {amount} {when}{until}.",
                  f"{item.get('facility')}（{item.get('zone') or 'n/a'}）：{when}{amount}{until}"
                  f"。"),
                f"remit:{item.get('event_id')}",
                item.get("as_of"),
                bool(item.get("simulated")),
            )
        )
    return lines


def _alert_lines(alerts: dict[str, Any]) -> list[FactLine]:
    lines = []
    for item in alerts.get("items") or []:
        severity = T("Critical" if item.get("severity") == "critical" else "Watch",
                     "严重" if item.get("severity") == "critical" else "观察")
        text = f"{severity}{T(': ', '：')}{item.get('title')}{T('.', '。')}"
        lines.append(FactLine("alerts", text,
                              f"alert:{item.get('alert_id')}", item.get("as_of"),
                              bool(item.get("simulated"))))
    return lines


def _supply_lines(fundamentals: dict[str, Any]) -> list[FactLine]:
    lines = []
    storage = fundamentals.get("storage") or {}
    latest = storage.get("latest") if isinstance(storage, dict) else None
    if latest and latest.get("value") is not None:
        series = storage.get("series") or []
        text = T(f"{latest.get('label')} {latest['value']:.1f}% on {_day(latest.get('as_of'))}",
                 f"{_day(latest.get('as_of'))}{latest.get('label')}为{latest['value']:.1f}%")
        if series:
            text += T(f", {series[-1]['inventory_twh']:,.1f} TWh",
                      f"，{series[-1]['inventory_twh']:,.1f} TWh")
        if len(series) >= 8 and series[-8].get("fill_pct") is not None:
            text += T(f"; {series[-8]['fill_pct']:.1f}% on {_day(series[-8]['day'])}",
                      f"；{_day(series[-8]['day'])}为{series[-8]['fill_pct']:.1f}%")
        lines.append(FactLine("supply", text + T(".", "。"), "storage:nwe", latest.get("as_of"),
                              bool(latest.get("simulated"))))
    balance = fundamentals.get("balance") or {}
    series = balance.get("series") if isinstance(balance, dict) else None
    latest = balance.get("latest") if isinstance(balance, dict) else None
    if series and latest:
        last, simulated = series[-1], bool(latest.get("simulated"))
        week = series[-8] if len(series) >= 8 else series[0]
        for key, name in (
            ("norway_gwh", T("Norwegian supply to NW Europe", "挪威对西北欧供应")),
            ("lng_gwh", T("LNG send-out in NW Europe", "西北欧 LNG 外输")),
            ("storage_net_withdrawal_gwh", T("Net storage withdrawal in NW Europe",
                                             "西北欧储气净提取")),
            ("call_gwh", T("NW Europe supply call", "西北欧供应需求")),
        ):
            if last.get(key) is None:
                continue
            text = T(f"{name} {_number(last[key], 0)} GWh/d on {_day(last['day'])}",
                     f"{_day(last['day'])}{name}{_number(last[key], 0)} GWh/d")
            if week is not last and week.get(key) is not None:
                text += T(f", {_number(week[key], 0)} GWh/d on {_day(week['day'])}",
                          f"，{_day(week['day'])}为{_number(week[key], 0)} GWh/d")
            lines.append(FactLine("supply", text + T(".", "。"), f"balance:{key}",
                                  latest.get("as_of"), simulated))
    return lines


def _book_lines(key_figures: dict[str, Any], book: dict[str, Any]) -> list[FactLine]:
    lines = []
    for hub in book.get("hubs") or []:
        today, front = hub.get("position_today") or {}, hub.get("position_front_month") or {}
        parts = [
            T(f"{'long' if figure['value'] > 0 else 'short'} {_number(abs(figure['value']), 0)} "
              f"{figure.get('unit')} {label}",
              f"{label_zh}{'多头' if figure['value'] > 0 else '空头'}"
              f"{_number(abs(figure['value']), 0)} {figure.get('unit')}")
            for label, label_zh, figure in (("today", "今日", today),
                                            (front.get("label", "front month"),
                                             front.get("label", "近月"), front))
            if figure.get("value") not in (None, 0)
        ]
        if parts:
            lines.append(FactLine("book", T(f"{hub.get('hub')} net position: {', '.join(parts)}.",
                                            f"{hub.get('hub')}净头寸：{'，'.join(parts)}。"),
                                  f"position:{hub.get('hub')}", today.get("as_of"), False))
    limit = key_figures.get("tightest_limit")
    if limit and limit.get("value") is not None:
        lines.append(
            FactLine(
                "book",
                T(f"{limit.get('label')}: {_number(limit['value'], 0)} {limit.get('unit')}, "
                  f"{limit.get('utilisation_pct', 0):.0f}% used ({limit.get('status')}).",
                  f"{limit.get('label')}：{_number(limit['value'], 0)} {limit.get('unit')}，"
                  f"已使用{limit.get('utilisation_pct', 0):.0f}%（{limit.get('status')}）。"),
                f"limit:{limit.get('kind')}",
                limit.get("as_of"),
                bool(limit.get("simulated")),
            )
        )
    return lines


def T(en: str, zh_text: str) -> str:  # noqa: N802 - the reports' template marker
    from eurogas_nexus.application.reports.lang import T as pick

    return pick(en, zh_text)


def evidence_text(lines: list[FactLine]) -> str:
    """The fact lines as one text, for logs and tests."""

    return json.dumps([line.text for line in lines], ensure_ascii=False)
