"""Ask: the cargo and "what do I do today" fact lines, and the answer built from them without AI.

Two topics of the answer bar (``desk_ask``) read what the desk already holds and says it as
desk lines:

* ``cargo``: one line per own cargo not yet delivered (``lng_in_transit.cargo_plans``, the
  cargo board's read under the caller's book scope), soonest ETA first, with the ETA's basis
  and confidence in the cargo read's own words, the slot window, the planned delivery and the
  first suggestion on record.
* ``today``: the open steps of the gas day checklist (``gas_day_checklist``) with their
  cut-off and urgency, soonest first, what else "needs me" on Today, and the top "to do now"
  steps of the stored whole-book plan (``whole_book_view.plan_view``) for a caller who may read
  the book.

Each reader also returns ``headline``: a sentence built from the same values, so the reply is
useful when the model is off, times out or is refused. It states facts. A suggestion or a plan
step is told as what is on record, and those lines are shown to the reader but never sent to
the model (``FactLine.for_model``): their words ("buy", "hedge") are the stored text's, and the
advice check lets the model repeat a word the evidence uses.

Nothing here writes data, nominates or trades (AGENTS.md rule 8).

答案栏的"船货"与"今日待办"事实行，以及不依赖模型的确定性回答；建议与计划步骤只展示，不发给模型。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

#: Cargo records kept (each may add one suggestion line after them); lines kept for today: the
#: checklist summary, four steps, two other items and the stored plan's header and two steps.
CARGO_CAP = 8
TODAY_CAP = 10
STEP_LINES = 4
OTHER_LINES = 2
PLAN_STEP_LINES = 2
SUGGESTION_CHARS = 200

_STEP_NAMES = {
    "nomination": ("Nomination", "提名"),
    "renomination": ("Renomination", "重新提名"),
    "lng_send_out": ("LNG send-out nomination", "LNG 外输提名"),
    "lng_unloading": ("LNG unloading", "LNG 卸货"),
}
_STATUS_NAMES = {
    "to_send": ("to send", "待发送"),
    "sent": ("sent, not yet confirmed", "已发送，待确认"),
    "mismatch_queried": ("mismatch queried", "不符待查"),
}
_URGENCY_NAMES = {
    "overdue": ("overdue", "已逾期"),
    "due_soon": ("due soon", "即将到期"),
    "open": ("open", "未到期"),
}


def _t(en: str, zh: str) -> str:
    from eurogas_nexus.application.desk_ask import T

    return T(en, zh)


def _line(*args, **kwargs):
    from eurogas_nexus.application.desk_ask import FactLine

    return FactLine(*args, **kwargs)


def _aware(value: str | datetime | None) -> datetime | None:
    if value is None:
        return None
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(
        str(value).replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _when(value: str | datetime | None) -> str:
    """``15 Nov 06:00 UTC`` (the Chinese form is made by the caller's date pass)."""

    moment = _aware(value)
    return _t("not recorded", "未记录") if moment is None else f"{moment:%d %b %H:%M} UTC"


def _left(at: datetime, now: datetime) -> str:
    """The time to ``at`` as words: ``in 2 h 10 min``, ``overdue by 40 min``."""

    minutes = int(abs((at - now).total_seconds()) // 60)
    hours, rest = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        span = _t(f"{days} d {hours} h", f"{days}天{hours}小时")
    elif hours:
        span = _t(f"{hours} h {rest} min", f"{hours}小时{rest}分钟")
    else:
        span = _t(f"{rest} min", f"{rest}分钟")
    if at < now:
        return _t(f"overdue by {span}", f"已逾期{span}")
    return _t(f"in {span}", f"还有{span}")


# ------------------------------------------------------------------------------ cargoes


def cargo_lines(plans: list[dict[str, Any]], *, as_of: str) -> tuple[list, str | None, int]:
    """``(lines, headline, skipped)`` for the cargoes of the board that are not delivered.

    ``skipped`` counts cargoes whose plan could not be built (the board names them with an
    ``error``): they are not guessed at, and the caller adds a warning.
    """

    readable = [item for item in plans if not item.get("error")]
    skipped = len(plans) - len(readable)
    readable.sort(key=lambda item: (item.get("eta_utc") is None, item.get("eta_utc") or ""))
    if not readable:
        text = _t("No cargo of your books is loading, laden or discharging.",
                  "您的账簿目前没有装货、在途或卸货中的船货。")
        return ([_line("cargo", text, "cargo:none", as_of)],
                _t("No cargo is on the way in your books.", "您的账簿目前没有在途船货。"), skipped)
    shown = readable[:CARGO_CAP]
    lines = [_cargo_line(item, as_of) for item in shown]
    # Suggestions follow every cargo line, so a cap on lines never drops a cargo for them.
    for item in shown:
        suggestion = item.get("next")
        if suggestion:
            lines.append(_line(
                "cargo",
                _t(f"{item.get('vessel_name')}: suggestion on record: "
                   f"{str(suggestion)[:SUGGESTION_CHARS]}",
                   f"{item.get('vessel_name')}：记录在案的建议：{str(suggestion)[:SUGGESTION_CHARS]}"),
                f"cargo:{item.get('cargo_id')}:suggestion", as_of,
                bool(item.get("simulated")), for_model=False))
    first = readable[0]
    more = len(readable) - 1
    headline = _t(
        f"Next cargo: {first.get('vessel_name')} at {_terminal(first)}, "
        f"ETA {_when(first.get('eta_utc'))} ({_eta_words(first)}); {_slot_words(first)}.",
        f"下一艘船货：{first.get('vessel_name')}，{_terminal(first)}，"
        f"预计到港 {_when(first.get('eta_utc'))}（{_eta_words(first)}）；{_slot_words(first)}。")
    if more:
        headline += _t(f" {more} more on the way.", f" 另有{more}艘在途。")
    if first.get("simulated"):
        headline += _t(" Simulated cargo record.", " 模拟船货记录。")
    return _guard(lines), headline, skipped


def _guard(lines: list) -> list:
    """Lines whose text uses a trading or nomination verb are shown, never sent to the model:
    the advice check lets the model repeat a word the evidence itself uses."""

    from eurogas_nexus.application.ai_style import _ADVICE_EN, _ADVICE_ZH

    for line in lines:
        if _ADVICE_EN.search(line.text) or any(word in line.text for word in _ADVICE_ZH):
            line.for_model = False
    return lines


def _terminal(item: dict[str, Any]) -> str:
    return str(item.get("destination_terminal") or _t("terminal not recorded", "终端未记录"))


def _eta_words(item: dict[str, Any]) -> str:
    """The ETA's source, basis and confidence in the cargo read's own words."""

    text = str((item.get("eta") or {}).get("text") or "")
    if text.startswith("ETA "):
        text = text[4:]
    return text or _t("basis not stated", "依据未说明")


def _slot_words(item: dict[str, Any]) -> str:
    slot = item.get("slot")
    if not slot:
        return _t("no regas slot held", "未持有再气化槽位")
    return _t(f"slot {_when(slot['window_start_utc'])} to {_when(slot['window_end_utc'])}",
              f"槽位 {_when(slot['window_start_utc'])} 至 {_when(slot['window_end_utc'])}")


def _cargo_line(item: dict[str, Any], as_of: str):
    hub = str(item.get("hub") or "")
    parts = [
        _t(f"{item.get('vessel_name')} to {_terminal(item)}{f' ({hub})' if hub else ''}, "
           f"{item.get('status')}: ETA {_when(item.get('eta_utc'))}, {_eta_words(item)}",
           f"{item.get('vessel_name')}，前往{_terminal(item)}{f'（{hub}）' if hub else ''}，"
           f"{item.get('status')}：预计到港 {_when(item.get('eta_utc'))}，{_eta_words(item)}"),
        _slot_words(item),
    ]
    if item.get("delivered_mwh") is not None:
        parts.append(_t(f"planned delivery {item['delivered_mwh']:,.0f} MWh",
                        f"计划交付 {item['delivered_mwh']:,.0f} MWh"))
    month = next((m for m in item.get("months") or [] if m.get("cover_ratio") is not None), None)
    if month:
        # The ratio is a figure, not advice, and says "covered by paper positions" so that the
        # advice words (hedge, 对冲) never enter the evidence the model may repeat.
        parts.append(_t(f"{month['cover_ratio'] * 100:.0f}% covered by paper positions for "
                        f"{month['month']} at {month['hub']}",
                        f"{month['hub']} {month['month']} "
                        f"纸面头寸覆盖 {month['cover_ratio'] * 100:.0f}%"))
    if item.get("simulated"):
        parts.append(_t("simulated cargo record", "模拟船货记录"))
    sep = _t("; ", "；")
    return _line("cargo", sep.join(parts) + _t(".", "。"), f"cargo:{item.get('cargo_id')}",
                 (item.get("eta") or {}).get("recorded_at_utc") or as_of,
                 bool(item.get("simulated")))


# ------------------------------------------------------------------------------- today


def today_lines(
    today: dict[str, Any], plan: dict[str, Any] | None, *, now: datetime
) -> tuple[list, str | None]:
    """``(lines, headline)`` for "what do I need to do today": the checklist, what needs me,
    and the stored whole-book plan (``plan`` is ``plan_view``'s payload, ``None`` when the
    caller may not read the book)."""

    rows = {row.get("key"): row for row in today.get("rows") or []}
    as_of = str(today.get("as_of") or now.isoformat())
    checklist = rows.get("checklist") or {}
    if (checklist.get("empty") or {}).get("code") == "checklist_unavailable":
        return _unavailable_today(rows, plan, as_of)
    steps = _open_steps(checklist, now)
    lines = []
    overdue = sum(1 for step in steps if step["urgency"] in {"overdue", "due_soon"})
    if steps:
        lines.append(_line(
            "today",
            _t(f"{len(steps)} open steps on the gas day checklist for today and tomorrow, "
               f"{overdue} of them overdue or due within three hours.",
               f"今明两个燃气日的清单有{len(steps)}个未完成步骤，其中{overdue}个已逾期或三小时内到期。"),
            "checklist:summary", as_of))
    else:
        lines.append(_line(
            "today", _t("No open step with a cut-off on the gas day checklist for today and "
                        "tomorrow.", "今明两个燃气日的清单上没有带截止时间的未完成步骤。"),
            "checklist:summary", as_of))
    for step in steps[:STEP_LINES]:
        lines.append(_step_line(step, now))
    others = [item for item in (rows.get("needs_me") or {}).get("items") or []
              if item.get("kind") != "nomination"]
    for item in others[:OTHER_LINES]:
        lines.append(_needs_line(item, as_of))
    plan_lines = _plan_lines(plan, as_of)
    lines += plan_lines
    return _guard(lines), _today_headline(steps, others, plan_lines, now)


def _unavailable_today(rows: dict[str, Any], plan: dict[str, Any] | None, as_of: str):
    """The checklist could not be read: say so, and never that nothing is due."""

    text = _t("The gas day checklist could not be read, so open steps and cut-offs are not "
              "known.", "无法读取燃气日清单，未完成步骤和截止时间未知。")
    lines = [_line("today", text, "checklist:unavailable", as_of)]
    others = [item for item in (rows.get("needs_me") or {}).get("items") or []
              if item.get("kind") != "nomination"]
    lines += [_needs_line(item, as_of) for item in others[:OTHER_LINES]]
    plan_lines = _plan_lines(plan, as_of)
    lines += plan_lines
    headline = text + (" " + plan_lines[0].text if plan_lines else "")
    return _guard(lines), headline


def _open_steps(checklist: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    out = []
    for day in checklist.get("days") or []:
        for item in day.get("items") or []:
            deadline = item.get("deadline") or {}
            at = _aware(deadline.get("at_utc"))
            if item.get("urgency") in (None, "none") or at is None:
                continue
            out.append({**item, "gas_day": day.get("gas_day"), "at": at})
    out.sort(key=lambda step: (step["at"], step.get("hub") or "", step.get("label") or ""))
    return out


def _step_words(step: dict[str, Any]) -> str:
    en, zh = _STEP_NAMES.get(step.get("step"), (str(step.get("step")), str(step.get("step"))))
    return _t(en, zh)


def _step_line(step: dict[str, Any], now: datetime):
    status = (step.get("status") or {}).get("status")
    status_en, status_zh = _STATUS_NAMES.get(status, (str(status), str(status)))
    urgency_en, urgency_zh = _URGENCY_NAMES[step["urgency"]]
    cut = (step.get("deadline") or {}).get("name") or _t("cut-off", "截止")
    text = _t(
        f"{_step_words(step)} for {step.get('label')} at {step.get('hub')}, gas day "
        f"{step.get('gas_day')}: {status_en}; {cut} {_when(step['at'])} "
        f"({_left(step['at'], now)}), {urgency_en}.",
        f"{step.get('hub')} {step.get('label')} 的{_step_words(step)}，"
        f"燃气日 {step.get('gas_day')}：{status_zh}；{cut} "
        f"{_when(step['at'])}（{_left(step['at'], now)}），{urgency_zh}。")
    return _line("today", text, f"checklist:{step.get('gas_day')}:{step.get('ref')}:"
                 f"{step.get('step')}", step["at"].isoformat(), bool(step.get("simulated")))


def _needs_line(item: dict[str, Any], as_of: str):
    kind = str(item.get("kind"))
    if kind == "opportunity":
        text = _t("An opportunity is listed for review under Deals, Opportunities.",
                  "机会页面列有一项待审阅的机会。")
    else:
        title = _t(str(item.get("title")), str(item.get("title_zh") or item.get("title")))
        text = _t(f"Needs you ({kind}): {title}", f"需要您处理（{kind}）：{title}")
        if item.get("deadline_utc"):
            due = _when(item["deadline_utc"])
            text += _t(f"; due {due}", f"；截止 {due}")
        text += _t(".", "。")
    return _line("today", text, f"needs_me:{item.get('id')}", item.get("as_of") or as_of,
                 bool(item.get("simulated")))


def _plan_lines(view: dict[str, Any] | None, as_of: str) -> list:
    plan = (view or {}).get("plan")
    if not plan:
        return []
    simulated = bool(plan.get("simulated"))
    planned = _when(plan.get("planned_at_utc"))
    source = f"plan:{plan.get('run_id')}"
    now_block = plan.get("now")
    if not now_block:
        text = _t(f"Stored whole-book plan of {planned}: its steps to do now were not kept.",
                  f"已存的全账簿计划（{planned}）未保留当前待办步骤。")
        return [_line("today", text, source, plan.get("planned_at_utc") or as_of, simulated)]
    steps = [row for row in now_block.get("steps") or [] if not row.get("ahead")]
    later = int(now_block.get("later") or 0)
    header = (_t(f"Stored whole-book plan of {planned}: {len(steps)} steps to do now, "
                 f"{later} more on later gas days.",
                 f"已存的全账簿计划（{planned}）：当前待办{len(steps)}步，后续燃气日另有{later}步。")
              if steps else
              _t(f"Stored whole-book plan of {planned}: nothing to do now.",
                 f"已存的全账簿计划（{planned}）：当前无待办步骤。"))
    lines = [_line("today", header, source, plan.get("planned_at_utc") or as_of, simulated)]
    for index, row in enumerate(steps[:PLAN_STEP_LINES], start=1):
        said = _plan_step(row, plan.get("currency"))
        lines.append(_line(
            "today", _t(f"The stored plan lists as step {index}: {said}",
                        f"已存计划的第{index}步：{said}"),
            f"{source}:step:{index}", plan.get("planned_at_utc") or as_of, simulated,
            for_model=False))
    return lines


_PLAN_KINDS = {
    "buy": ("Buy", "买入"), "sell": ("Sell", "卖出"),
    "book_capacity": ("Book capacity", "预订容量"),
    "book_storage": ("Book storage", "预订储气"), "take": ("Take", "提取"),
    "send_out": ("Send out", "外输"), "withdraw": ("Withdraw", "采气"),
    "inject": ("Inject", "注气"), "flow": ("Flow", "流量"),
}


def _plan_step(row: dict[str, Any], currency: str | None = None) -> str:
    """One stored plan step in the reader's language: the stored kind and label, day span,
    quantity and price as stored. English is the plan's own step line."""

    en, zh = _PLAN_KINDS.get(str(row.get("kind")), (str(row.get("kind")), str(row.get("kind"))))
    if _t("en", "zh") == "en":
        try:
            from eurogas_nexus.application.whole_book_run import _step_line

            return _step_line(row).removeprefix("- ").rstrip(".") + "."
        except Exception:  # noqa: BLE001 - a step the line cannot say is named, not guessed
            return f"{en} {row.get('label')}, {row.get('day')}."
    days = str(row.get("day"))
    if row.get("last_day") and row["last_day"] != row.get("day"):
        days += f" 至 {row['last_day']}"
    parts = [f"{zh} {row.get('label')}，{days}"]
    if row.get("mwh") is not None:
        parts.append(f"{float(row['mwh']):,.0f} MWh")
    if row.get("price_per_mwh") is not None:
        parts.append(f"价格 {float(row['price_per_mwh']):,.3f}")
    if row.get("amount") is not None:
        parts.append(f"金额 {float(row['amount']):,.0f}{(' ' + currency) if currency else ''}")
    return "，".join(parts) + "。"


def _today_headline(steps, others, plan_lines, now: datetime) -> str:
    if steps:
        first = steps[0]
        text = _t(
            f"Due first: {_step_words(first)} for {first.get('label')} by {_when(first['at'])} "
            f"({_left(first['at'], now)})",
            f"最先到期：{first.get('label')} 的{_step_words(first)}，{_when(first['at'])}"
            f"（{_left(first['at'], now)}）")
        more = len(steps) - 1
        text += (_t(f"; {more} more open today and tomorrow.", f"；今明两天另有{more}项未完成。")
                 if more else _t(".", "。"))
    elif others:
        item = others[0]
        text = (_t("An opportunity is listed for review.", "有一项待审阅的机会。")
                if item.get("kind") == "opportunity"
                else _t(f"Needs you: {item.get('title')}.", f"需要您处理：{item.get('title')}。"))
    else:
        text = _t("No open step with a cut-off today or tomorrow, and nothing else needs you.",
                  "今明两天没有带截止时间的未完成步骤，也没有其他事项需要您处理。")
    if plan_lines:
        text += " " + plan_lines[0].text
    return text
