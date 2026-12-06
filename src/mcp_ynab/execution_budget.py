"""Keep separate cumulative budgets for execution and human input."""

import asyncio
from contextvars import ContextVar
from typing import Any


class BudgetExpired(TimeoutError):
    """A Code Mode budget expired before the operation could continue."""


class ExecutionBudget:
    """Switch one task deadline without resetting either remaining budget."""

    def __init__(self, execution_s: float, confirmation_s: float):
        self.remaining_execution = execution_s
        self.remaining_confirmation = confirmation_s
        self.phase = "execution"
        self.timer = asyncio.timeout(execution_s)

    async def elicit(self, ctx: Any, **kwargs: Any) -> Any:
        """Charge only the form exchange to the confirmation budget."""
        loop = asyncio.get_running_loop()
        deadline = self.timer.when()
        assert deadline is not None
        self.remaining_execution = deadline - loop.time()
        if self.remaining_execution <= 0 or self.timer.expired():
            raise BudgetExpired
        self.phase = "confirmation"
        if self.remaining_confirmation <= 0:
            raise BudgetExpired
        start = loop.time()
        confirmation_deadline = start + self.remaining_confirmation
        self.timer.reschedule(confirmation_deadline)
        end_time: float | None = None
        try:
            result = await ctx.elicit(**kwargs)
            # Take one timestamp at form completion for validation, charging, and resuming.
            end_time = loop.time()
            if self.timer.expired() or end_time >= confirmation_deadline:
                raise BudgetExpired
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise asyncio.CancelledError
            return result
        finally:
            if end_time is None:
                end_time = loop.time()
            self.remaining_confirmation = max(0.0, confirmation_deadline - end_time)
            if not self.timer.expired() and end_time < confirmation_deadline:
                self.phase = "execution"
                self.timer.reschedule(end_time + self.remaining_execution)


execution_budget: ContextVar[ExecutionBudget | None] = ContextVar("execution_budget", default=None)


async def elicit_with_budget(ctx: Any, **kwargs: Any) -> Any:
    """Use the current Code Mode budgets when an interactive tool runs inside it."""
    budget = execution_budget.get()
    if budget is None:
        return await ctx.elicit(**kwargs)
    return await budget.elicit(ctx, **kwargs)
