"""The report section for a hypothetical cargo ("Open as report" from the answer bar).

The section reads the same answer the bar showed (``application/lng_cargo_hypothetical``),
as the caller the report runs for, from the request the plan carries (``ReportPlan.cargo``):
the cargo as understood, the assumptions, the terminals ranked with their break-even DES price,
the best terminal's cost lines and the products that priced its send-out days, the lines not
held, and the sources with their as-of time and simulated mark. Nothing is recomputed here.
"""

from __future__ import annotations

from typing import Any

from eurogas_nexus.application.reports.lang import T
from eurogas_nexus.application.reports.sections import (
    Ctx,
    SectionResult,
    _empty,
    _new,
    table,
)

KEY = "cargo_hypothetical"


def _value(item: dict[str, Any] | None) -> float | None:
    return None if not item else item.get("value")


def _num(value: float | None, unit: str = "", digits: int | None = None) -> str:
    from eurogas_nexus.application.reports.commentary import number

    return number(value, unit, digits)


def cargo_hypothetical(ctx: Ctx) -> SectionResult:
    from eurogas_nexus.application.lng_cargo_economics import CargoEconomicsError
    from eurogas_nexus.application.lng_cargo_hypothetical import cargo_hypothetical as answer

    result = _new(KEY)
    request = ctx.plan.cargo
    if not request:
        return _empty(result, T("No cargo was given", "未给出船货"),
                      T("Open the report from the answer bar", "请从搜索栏打开报告"))
    try:
        data = answer(ctx.session, dict(request), caller=ctx.caller, now=ctx.now)
    except CargoEconomicsError as exc:
        return _empty(result, exc.message, T("Change the question", "请修改问题"))
    stated = data["request"]
    sim = bool(data["simulated"])
    result.simulated = sim
    head = data["headline"]
    arrival = stated["arrival"]["gas_day"]
    cargo_line = (
        f"{stated['delivery_term']} {_num(stated['volume'], stated['volume_unit'], 0)}"
        f" = {_num(stated['energy_mwh'], 'MWh', 0)}, "
        + T(f"arriving gas day {arrival}", f"到港燃气日 {arrival}")
    )
    sim_mark = T(" (simulated)", "（模拟）") if sim else ""
    if head["state"] == "priced":
        be = head["break_even"]
        result.headline = T(
            f"{head['name']} ({head['hub']}) is the best outlet for {cargo_line}: break-even "
            f"DES {_num(_value(be['eur_mwh']), 'EUR/MWh')}"
            f" ({_num(_value(be['usd_mmbtu']), 'USD/MMBtu')}){sim_mark}.",
            f"{cargo_line}：最佳卸货接收站为 {head['name']}（{head['hub']}），DES 盈亏平衡价 "
            f"{_num(_value(be['eur_mwh']), 'EUR/MWh')}"
            f"（{_num(_value(be['usd_mmbtu']), 'USD/MMBtu')}）{sim_mark}。",
        )
    else:
        result.headline = T(
            f"No terminal could be priced for {cargo_line} ({head.get('reason')}).",
            f"{cargo_line}：没有可定价的接收站（{head.get('reason')}）。",
        )
    result.bullets = [item["text"] for item in data["assumptions"]]
    result.bullets += [
        T(f"{item['name']} left out: {item['detail']}.",
          f"{item['name']} 不适用：{item['detail']}。")
        for item in data["excluded"]
    ]
    rows = data["rows"]
    result.tables.append(
        table(
            T("Terminals, best first (send-out view)", "接收站排序（外输定价）"),
            [
                ("rank", "#", "num"),
                ("terminal", T("Terminal", "接收站"), "text"),
                ("hub", T("Hub", "枢纽"), "text"),
                ("sent_out", T("Sent out, MWh", "外输量 MWh"), "num"),
                ("hub_price", T("Hub price", "枢纽价格"), "num"),
                ("break_even", T("Break-even, EUR/MWh", "盈亏平衡 EUR/MWh"), "num"),
                ("break_even_usd", T("Break-even, USD/MMBtu", "盈亏平衡 USD/MMBtu"), "num"),
                ("margin", T("Margin per MWh", "每 MWh 毛利"), "num"),
                ("class", T("Inputs", "输入类别"), "text"),
                ("reason", T("Not priced", "未定价原因"), "text"),
            ],
            [
                {
                    "rank": row["rank"],
                    "terminal": row["name"],
                    "hub": row["hub"],
                    "sent_out": row["delivered"]["sent_out_mwh"],
                    "hub_price": row["basis"]["hub_price"],
                    "break_even": _value((row["break_even"] or {}).get("eur_mwh")),
                    "break_even_usd": _value((row["break_even"] or {}).get("usd_mmbtu")),
                    "margin": (row["margin"] or {}).get("per_mwh"),
                    "class": row["grade"] + (" sim" if row["simulated"] else ""),
                    "reason": row["reason"] or "",
                }
                for row in rows
            ],
        )
    )
    best = next((row for row in rows if row["rank"] == 1), None)
    if best is not None:
        result.tables.append(
            table(
                T(f"{best['name']}: cost lines", f"{best['name']}：成本明细"),
                [
                    ("item", T("Item", "项目"), "text"),
                    ("per_mwh", T("Per MWh", "每 MWh"), "num"),
                    ("total", T("Per cargo", "每船"), "num"),
                    ("class", T("Class", "类别"), "text"),
                    ("source", T("Source", "来源"), "text"),
                ],
                [
                    {
                        "item": line["key"],
                        "per_mwh": line["per_mwh"],
                        "total": line["total"],
                        "class": line["input_class"],
                        "source": line["source"],
                    }
                    for line in best["cost_lines"]
                ]
                + [
                    {"item": item["key"], "per_mwh": None, "total": None,
                     "class": T("not held", "未持有"), "source": item["text"]}
                    for item in best["not_held"]
                ],
            )
        )
        segments = best["send_out"].get("pricing", {}).get("segments", [])
        result.tables.append(
            table(
                T("Send-out gas days and the product that priced them",
                  "外输燃气日及其定价合约"),
                [
                    ("product", T("Product", "合约"), "text"),
                    ("first", T("From", "自"), "date"),
                    ("last", T("To", "至"), "date"),
                    ("mwh", "MWh", "num"),
                    ("price", T("Price", "价格"), "num"),
                    ("class", T("Class", "类别"), "text"),
                    ("source", T("Source", "来源"), "text"),
                ],
                [
                    {
                        "product": s["product"],
                        "first": s["first_day"],
                        "last": s["last_day"],
                        "mwh": s["mwh"],
                        "price": s["price"],
                        "class": s["input_class"] + (" sim" if s["simulated"] else ""),
                        "source": s["source"],
                    }
                    for s in segments
                ],
            )
        )
        for s in segments:
            result.sources.append(
                {
                    "name": s["source"],
                    "source_system": None,
                    "family": None,
                    "dataset": "hub prices",
                    "as_of": s["as_of"],
                    "state": "current",
                    "simulated": bool(s["simulated"]),
                    "licensed": False,
                }
            )
    result.methods.append(
        {
            "key": "cargo_hypothetical",
            "title": T("Hypothetical cargo", "假设船货"),
            "text": T(
                "Priced through the cargo-economics engine; each send-out gas day at the most "
                "specific product that delivers it. Break-even is the netback at the ship's rail. "
                f"As of {data['as_of_utc']}; FX {data['fx_method']}.",
                "经船货经济性引擎定价；每个外输燃气日按交付该日的最具体合约定价。盈亏平衡价为卸港"
                f"净回值。截至 {data['as_of_utc']}；汇率 {data['fx_method']}。",
            ),
        }
    )
    result.raw = None
    return result


BUILDERS = {KEY: cargo_hypothetical}

from eurogas_nexus.application.reports import sections as _sections  # noqa: E402

_sections.BUILDERS.update(BUILDERS)
