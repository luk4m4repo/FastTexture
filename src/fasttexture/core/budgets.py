"""Budget enforcement: no silent spending, ever."""
from __future__ import annotations

from .errors import BudgetExceeded
from .schemas import Budget, RunDoc


def can_spend(doc: RunDoc, *, paid: bool = True, cost: float = 0.0) -> bool:
    """True when one more call fits inside the run's budget."""
    if not paid:
        return True
    if doc.budget.paid_calls >= doc.budget.max_paid_calls:
        return False
    if doc.budget.cost_usd + cost > doc.budget.max_cost_usd:
        return False
    return True


def check(doc: RunDoc, *, paid: bool = True, cost: float = 0.0) -> None:
    if not can_spend(doc, paid=paid, cost=cost):
        raise BudgetExceeded(
            f"budget exhausted: {doc.budget.paid_calls}/{doc.budget.max_paid_calls} paid calls, "
            f"${doc.budget.cost_usd:.3f}/${doc.budget.max_cost_usd:.2f} spent"
        )


def record(doc: RunDoc, *, paid: bool = False, cost: float = 0.0) -> None:
    if paid:
        doc.budget.paid_calls += 1
    if cost:
        doc.budget.cost_usd = round(doc.budget.cost_usd + cost, 6)


def summarize(budget: Budget) -> dict:
    return {
        "max_paid_calls": budget.max_paid_calls,
        "paid_calls": budget.paid_calls,
        "remaining_calls": budget.remaining_calls,
        "max_cost_usd": budget.max_cost_usd,
        "cost_usd": budget.cost_usd,
    }
