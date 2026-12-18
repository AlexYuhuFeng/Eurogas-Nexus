"""The regas contract a case is valued under: templates, the first version's cases, stamping.

A case keeps its own copy of the contract's terms (``inputs["contract"]``), started from one of
the desk's templates (``reference_data/desk/regas_contract_*.toml``, desk-editable, overridden
by a file of the same name in the desk folder) and changed to match the contract signed. A
template is a starting point: the calculation (``domain/lng/regas_contract``) reads only the
declared terms and never a template's name.

A case from the first version has no contract: it is read as a principal contract built from
its own cost lines (``legacy_contract``), every line the desk's and no minimum, so its answer,
snapshots, report and alerts are unchanged.

Every contract figure a trader enters is kept with who entered it and when; a figure kept from
the template says so.

再气化合同：模板、旧版案例的映射、合同数值的录入标记。
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from eurogas_quant.lng.regas_contract import ContractError, parse_contract

TEMPLATE_PREFIX = "regas_contract_"
#: Contract fields that hold a figure (stamped when a trader enters it).
FIGURE_KEYS = frozenset({"value", "amount", "pct", "above_per_mwh", "floor", "cap", "minimum",
                         "capacity"})
#: The first version's bases, as a contract measures them.
_LEGACY_MEASURE = {"per_slot": "per_cargo", "percent_of_energy": "percent_in_kind"}
#: The first version's register lines, and the terminal figure each reads.
_LEGACY_FIGURE = {"regas_fee": "regas", "losses": "gas_in_kind", "entry": "entry"}


def _folders(environ: dict[str, str] | None) -> list[Path]:
    from eurogas_nexus.domain.deals.formats import DESK_DIR, format_dirs

    return [DESK_DIR, *format_dirs(environ)[1:]]


def contract_templates(environ: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """The desk's contract templates: key, name, role, description, file and terms.

    A template the calculation cannot use is listed with its error instead of its terms.
    """

    found: dict[str, Path] = {}
    for folder in _folders(environ):
        if folder.is_dir():
            for path in sorted(folder.glob(f"{TEMPLATE_PREFIX}*.toml")):
                found[path.stem[len(TEMPLATE_PREFIX):]] = path
    out = []
    for key, path in sorted(found.items()):
        try:
            terms = tomllib.loads(path.read_text(encoding="utf-8"))
            contract = parse_contract(terms, origin=f"desk template {path.name}")
        except (tomllib.TOMLDecodeError, ContractError, ValueError) as exc:
            out.append({"key": key, "file": path.name, "error": str(exc)})
            continue
        out.append({"key": key, "file": path.name, "name": contract.name, "role": contract.role,
                    "description": contract.description, "terms": terms})
    return out


def template_terms(key: str, environ: dict[str, str] | None = None) -> dict[str, Any] | None:
    for item in contract_templates(environ):
        if item["key"] == key and "terms" in item:
            return {**item["terms"], "template": {"key": key, "file": item["file"]}}
    return None


def legacy_contract(definition) -> dict[str, Any]:
    """A first-version case's contract: principal, the definition's cost lines, all the desk's."""

    elements = []
    for cost in definition.costs:
        item: dict[str, Any] = {"key": cost.key, "label": cost.label,
                                "measure": _LEGACY_MEASURE.get(cost.basis, cost.basis),
                                "bearer": "desk"}
        if cost.origin == "register" and cost.key in _LEGACY_FIGURE:
            item.update(source="published", figure=_LEGACY_FIGURE[cost.key],
                        published_by="the terminal operator")
        elif cost.origin == "computed":
            item["source"] = "computed"
        else:
            item["source"] = "hand"
        if cost.default is not None:
            item["default"] = str(cost.default)
        elements.append(item)
    elements.append({"key": "terminal_other", "label": "Other terminal charges",
                     "measure": "per_cargo", "source": "published", "figure": "terminal_other",
                     "published_by": "the terminal operator", "bearer": "desk"})
    return {
        "name": "Principal: the first version's cost lines",
        "role": "principal",
        "description": "Cases opened before contracts were declared: the desk buys the cargo, "
                       "carries every cost line and keeps the margin.",
        "template": {"key": "first_version", "file": getattr(definition, "source_path", "")
                     .rsplit("/", 1)[-1] or "regas_auction.toml"},
        "delivery": {"term": "DES"},
        "cargo": {"purchase": True},
        "revenue": {"desk_share_pct": "100"},
        "slot": {"bearer": "desk"},
        "element": elements,
        "bid_limit": {"measured_against": "desk", "minimum": "0", "basis": "total"},
    }


def _is_number(raw: Any) -> bool:
    if isinstance(raw, bool) or raw in (None, ""):
        return False
    try:
        return Decimal(str(raw)).is_finite()
    except (InvalidOperation, ValueError):
        return False


def _figure(raw: Any) -> Any:
    return raw.get("value") if isinstance(raw, Mapping) else raw


def _same(a: Any, b: Any) -> bool:
    a, b = _figure(a), _figure(b)
    return _is_number(a) and _is_number(b) and Decimal(str(a)) == Decimal(str(b))


def stamp_terms(new: Any, previous: Any, template: Any, *, actor: str, at: str,
                origin: str) -> Any:
    """The terms as stored: each figure exact text, stamped with who entered it and when.

    A figure equal to the case's previous one keeps its stamp; one equal to the template's says
    it was kept from the template; any other figure is the trader's entry.
    """

    if isinstance(new, Mapping):
        out = {}
        for key, value in new.items():
            prev = previous.get(key) if isinstance(previous, Mapping) else None
            tmpl = template.get(key) if isinstance(template, Mapping) else None
            if key in FIGURE_KEYS and not isinstance(value, (Mapping, list)):
                out[key] = _stamp_figure(value, prev, tmpl, actor=actor, at=at, origin=origin)
            elif key in FIGURE_KEYS and isinstance(value, Mapping) and "value" in value:
                out[key] = _stamp_figure(value.get("value"), prev, tmpl, actor=actor, at=at,
                                         origin=origin)
            else:
                out[key] = stamp_terms(value, prev, tmpl, actor=actor, at=at, origin=origin)
        return out
    if isinstance(new, list):
        def match(items: Any, index: int, item: Any) -> Any:
            if not isinstance(items, list):
                return None
            if isinstance(item, Mapping) and item.get("key"):
                return next((x for x in items if isinstance(x, Mapping)
                             and x.get("key") == item["key"]), None)
            return items[index] if index < len(items) else None

        return [stamp_terms(item, match(previous, i, item), match(template, i, item), actor=actor,
                            at=at, origin=origin) for i, item in enumerate(new)]
    return new


def _stamp_figure(value: Any, previous: Any, template: Any, *, actor: str, at: str,
                  origin: str) -> Any:
    if value in (None, ""):
        return ""
    if not _is_number(value):
        raise ContractError(f"{value!r} is not a number")
    text = str(Decimal(str(value)))
    if isinstance(previous, Mapping) and _same(previous, value):
        return dict(previous)
    if template is not None and _same(template, value):
        return {"value": text, "from": origin}
    return {"value": text, "by": actor, "at": at}


__all__ = [
    "FIGURE_KEYS",
    "TEMPLATE_PREFIX",
    "contract_templates",
    "legacy_contract",
    "stamp_terms",
    "template_terms",
]
