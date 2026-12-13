"""Sequential economic attribution between two frozen joint scenarios."""

from pydantic import BaseModel, ConfigDict

from eurogas_nexus.optimization.joint import JointRequest, optimize_joint
from eurogas_nexus.optimization.run_currency import CurrencyLabel


class JointComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")
    left: JointRequest
    right: JointRequest


def comparison_currency_label(payload: JointComparison) -> CurrencyLabel:
    """The two scenarios' common currency; ``None`` with a note when they differ.

    Attribution subtracts one scenario's value from the other's. It converts nothing, so the
    changes are in one currency only when both scenarios are; otherwise the result says so.
    """

    left, right = payload.left.currency_label(), payload.right.currency_label()
    if left.currency == right.currency:
        return left
    return CurrencyLabel(
        None,
        f"The scenarios are in different currencies (left {left.currency or 'not stated'}, "
        f"right {right.currency or 'not stated'}): the changes mix them. Nothing is converted.",
    )


def attribute_joint(payload: JointComparison, checkpoint=lambda: None):
    label = comparison_currency_label(payload).as_dict()
    if payload.left.days != payload.right.days:
        raise ValueError("attribution requires the same delivery horizon")
    current = payload.left.model_dump(mode="json")
    right = payload.right.model_dump(mode="json")
    current["analyze_bottlenecks"] = False
    right["analyze_bottlenecks"] = False
    first = optimize_joint(JointRequest.model_validate(current), checkpoint)
    if first["status"] != "optimal":
        return {"status": "BASELINE_INFEASIBLE", "contributions": [], **label}
    base, value, changes = first["net_value_gbp"], first["net_value_gbp"], []
    for group in ("supplies", "sales", "transports", "stores"):
        checkpoint()
        current[group] = right[group]
        result = optimize_joint(JointRequest.model_validate(current), checkpoint)
        if result["status"] != "optimal":
            return {
                "status": "INTERMEDIATE_INFEASIBLE",
                "group": group,
                "contributions": changes,
                **label,
            }
        changes.append(
            {"group": group, "incremental_net_value_gbp": result["net_value_gbp"] - value}
        )
        value = result["net_value_gbp"]
    return {
        "status": "COMPLETE",
        "baseline_value_gbp": base,
        "alternative_value_gbp": value,
        "total_change_gbp": value - base,
        "contributions": changes,
        "method": "FIXED_ORDER_SEQUENTIAL_REVALUATION_ORDER_DEPENDENT",
        **label,
    }
